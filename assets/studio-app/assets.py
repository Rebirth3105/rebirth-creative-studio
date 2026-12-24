"""Owner-protected asset metadata and short-lived private download URLs."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from auth_routes import get_auth_db, get_current_user
from models import Asset, User
from storage import S3MediaStorage


router = APIRouter(prefix="/api/assets", tags=["media-assets"])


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


@router.get("/{asset_id}")
def get_asset(asset_id: str, user: User = Depends(get_current_user),
              db: Session = Depends(get_auth_db)):
    asset = _owned_asset(asset_id, user, db)
    return {
        "id": str(asset.id),
        "project_id": str(asset.project_id) if asset.project_id else None,
        "kind": asset.kind,
        "mime_type": asset.mime_type,
        "size_bytes": asset.size_bytes,
        "sha256": asset.sha256,
        "created_at": asset.created_at.isoformat() if asset.created_at else None,
    }


@router.get("/{asset_id}/download")
def get_asset_download(asset_id: str, user: User = Depends(get_current_user),
                       db: Session = Depends(get_auth_db)):
    asset = _owned_asset(asset_id, user, db)
    try:
        url = S3MediaStorage().create_download_url(asset.storage_key, expires_seconds=300)
    except Exception:
        raise HTTPException(503, "Private media storage is unavailable.")
    return {"url": url, "expires_in_seconds": 300, "mime_type": asset.mime_type}
