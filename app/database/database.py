"""Database engine, declarative base, session management, and initialization."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Generator, Optional

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "marketing_ai.db"
DEFAULT_DATABASE_URL = f"sqlite:///{DEFAULT_DB_PATH.as_posix()}"

load_dotenv(dotenv_path=PROJECT_ROOT / ".env")


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


def get_database_url() -> str:
    """Resolve the database URL from environment configuration or fallback to local SQLite."""
    configured = os.getenv("DATABASE_URL", "").strip()
    return configured or DEFAULT_DATABASE_URL


def _ensure_sqlite_directory(database_url: str) -> None:
    """Ensure the parent directory exists when using a file-backed SQLite database."""
    prefix = "sqlite:///"
    if not database_url.startswith(prefix):
        return

    raw_path = database_url[len(prefix) :]
    if not raw_path or raw_path == ":memory:":
        return

    db_path = Path(raw_path)
    if not db_path.is_absolute():
        db_path = PROJECT_ROOT / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)


def create_sqlalchemy_engine(database_url: Optional[str] = None) -> Engine:
    """Create a configured SQLAlchemy Engine instance."""
    resolved_url = database_url or get_database_url()
    _ensure_sqlite_directory(resolved_url)

    connect_args: dict[str, object] = {}
    if resolved_url.startswith("sqlite"):
        # Required when sessions may be accessed across threads in web servers/workers.
        connect_args["check_same_thread"] = False

    return create_engine(
        resolved_url,
        connect_args=connect_args,
        echo=False,
        future=True,
    )


DATABASE_URL = get_database_url()
engine = create_sqlalchemy_engine(DATABASE_URL)
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


@contextmanager
def get_db_session(
    session_factory: sessionmaker[Session] = SessionLocal,
) -> Generator[Session, None, None]:
    """Provide a transactional SQLAlchemy session scope with automatic rollback and close."""
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Generator[Session, None, None]:
    """Yield a database session for dependency-injected callers (e.g., future FastAPI routes)."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def init_db(target_engine: Optional[Engine] = None) -> None:
    """Register ORM models and create database tables if they do not already exist."""
    import app.database.models  # noqa: F401  # Ensures models attach to Base.metadata

    Base.metadata.create_all(bind=target_engine or engine)
