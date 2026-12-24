"""Authenticated project-manifest API with strict per-user ownership checks."""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from auth_routes import get_auth_db, get_current_user, require_csrf
from models import Project, ProjectRevision, User


router = APIRouter(prefix="/api/projects", tags=["projects"])
MAX_MANIFEST_BYTES = 1024 * 1024


class ProjectPayload(BaseModel):
    title: str = Field(default="Untitled Project", min_length=1, max_length=240)
    manifest: dict[str, Any]


class ProjectUpdatePayload(ProjectPayload):
    expected_version: int = Field(ge=1)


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
        "version": project.version,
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
    project = Project(owner_id=user.id, title=title, manifest=body.manifest, version=1)
    db.add(project)
    db.flush()
    db.add(ProjectRevision(
        project_id=project.id, owner_id=user.id, version=1,
        title=title, manifest=body.manifest,
    ))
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
def update_project(project_id: str, body: ProjectUpdatePayload, request: Request,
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
    if project.version != body.expected_version:
        raise HTTPException(409, f"Project changed since it was loaded. Current version is {project.version}.")
    _validate_manifest(body.manifest)
    project.title = body.title.strip() or "Untitled Project"
    project.manifest = body.manifest
    project.version += 1
    db.add(ProjectRevision(
        project_id=project.id, owner_id=user.id, version=project.version,
        title=project.title, manifest=project.manifest,
    ))
    db.commit()
    db.refresh(project)
    return _serialize(project, include_manifest=True)


@router.get("/{project_id}/versions")
def list_project_versions(project_id: str, user: User = Depends(get_current_user),
                          db: Session = Depends(get_auth_db)):
    try:
        parsed_id = uuid.UUID(project_id)
    except ValueError:
        raise HTTPException(404, "Project not found.")
    owned = db.query(Project.id).filter(Project.id == parsed_id, Project.owner_id == user.id).first()
    if owned is None:
        raise HTTPException(404, "Project not found.")
    rows = db.query(ProjectRevision).filter(
        ProjectRevision.project_id == parsed_id, ProjectRevision.owner_id == user.id
    ).order_by(ProjectRevision.version.desc()).all()
    return {"versions": [
        {"version": row.version, "title": row.title,
         "created_at": row.created_at.isoformat() if row.created_at else None}
        for row in rows
    ]}


@router.get("/{project_id}/versions/{version}")
def get_project_version(project_id: str, version: int, user: User = Depends(get_current_user),
                         db: Session = Depends(get_auth_db)):
    try:
        parsed_id = uuid.UUID(project_id)
    except ValueError:
        raise HTTPException(404, "Project not found.")
    row = db.query(ProjectRevision).filter(
        ProjectRevision.project_id == parsed_id,
        ProjectRevision.owner_id == user.id,
        ProjectRevision.version == version,
    ).first()
    if row is None:
        raise HTTPException(404, "Project version not found.")
    return {"project_id": project_id, "version": row.version,
            "title": row.title, "manifest": row.manifest}


@router.post("/{project_id}/restore/{version}")
def restore_project_version(project_id: str, version: int, request: Request,
                            user: User = Depends(get_current_user),
                            db: Session = Depends(get_auth_db)):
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
    snapshot = db.query(ProjectRevision).filter(
        ProjectRevision.project_id == parsed_id,
        ProjectRevision.owner_id == user.id,
        ProjectRevision.version == version,
    ).first()
    if snapshot is None:
        raise HTTPException(404, "Project version not found.")
    project.version += 1
    project.title = snapshot.title
    project.manifest = snapshot.manifest
    db.add(ProjectRevision(
        project_id=project.id, owner_id=user.id, version=project.version,
        title=project.title, manifest=project.manifest,
    ))
    db.commit()
    db.refresh(project)
    return _serialize(project, include_manifest=True)
