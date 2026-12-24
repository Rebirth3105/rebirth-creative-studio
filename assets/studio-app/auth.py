"""Password hashing and signed session token primitives."""
from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError


SESSION_TTL_SECONDS = 12 * 60 * 60
TOKEN_ISSUER = "rebirth-creative-studio"
_password_hasher = PasswordHasher()


def _secret() -> str:
    value = os.getenv("AUTH_SECRET_KEY", "")
    if len(value) < 32:
        raise RuntimeError("AUTH_SECRET_KEY must contain at least 32 characters.")
    return value


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError("Password must be between 12 and 128 characters.")
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, TypeError):
        return False


def issue_session_token(user_id: str, now: datetime | None = None) -> tuple[str, uuid.UUID, str, datetime]:
    issued = now or datetime.now(timezone.utc)
    session_id = uuid.uuid4()
    expires = issued + timedelta(seconds=SESSION_TTL_SECONDS)
    payload = {
        "sub": str(uuid.UUID(str(user_id))),
        "sid": str(session_id),
        "iss": TOKEN_ISSUER,
        "iat": int(issued.timestamp()),
        "exp": int(expires.timestamp()),
    }
    token = jwt.encode(payload, _secret(), algorithm="HS256")
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return token, session_id, digest, expires


def decode_session_token(token: str) -> dict[str, Any]:
    return jwt.decode(
        token,
        _secret(),
        algorithms=["HS256"],
        issuer=TOKEN_ISSUER,
        options={"require": ["sub", "sid", "iss", "iat", "exp"]},
    )
