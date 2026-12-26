"""Invite-only authentication endpoints with revocable HttpOnly sessions and CSRF."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from functools import lru_cache

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, Field
from redis import Redis
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth import decode_session_token, hash_password, issue_session_token, verify_password
from database import get_session
from models import User, UserSession


router = APIRouter(prefix="/api/auth", tags=["authentication"])
SESSION_COOKIE = "rebirth_session"
CSRF_COOKIE = "rebirth_csrf"
_memory_hits: dict[str, deque[float]] = defaultdict(deque)
_memory_lock = threading.Lock()


class RegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=12, max_length=128)
    invite_code: str = Field(min_length=1, max_length=256)


class LoginRequest(BaseModel):
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=1, max_length=128)



def get_auth_db():
    try:
        yield from get_session()
    except RuntimeError:
        raise HTTPException(503, "Authentication database is not configured or unavailable.")


def _secure_cookie() -> bool:
    return os.getenv("APP_BASE_URL", "").strip().lower().startswith("https://")


def _set_cookies(response: Response, token: str) -> None:
    csrf = secrets.token_urlsafe(32)
    response.set_cookie(
        SESSION_COOKIE, token, max_age=12 * 60 * 60, httponly=True,
        secure=_secure_cookie(), samesite="lax", path="/",
    )
    response.set_cookie(
        CSRF_COOKIE, csrf, max_age=12 * 60 * 60, httponly=False,
        secure=_secure_cookie(), samesite="lax", path="/",
    )


def require_csrf(request: Request) -> None:
    cookie = request.cookies.get(CSRF_COOKIE, "")
    header = request.headers.get("x-csrf-token", "")
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise HTTPException(403, "CSRF validation failed.")


@lru_cache(maxsize=1)
def _redis_client() -> Redis | None:
    url = os.getenv("REDIS_URL", "").strip()
    return Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2) if url else None


def _rate_limit(request: Request, action: str, limit: int = 10, window: int = 600) -> None:
    host = request.client.host if request.client else "unknown"
    key = hashlib.sha256(f"{action}:{host}".encode("utf-8")).hexdigest()
    client = _redis_client()
    if client is not None:
        try:
            count = int(client.incr(f"rebirth:auth:{key}"))
            if count == 1:
                client.expire(f"rebirth:auth:{key}", window)
        except Exception:
            raise HTTPException(503, "Authentication rate limiter is unavailable.")
    else:
        # Local single-process fallback. Production deployments must configure Redis.
        now = time.monotonic()
        with _memory_lock:
            hits = _memory_hits[key]
            while hits and hits[0] <= now - window:
                hits.popleft()
            if len(hits) >= limit:
                raise HTTPException(429, "Too many authentication attempts. Try again later.")
            hits.append(now)
        return
    if count > limit:
        raise HTTPException(429, "Too many authentication attempts. Try again later.")


def _email(value: str) -> str:
    # Bound input size before parsing, then use a maintained parser rather than
    # a backtracking regex on attacker-controlled registration/login input.
    if not isinstance(value, str) or len(value) > 320:
        raise HTTPException(422, "Enter a valid email address.")
    try:
        parsed = validate_email(value.strip(), check_deliverability=False)
    except EmailNotValidError:
        raise HTTPException(422, "Enter a valid email address.")
    return parsed.normalized.lower()

def _new_session(user: User, db: Session, response: Response) -> None:
    token, session_id, digest, expires = issue_session_token(str(user.id))
    db.add(UserSession(
        id=session_id, user_id=user.id, token_sha256=digest, expires_at=expires,
    ))
    db.commit()
    _set_cookies(response, token)


def get_current_user(request: Request, db: Session = Depends(get_auth_db)) -> User:
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        raise HTTPException(401, "Authentication required.")
    try:
        claims = decode_session_token(token)
        user_id = uuid.UUID(claims["sub"])
        session_id = uuid.UUID(claims["sid"])
    except (jwt.InvalidTokenError, ValueError, KeyError, RuntimeError):
        raise HTTPException(401, "Session is invalid or expired.")
    session_row = db.get(UserSession, session_id)
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    expires_at = session_row.expires_at if session_row is not None else now
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if (
        session_row is None
        or session_row.user_id != user_id
        or session_row.revoked_at is not None
        or expires_at <= now
        or not hmac.compare_digest(session_row.token_sha256, digest)
    ):
        raise HTTPException(401, "Session is invalid or expired.")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(401, "Account is inactive.")
    return user


@router.get("/csrf")
def csrf_token(response: Response, request: Request):
    token = request.cookies.get(CSRF_COOKIE)
    if not token:
        token = secrets.token_urlsafe(32)
        response.set_cookie(
            CSRF_COOKIE, token, max_age=12 * 60 * 60, httponly=False,
            secure=_secure_cookie(), samesite="lax", path="/",
        )
    return {"csrf_token": token}


@router.post("/register")
def register(body: RegisterRequest, request: Request, response: Response,
             db: Session = Depends(get_auth_db)):
    _rate_limit(request, "register", limit=5)
    require_csrf(request)
    invite = os.getenv("REGISTRATION_INVITE_CODE", "")
    if not invite or not hmac.compare_digest(body.invite_code, invite):
        raise HTTPException(403, "Registration invitation is invalid or disabled.")
    email = _email(body.email)
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email already exists.")
    user = User(email=email, password_hash=hash_password(body.password), is_active=True)
    db.add(user)
    try:
        db.commit()
        db.refresh(user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An account with this email already exists.")
    _new_session(user, db, response)
    return {"id": str(user.id), "email": user.email}


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response,
          db: Session = Depends(get_auth_db)):
    _rate_limit(request, "login", limit=10)
    require_csrf(request)
    email = _email(body.email)
    user = db.query(User).filter(User.email == email).first()
    if user is None or not user.is_active or not verify_password(user.password_hash, body.password):
        raise HTTPException(401, "Email or password is incorrect.")
    _new_session(user, db, response)
    return {"id": str(user.id), "email": user.email}


@router.post("/logout")
def logout(request: Request, response: Response, user: User = Depends(get_current_user),
           db: Session = Depends(get_auth_db)):
    require_csrf(request)
    token = request.cookies.get(SESSION_COOKIE, "")
    try:
        claims = decode_session_token(token)
        session_id = uuid.UUID(claims["sid"])
    except (jwt.InvalidTokenError, ValueError, KeyError, RuntimeError):
        session_id = None
    if session_id:
        session_row = db.get(UserSession, session_id)
        if session_row and session_row.user_id == user.id and session_row.revoked_at is None:
            session_row.revoked_at = datetime.now(timezone.utc)
            db.commit()
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_secure_cookie(), samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=_secure_cookie(), samesite="lax")
    return {"logged_out": True}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"id": str(user.id), "email": user.email}
