"""Lazy PostgreSQL connection helpers; importing the app never opens a DB connection."""
from __future__ import annotations

import os
from functools import lru_cache
from collections.abc import Generator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def normalize_database_url(value: str) -> str:
    value = value.strip()
    if value.startswith("postgres://"):
        value = "postgresql+psycopg://" + value[len("postgres://"):]
    elif value.startswith("postgresql://"):
        value = "postgresql+psycopg://" + value[len("postgresql://"):]
    if not value.startswith("postgresql+psycopg://"):
        raise ValueError("DATABASE_URL must use PostgreSQL with the psycopg driver.")
    return value


@lru_cache(maxsize=8)
def _engine_for_url(normalized_url: str) -> Engine:
    return create_engine(
        normalized_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        pool_recycle=1800,
    )


def build_engine(database_url: str | None = None) -> Engine:
    configured = database_url or os.getenv("DATABASE_URL")
    if not configured:
        raise RuntimeError("DATABASE_URL is not configured; persistent cloud projects are unavailable.")
    return _engine_for_url(normalize_database_url(configured))


def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session() -> Generator[Session, None, None]:
    engine = build_engine()
    factory = session_factory(engine)
    with factory() as session:
        yield session
