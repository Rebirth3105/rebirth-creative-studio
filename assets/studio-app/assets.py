"""Owner-protected media upload, verification, metadata, and signed downloads."""
from __future__ import annotations

import os
import hashlib
import hmac
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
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


# Consent is deliberately provider-, purpose-, and asset-specific. Provider
# terms can change independently; the disclosure below does not promise a
# retention period that the provider has not contractually guaranteed.
CONSENT_POLICIES = {
    "runway": {
        "name": "Runway",
        "privacy_url": "https://runwayml.com/privacy-policy",
        "retention": "Runway's current privacy policy and your account terms govern retention and processing. REBIRTH cannot guarantee provider-side deletion or a fixed retention period.",
        "data_shared": ["The selected audio file", "The video-generation prompt", "Required technical media metadata"],
        "reason": "Submit the selected audio to Runway for the specifically requested audio-to-video generation task.",
    },
    "openai": {
        "name": "OpenAI",
        "privacy_url": "https://openai.com/policies/privacy-policy/",
        "retention": "OpenAI's current privacy policy and API data controls govern retention and processing. REBIRTH cannot guarantee provider-side deletion or a fixed retention period.",
        "data_shared": ["The selected audio file", "The requested processing prompt", "Required technical media metadata"],
        "reason": "Submit the selected audio to the configured OpenAI service for the specifically requested processing task.",
    },
    "elevenlabs": {
        "name": "ElevenLabs",
        "privacy_url": "https://elevenlabs.io/privacy",
        "retention": "ElevenLabs' current privacy policy and your account terms govern retention and processing. REBIRTH cannot guarantee provider-side deletion or a fixed retention period.",
        "data_shared": ["The selected audio file", "The requested processing prompt", "Required technical media metadata"],
        "reason": "Submit the selected audio to the configured ElevenLabs service for the specifically requested processing task.",
    },
}
CONSENT_PURPOSE = "audio_to_video"
IMAGE_CONSENT_PURPOSE = "image_to_video"
CONSENT_PURPOSES = {CONSENT_PURPOSE, IMAGE_CONSENT_PURPOSE}
CONSENT_VERSION = "audio-to-video-disclosure-v1"
IMAGE_CONSENT_VERSION = "image-to-video-disclosure-v1"
IMAGE_CONSENT_POLICIES = {
    "runway": {
        "name": "Runway",
        "privacy_url": "https://runwayml.com/privacy-policy",
        "retention": "Runway's current privacy policy and your account terms govern retention and processing. REBIRTH cannot guarantee provider-side deletion or a fixed retention period.",
        "data_shared": ["The selected source image", "The video-generation prompt", "Required technical media metadata"],
        "reason": "Submit the selected source image to Runway to generate a video from that image.",
    },
}


def _consent_disclosure(provider: str, purpose: str = CONSENT_PURPOSE) -> dict[str, Any]:
    policy = (IMAGE_CONSENT_POLICIES if purpose == IMAGE_CONSENT_PURPOSE else CONSENT_POLICIES).get(provider)
    if not policy:
        raise HTTPException(422, "No reviewed external-media disclosure exists for this provider.")
    data_description = ", ".join(policy["data_shared"])
    media_label = "selected source image" if purpose == IMAGE_CONSENT_PURPOSE else "selected audio"
    purpose_label = "image-to-video" if purpose == IMAGE_CONSENT_PURPOSE else "audio-to-video"
    version = IMAGE_CONSENT_VERSION if purpose == IMAGE_CONSENT_PURPOSE else CONSENT_VERSION
    text = (
        f"I authorize {policy['name']} to receive this {media_label} for {purpose_label} generation only. "
        f"Data shared: {data_description}. Reason: {policy['reason']} "
        f"Retention and processing: {policy['retention']} "
        f"Provider privacy policy: {policy['privacy_url']} "
        "I confirm I have the rights and permissions required to submit this media. "
        "This authorization applies only to this provider, this asset, and this purpose, "
        "and may be revoked for future processing."
    )
    return {**policy, "provider": provider, "purpose": purpose,
            "consent_text_version": version, "consent_text": text,
            "consent_text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def create_provider_source_url(asset_id: uuid.UUID | str, consent_id: uuid.UUID | str, expires_seconds: int = 900) -> str:
    """Create a short-lived consent-bound URL that supports both HEAD and GET.

    S3 presigned GET URLs are not guaranteed to accept the HEAD request Runway
    performs before downloading an input. This application proxy validates a
    narrowly scoped HMAC token and serves only a verified source_image asset.
    """
    base_url = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
    if not base_url.startswith("https://"):
        raise RuntimeError("APP_BASE_URL must be HTTPS before external provider media transfer is enabled.")
    secret = os.getenv("AUTH_SECRET_KEY", "").strip()
    if len(secret) < 32:
        raise RuntimeError("AUTH_SECRET_KEY must be configured before external provider media transfer is enabled.")
    parsed_asset_id = uuid.UUID(str(asset_id))
    expires = int(time.time()) + min(max(int(expires_seconds), 60), 900)
    parsed_consent_id = uuid.UUID(str(consent_id))
    message = f"{parsed_asset_id}:{parsed_consent_id}:{expires}".encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"{base_url}/api/assets/provider-media/{parsed_asset_id}?consent_id={parsed_consent_id}&expires={expires}&signature={signature}"


@router.api_route("/provider-media/{asset_id}", methods=["GET", "HEAD"])
def serve_provider_source_media(
    asset_id: str, request: Request, consent_id: str, expires: int = Query(...), signature: str = Query(...),
    db: Session = Depends(get_auth_db),
):
    """Serve one temporary image only while its exact provider consent remains active."""
    try:
        parsed_id = uuid.UUID(asset_id)
    except ValueError:
        raise HTTPException(404, "Source image not found.")
    now = int(time.time())
    secret = os.getenv("AUTH_SECRET_KEY", "").strip()
    if not secret or expires < now or expires > now + 900:
        raise HTTPException(403, "Provider media URL is expired or invalid.")
    try:
        parsed_consent_id = uuid.UUID(consent_id)
    except ValueError:
        raise HTTPException(403, "Provider media URL is expired or invalid.")
    expected = hmac.new(
        secret.encode("utf-8"), f"{parsed_id}:{parsed_consent_id}:{expires}".encode("utf-8"), hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(403, "Provider media URL is expired or invalid.")
    asset = db.query(Asset).filter(
        Asset.id == parsed_id, Asset.kind == "source_image", Asset.status == "READY",
    ).first()
    if asset is None or asset.mime_type not in {"image/jpeg", "image/png"} or asset.size_bytes > 16 * 1024 * 1024:
        raise HTTPException(404, "Eligible source image not found.")
    consent = db.query(ConsentRecord).filter(
        ConsentRecord.id == parsed_consent_id, ConsentRecord.asset_id == parsed_id,
        ConsentRecord.owner_id == asset.owner_id, ConsentRecord.provider == "runway",
        ConsentRecord.purpose == IMAGE_CONSENT_PURPOSE,
        ConsentRecord.rights_confirmed.is_(True), ConsentRecord.revoked_at.is_(None),
    ).with_for_update().first()
    if consent is None:
        raise HTTPException(403, "Image-processing consent is no longer active.")
    try:
        storage = S3MediaStorage()
        head = storage.head(asset.storage_key)
        if head["size_bytes"] != asset.size_bytes or head["content_type"] != asset.mime_type:
            raise HTTPException(409, "Source image storage metadata no longer matches the verified asset.")
        headers = {
            "Content-Type": asset.mime_type,
            "Content-Length": str(asset.size_bytes),
            "Cache-Control": "private, no-store, max-age=0",
            "X-Content-Type-Options": "nosniff",
        }
        if request.method == "HEAD":
            return Response(status_code=200, headers=headers)
        obj = storage.client.get_object(Bucket=storage.config.bucket, Key=asset.storage_key)
        body = obj["Body"]
        try:
            content = body.read(16 * 1024 * 1024 + 1)
        finally:
            body.close()
        if len(content) != asset.size_bytes:
            raise HTTPException(409, "Source image bytes no longer match the verified asset size.")
        return Response(content=content, status_code=200, headers=headers, media_type=asset.mime_type)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Private source image storage is unavailable.")

class ExternalMediaConsentRequest(BaseModel):
    asset_id: str = Field(min_length=36, max_length=36)
    provider: str = Field(min_length=1, max_length=100)
    purpose: str = Field(min_length=1, max_length=120)
    consent_text_version: str = Field(min_length=1, max_length=80)
    rights_confirmed: bool
    authorize_external_processing: bool


def require_external_media_consent(
    db: Session, user: User, asset: Asset, provider: str, purpose: str,
    *, lock: bool = False,
) -> ConsentRecord:
    """Enforce exact asset/provider/purpose consent immediately before submission."""
    allowed_kinds = (
        {"source_image"} if purpose == IMAGE_CONSENT_PURPOSE
        else {"source_audio", "recording", "mix", "vocal", "instrumental", "stem"}
    )
    if purpose not in CONSENT_PURPOSES:
        raise HTTPException(422, "Unsupported external-media processing purpose.")
    if asset.owner_id != user.id or asset.status != "READY" or asset.kind not in allowed_kinds:
        raise HTTPException(404, "Eligible source media asset not found.")
    policy = _consent_disclosure(provider, purpose)
    query = db.query(ConsentRecord).filter(
        ConsentRecord.owner_id == user.id,
        ConsentRecord.asset_id == asset.id,
        ConsentRecord.provider == provider,
        ConsentRecord.purpose == purpose,
        ConsentRecord.consent_text_version == policy["consent_text_version"],
        ConsentRecord.consent_text_sha256 == policy["consent_text_sha256"],
        ConsentRecord.rights_confirmed.is_(True),
        ConsentRecord.revoked_at.is_(None),
    ).order_by(ConsentRecord.granted_at.desc())
    if lock:
        query = query.with_for_update()
    record = query.first()
    if record is None:
        raise HTTPException(403, "Explicit, current consent for this exact media asset, provider, and purpose is required.")
    return record


@router.get("/consent-policies")
def list_external_media_consent_policies(
    purpose: str = Query(default=CONSENT_PURPOSE),
    user: User = Depends(get_current_user),
):
    if purpose not in CONSENT_PURPOSES:
        raise HTTPException(422, "Unsupported external-media processing purpose.")
    env_name = "AI_IMAGE_TO_VIDEO_PROVIDER" if purpose == IMAGE_CONSENT_PURPOSE else "AI_AUDIO_TO_VIDEO_PROVIDER"
    configured = os.getenv(env_name, "").strip().lower()
    if not configured:
        label = "image-to-video" if purpose == IMAGE_CONSENT_PURPOSE else "audio-to-video"
        return {"purpose": purpose, "providers": [], "message": f"No {label} provider is configured. No external transfer is available."}
    disclosure = _consent_disclosure(configured, purpose)
    return {"purpose": purpose, "providers": [disclosure]}


@router.post("/consents")
def grant_external_media_consent(
    body: ExternalMediaConsentRequest, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_auth_db),
):
    require_csrf(request)
    _rate_limit(request, "external-media-consent", limit=20, window=3600)
    if not body.authorize_external_processing or not body.rights_confirmed:
        raise HTTPException(400, "Explicit external-processing authorization and rights confirmation are required.")
    if body.purpose not in CONSENT_PURPOSES:
        raise HTTPException(422, "Unsupported external-media processing purpose.")
    env_name = "AI_IMAGE_TO_VIDEO_PROVIDER" if body.purpose == IMAGE_CONSENT_PURPOSE else "AI_AUDIO_TO_VIDEO_PROVIDER"
    configured = os.getenv(env_name, "").strip().lower()
    if not configured or body.provider != configured:
        raise HTTPException(409, "Consent can only be granted for the currently configured provider for this purpose.")
    policy = _consent_disclosure(body.provider, body.purpose)
    if body.consent_text_version != policy["consent_text_version"]:
        raise HTTPException(409, "The consent disclosure changed. Review the current disclosure and try again.")
    asset = _owned_asset(body.asset_id, user, db)
    allowed_kinds = {"source_image"} if body.purpose == IMAGE_CONSENT_PURPOSE else {"source_audio", "recording", "mix", "vocal", "instrumental", "stem"}
    if asset.status != "READY" or asset.kind not in allowed_kinds:
        raise HTTPException(409, "Select a verified source media asset before granting external-processing consent.")
    # A new grant supersedes any active grant for the same exact scope; history is retained.
    active = db.query(ConsentRecord).filter(
        ConsentRecord.owner_id == user.id, ConsentRecord.asset_id == asset.id,
        ConsentRecord.provider == body.provider, ConsentRecord.purpose == body.purpose,
        ConsentRecord.revoked_at.is_(None),
    ).all()
    now = datetime.now(timezone.utc)
    for old in active:
        old.revoked_at = now
    record = ConsentRecord(
        owner_id=user.id, asset_id=asset.id, provider=body.provider, purpose=body.purpose,
        consent_text_version=policy["consent_text_version"],
        consent_text_sha256=policy["consent_text_sha256"], rights_confirmed=True,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return {"id": str(record.id), "asset_id": str(asset.id), "provider": record.provider,
            "purpose": record.purpose, "granted_at": record.granted_at.isoformat(),
            "revoked_at": None, "consent_text_version": record.consent_text_version}


@router.get("/consents")
def list_external_media_consents(
    asset_id: str | None = Query(default=None),
    user: User = Depends(get_current_user), db: Session = Depends(get_auth_db),
):
    query = db.query(ConsentRecord).filter(
        ConsentRecord.owner_id == user.id, ConsentRecord.purpose.in_(CONSENT_PURPOSES),
    )
    if asset_id:
        asset = _owned_asset(asset_id, user, db)
        query = query.filter(ConsentRecord.asset_id == asset.id)
    rows = query.order_by(ConsentRecord.granted_at.desc()).limit(200).all()
    return {"consents": [{"id": str(row.id), "asset_id": str(row.asset_id) if row.asset_id else None,
                          "provider": row.provider, "purpose": row.purpose,
                          "consent_text_version": row.consent_text_version,
                          "granted_at": row.granted_at.isoformat() if row.granted_at else None,
                          "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None}
                         for row in rows]}


@router.post("/consents/{consent_id}/revoke")
def revoke_external_media_consent(
    consent_id: str, request: Request,
    user: User = Depends(get_current_user), db: Session = Depends(get_auth_db),
):
    require_csrf(request)
    try:
        parsed = uuid.UUID(consent_id)
    except ValueError:
        raise HTTPException(404, "Consent record not found.")
    record = db.query(ConsentRecord).filter(
        ConsentRecord.id == parsed, ConsentRecord.owner_id == user.id,
        ConsentRecord.purpose.in_(CONSENT_PURPOSES),
    ).with_for_update().first()
    if record is None:
        raise HTTPException(404, "Consent record not found.")
    if record.revoked_at is None:
        record.revoked_at = datetime.now(timezone.utc)
        db.commit()
    return {"id": str(record.id), "revoked": True,
            "revoked_at": record.revoked_at.isoformat()}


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
    except Exception as exc:
        logging.getLogger("rebirth.storage").warning(
            "Upload-intent storage preflight failed (%s).", type(exc).__name__
        )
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
