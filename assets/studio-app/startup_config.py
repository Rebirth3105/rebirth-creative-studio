"""Fail-fast validation for malformed optional production configuration."""
from __future__ import annotations

import os
from decimal import Decimal
from urllib.parse import urlparse
from typing import Mapping


def validate_startup_configuration(env: Mapping[str, str] | None = None) -> list[str]:
    values = os.environ if env is None else env
    warnings: list[str] = []

    auth_secret = values.get("AUTH_SECRET_KEY", "").strip()
    if auth_secret and len(auth_secret) < 32:
        raise ValueError("AUTH_SECRET_KEY must contain at least 32 characters.")
    if not auth_secret:
        warnings.append("Authentication is disabled until AUTH_SECRET_KEY is configured.")

    invite_code = values.get("REGISTRATION_INVITE_CODE", "").strip()
    if invite_code and len(invite_code) < 24:
        raise ValueError("REGISTRATION_INVITE_CODE must contain at least 24 characters.")

    base_url = values.get("APP_BASE_URL", "").strip()
    if values.get("ENVIRONMENT", "").lower() == "production" and not base_url:
        raise ValueError("APP_BASE_URL must be configured in production.")
    if not base_url:
        warnings.append("APP_BASE_URL is not configured; secure session cookies require the deployed HTTPS base URL.")
    if base_url:
        parsed = urlparse(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("APP_BASE_URL must be an absolute HTTP(S) URL.")
        if values.get("ENVIRONMENT", "").lower() == "production" and parsed.scheme != "https":
            raise ValueError("APP_BASE_URL must use HTTPS in production.")

    origins = [item.strip() for item in values.get("ALLOWED_ORIGINS", "").split(",") if item.strip()]
    for origin in origins:
        parsed_origin = urlparse(origin)
        if origin == "*" or parsed_origin.scheme not in {"http", "https"} or not parsed_origin.netloc or parsed_origin.path not in {"", "/"} or parsed_origin.query or parsed_origin.fragment:
            raise ValueError("ALLOWED_ORIGINS must contain exact HTTP(S) origins; wildcard origins are not permitted.")
        if values.get("ENVIRONMENT", "").lower() == "production" and parsed_origin.scheme != "https":
            raise ValueError("ALLOWED_ORIGINS must use HTTPS in production.")

    database_url = values.get("DATABASE_URL", "").strip()
    if database_url and not database_url.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
        raise ValueError("DATABASE_URL must point to PostgreSQL.")
    if not database_url:
        warnings.append("Cloud accounts, projects, and provider jobs are unavailable until DATABASE_URL is configured.")

    redis_url = values.get("REDIS_URL", "").strip()
    if redis_url and urlparse(redis_url).scheme not in {"redis", "rediss"}:
        raise ValueError("REDIS_URL must use redis:// or rediss://.")
    if not redis_url:
        warnings.append("Durable provider jobs and distributed rate limiting are unavailable until REDIS_URL is configured.")

    storage_provider = values.get("STORAGE_PROVIDER", "").strip().lower()
    if storage_provider not in {"", "s3"}:
        raise ValueError("STORAGE_PROVIDER must be empty or 's3'.")
    access_key = values.get("S3_ACCESS_KEY_ID", "").strip()
    secret_key = values.get("S3_SECRET_ACCESS_KEY", "").strip()
    if bool(access_key) != bool(secret_key):
        raise ValueError("S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY must be configured together.")
    if storage_provider == "s3" and not (values.get("S3_BUCKET") and values.get("S3_REGION")):
        warnings.append("S3 storage is selected but bucket/region are incomplete; media persistence is unavailable.")
    if storage_provider != "s3":
        warnings.append("Persistent media storage is disabled until STORAGE_PROVIDER=s3 and a private bucket are configured.")

    for name in ("AI_USER_DAILY_BUDGET_USD", "AI_GLOBAL_DAILY_BUDGET_USD"):
        raw = values.get(name, "").strip()
        if raw:
            try:
                amount = Decimal(raw)
            except Exception:
                raise ValueError(f"{name} must be a decimal amount.")
            if amount <= 0:
                raise ValueError(f"{name} must be greater than zero.")
    if not values.get("AI_USER_DAILY_BUDGET_USD", "").strip():
        warnings.append("Paid generation is disabled until AI_USER_DAILY_BUDGET_USD is configured.")

    raw_margin = values.get("AI_COST_ESTIMATE_MARGIN", "1.20").strip()
    try:
        margin = Decimal(raw_margin)
    except Exception:
        raise ValueError("AI_COST_ESTIMATE_MARGIN must be a decimal multiplier.")
    if not Decimal("1.0") <= margin <= Decimal("3.0"):
        raise ValueError("AI_COST_ESTIMATE_MARGIN must be between 1.0 and 3.0.")

    try:
        active_limit = int(values.get("MAX_ACTIVE_PROVIDER_JOBS_PER_USER", "3"))
        storage_quota = int(values.get("MAX_USER_STORAGE_BYTES", "0"))
    except Exception:
        raise ValueError("Active-job and storage quota settings must be integers.")
    if active_limit < 1:
        raise ValueError("MAX_ACTIVE_PROVIDER_JOBS_PER_USER must be positive.")
    if values.get("MAX_USER_STORAGE_BYTES", "").strip() and storage_quota < 1:
        raise ValueError("MAX_USER_STORAGE_BYTES must be positive.")
    if not values.get("MAX_USER_STORAGE_BYTES", "").strip():
        warnings.append("User media uploads are disabled until MAX_USER_STORAGE_BYTES is configured.")

    if values.get("AI_LYRICS_PROVIDER") and not (values.get("AI_LYRICS_API_KEY") or values.get("OPENAI_API_KEY")):
        warnings.append("A lyrics provider is selected but its server-side API key is missing.")
    if values.get("AI_MUSIC_PROVIDER") and not (values.get("AI_MUSIC_API_KEY") or values.get("ELEVENLABS_API_KEY")):
        warnings.append("A music provider is selected but its server-side API key is missing.")
    if values.get("AI_VIDEO_PROVIDER") and not (values.get("AI_VIDEO_API_KEY") or values.get("RUNWAYML_API_SECRET")):
        warnings.append("A video provider is selected but its server-side API key is missing.")
    if values.get("AI_IMAGE_TO_VIDEO_PROVIDER") and not (values.get("AI_IMAGE_TO_VIDEO_API_KEY") or values.get("RUNWAYML_API_SECRET")):
        warnings.append("An image-to-video provider is selected but its server-side API key is missing.")

    return warnings
