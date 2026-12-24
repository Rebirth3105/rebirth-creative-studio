"""Owner-protected media upload, verification, metadata, and signed downloads."""
from __future__ import annotations

import os
import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from auth_routes import _rate_limit, get_auth_db, get_current_user, require_csrf
from models import Asset, ConsentRecord, Project, User
from storage import MAX_MEDIA_BYTES, S3MediaStorage, validate_upload


router = APIRouter(prefix="/api/assets", tags=["media-assets"])


class UploadIntentRequest(BaseModel):
    project_id: str
    kind: str = Field(min_length=1, max_length=40)
    content_type: str = Field(min_length=1, max_length=160)
    size_bytes: int = Field(gt=0, le=MAX_MEDIA_BYTES)
    rights_confirmed: bool


def _owned_project(project_id: str, user: User, db: Session) -> Project:
    try:
        parsed_id = uuid.UUID(project_id)
    except ValueError:
        raise HTTPException(404, "Project not found.")
    project = db.query(Project).filter(
        Project.id == parsed_id, Project.owner_id == user.id
    ).first()
    if project is None:
        raise HTTPException(404, "Project not found.")
    return project


def _owned_asset(asset_id: str, user: User, db: Session) -> Asset:
    try:
        parsed_id = uuid.UUID(asset_id)
    except ValueError:
        raise HTTPException(404, "Asset not found.")
    asset = db.query(Asset).filter(
        Asset.id == parsed_id, Asset.owner_id == user.id
    ).first()
    if asset is None:
        raise HTTPException(404, "Asset not found.")
    return asset


def _asset_summary(asset: Asset) -> dict[str, Any]:
    return {
        "id": str(asset.id),
        "project_id": str(asset.project_id) if asset.project_id else None,
        "kind": asset.kind,
        "status": asset.status,
        "mime_type": asset.mime_type,
        "size_bytes": asset.size_bytes,
        "sha256": asset.sha256 if asset.status == "READY" else None,
        "created_at": asset.created_at.isoformat() if asset.created_at else None,
    }


@router.post("/upload-intents")
def create_upload_intent(body: UploadIntentRequest, request: Request,
                         user: User = Depends(get_current_user),
                         db: Session = Depends(get_auth_db)):
    require_csrf(request)
    _rate_limit(request, "asset-upload-intent", limit=10, window=3600)
    project = _owned_project(body.project_id, user, db)
    if not body.rights_confirmed:
        raise HTTPException(400, "Rights confirmation is required before private media upload.")
    try:
        validate_upload(body.kind, body.content_type, body.size_bytes)
    except ValueError as exc:
        raise HTTPException(422, str(exc))

    raw_quota = os.getenv("MAX_USER_STORAGE_BYTES", "").strip()
    if not raw_quota:
        raise HTTPException(503, "MAX_USER_STORAGE_BYTES must be configured before uploads are enabled.")
    try:
        quota = int(raw_quota)
    except ValueError:
        raise HTTPException(503, "MAX_USER_STORAGE_BYTES must be a positive integer.")
    if quota <= 0:
        raise HTTPException(503, "MAX_USER_STORAGE_BYTES must be a positive integer.")
    try:
        storage = S3MediaStorage()
        storage.assert_ready()
    except Exception:
        raise HTTPException(503, "Private media storage is unavailable.")

    expired_before = datetime.now(timezone.utc) - timedelta(minutes=15)
    expired = db.query(Asset).filter(
        Asset.owner_id == user.id,
        Asset.status == "PENDING_UPLOAD",
        Asset.created_at < expired_before,
    ).all()
    for stale in expired:
        try:
            storage.delete(stale.storage_key)
            db.delete(stale)
        except Exception:
            continue
    if expired:
        db.commit()

    used = db.query(func.coalesce(func.sum(Asset.size_bytes), 0)).filter(
        Asset.owner_id == user.id,
        Asset.status.in_(["READY", "PENDING_UPLOAD"]),
    ).scalar() or 0
    if int(used) + body.size_bytes > quota:
        raise HTTPException(413, "This upload exceeds the configured user storage quota.")

    try:
        signed = storage.create_upload_form(
            owner_id=str(user.id),
            project_id=str(project.id),
            kind=body.kind,
            content_type=body.content_type,
            size_bytes=body.size_bytes,
            expires_seconds=900,
        )
    except Exception:
        raise HTTPException(503, "Private media storage is unavailable.")

    asset_id = uuid.uuid4()
    asset = Asset(
        id=asset_id,
        owner_id=user.id,
        project_id=project.id,
        kind=body.kind,
        storage_key=signed["key"],
        mime_type=body.content_type,
        size_bytes=body.size_bytes,
        sha256="0" * 64,
        status="PENDING_UPLOAD",
        metadata_json={
            "upload_pending": True,
            "upload_expires_seconds": signed["expires_in"],
            "expected_size_bytes": body.size_bytes,
            "expected_content_type": body.content_type,
        },
    )
    db.add(asset)
    consent_text = "I confirm that I own or have permission to upload and store this media in my private REBIRTH project storage."
    db.add(ConsentRecord(
        owner_id=user.id,
        asset_id=asset_id,
        provider="private_storage",
        purpose="asset_storage",
        consent_text_version="asset-storage-v1",
        consent_text_sha256=hashlib.sha256(consent_text.encode("utf-8")).hexdigest(),
        rights_confirmed=True,
    ))
    db.commit()
    db.refresh(asset)
    return {
        "asset_id": str(asset.id),
        "upload": signed["upload"],
        "expires_in_seconds": signed["expires_in"],
        "required_content_type": body.content_type,
        "max_file_size_bytes": MAX_MEDIA_BYTES,
    }


@router.post("/{asset_id}/complete")
def complete_upload(asset_id: str, request: Request,
                    user: User = Depends(get_current_user),
                    db: Session = Depends(get_auth_db)):
    require_csrf(request)
    _rate_limit(request, "asset-upload-complete", limit=20, window=3600)
    asset = _owned_asset(asset_id, user, db)
    if asset.status != "PENDING_UPLOAD":
        raise HTTPException(409, "Asset is not awaiting upload completion.")

    created = asset.created_at or datetime.now(timezone.utc)
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    expiry = int((asset.metadata_json or {}).get("upload_expires_seconds", 900))
    if (datetime.now(timezone.utc) - created).total_seconds() > expiry:
        try:
            S3MediaStorage().delete(asset.storage_key)
        except Exception:
            raise HTTPException(503, "Expired upload could not be cleaned from private storage; retry later.")
        db.delete(asset)
        db.commit()
        raise HTTPException(410, "Upload intent expired. Create a new upload intent.")

    try:
        verified = S3MediaStorage().verify_uploaded_object(
            asset.storage_key, asset.size_bytes, asset.mime_type
        )
    except ValueError as exc:
        try:
            S3MediaStorage().delete(asset.storage_key)
        except Exception:
            raise HTTPException(503, "Invalid upload could not be removed from private storage.")
        db.delete(asset)
        db.commit()
        raise HTTPException(422, str(exc))
    except Exception:
        raise HTTPException(409, "Upload object is not available or could not be verified.")

    asset.sha256 = verified["sha256"]
    asset.status = "READY"
    asset.metadata_json = {"upload_verified": True, "verified_size_bytes": verified["size_bytes"]}
    db.commit()
    db.refresh(asset)
    return _asset_summary(asset)


@router.get("")
def list_assets(project_id: str | None = Query(default=None),
                user: User = Depends(get_current_user),
                db: Session = Depends(get_auth_db)):
    query = db.query(Asset).filter(Asset.owner_id == user.id)
    if project_id:
        project = _owned_project(project_id, user, db)
        query = query.filter(Asset.project_id == project.id)
    rows = query.order_by(Asset.created_at.desc()).limit(200).all()
    return {"assets": [_asset_summary(row) for row in rows]}


@router.get("/{asset_id}")
def get_asset(asset_id: str, user: User = Depends(get_current_user),
              db: Session = Depends(get_auth_db)):
    return _asset_summary(_owned_asset(asset_id, user, db))


@router.get("/{asset_id}/download")
def get_asset_download(asset_id: str, user: User = Depends(get_current_user),
                       db: Session = Depends(get_auth_db)):
    asset = _owned_asset(asset_id, user, db)
    if asset.status != "READY":
        raise HTTPException(409, "Asset upload has not been verified.")
    try:
        url = S3MediaStorage().create_download_url(asset.storage_key, expires_seconds=300)
    except Exception:
        raise HTTPException(503, "Private media storage is unavailable.")
    return {"url": url, "expires_in_seconds": 300, "mime_type": asset.mime_type}
