"""Authenticated project-manifest API with strict per-user ownership checks."""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth_routes import get_auth_db, get_current_user, require_csrf
from models import Project, User


router = APIRouter(prefix="/api/projects", tags=["projects"])
MAX_MANIFEST_BYTES = 1024 * 1024


class ProjectPayload(BaseModel):
    title: str = Field(default="Untitled Project", min_length=1, max_length=240)
    manifest: dict[str, Any]


def _validate_manifest(manifest: dict[str, Any]) -> None:
    try:
        encoded = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError):
        raise HTTPException(422, "Project manifest must be valid JSON.")
    if len(encoded) > MAX_MANIFEST_BYTES:
        raise HTTPException(413, "Project manifest exceeds the 1 MiB metadata limit.")
    stack: list[Any] = [manifest]
    while stack:
        value = stack.pop()
        if isinstance(value, dict):
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
        elif isinstance(value, str) and value.strip().lower().startswith(("data:", "blob:")):
            raise HTTPException(422, "Browser-only data/blob URLs cannot be persisted as cloud media.")


def _serialize(project: Project, include_manifest: bool = False) -> dict[str, Any]:
    result = {
        "id": str(project.id),
        "title": project.title,
        "created_at": project.created_at.isoformat() if project.created_at else None,
        "updated_at": project.updated_at.isoformat() if project.updated_at else None,
    }
    if include_manifest:
        result["manifest"] = project.manifest
    return result


@router.get("")
def list_projects(user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)):
    rows = (
        db.query(Project)
        .filter(Project.owner_id == user.id)
        .order_by(Project.updated_at.desc())
        .limit(100)
        .all()
    )
    return {"projects": [_serialize(row) for row in rows]}


@router.post("")
def create_project(body: ProjectPayload, request: Request,
                   user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)):
    require_csrf(request)
    _validate_manifest(body.manifest)
    title = body.title.strip() or str(body.manifest.get("name") or "Untitled Project")
    project = Project(owner_id=user.id, title=title, manifest=body.manifest)
    db.add(project)
    db.commit()
    db.refresh(project)
    return _serialize(project, include_manifest=True)


@router.post("/import-local")
def import_local_project(body: ProjectPayload, request: Request,
                         user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)):
    # Import always creates a new cloud record; it never overwrites localStorage or an existing cloud project.
    return create_project(body, request, user, db)


@router.get("/{project_id}")
def get_project(project_id: str, user: User = Depends(get_current_user),
                db: Session = Depends(get_auth_db)):
    try:
        parsed_id = uuid.UUID(project_id)
    except ValueError:
        raise HTTPException(404, "Project not found.")
    project = db.query(Project).filter(
        Project.id == parsed_id, Project.owner_id == user.id
    ).first()
    if project is None:
        raise HTTPException(404, "Project not found.")
    return _serialize(project, include_manifest=True)


@router.put("/{project_id}")
def update_project(project_id: str, body: ProjectPayload, request: Request,
                   user: User = Depends(get_current_user), db: Session = Depends(get_auth_db)):
    require_csrf(request)
    try:
        parsed_id = uuid.UUID(project_id)
    except ValueError:
        raise HTTPException(404, "Project not found.")
    project = db.query(Project).filter(
        Project.id == parsed_id, Project.owner_id == user.id
    ).first()
    if project is None:
        raise HTTPException(404, "Project not found.")
    _validate_manifest(body.manifest)
    project.title = body.title.strip() or "Untitled Project"
    project.manifest = body.manifest
    db.commit()
    db.refresh(project)
    return _serialize(project, include_manifest=True)
