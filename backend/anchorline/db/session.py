"""Database engine, session management, and distributed restart-safe lease locks."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from anchorline.db.models import Base, SchedulerLockRow


def normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to SQLAlchemy 2.0 + psycopg3 syntax."""
    url = raw_url.strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+psycopg" not in url:
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def build_engine(database_url: str) -> Engine:
    url = normalize_database_url(database_url)
    is_sqlite = url.startswith("sqlite:")
    kwargs: dict[str, Any] = {"future": True, "pool_pre_ping": True}
    if is_sqlite:
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_size"] = 5
        kwargs["max_overflow"] = 5
        kwargs["pool_recycle"] = 300
    engine = create_engine(url, **kwargs)
    if is_sqlite:
        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.close()
    return engine


class DatabaseManager:
    """Encapsulates SQLAlchemy engine, session factory, and schema initialization."""

    def __init__(self, database_url: str) -> None:
        self.database_url = normalize_database_url(database_url)
        self.engine = build_engine(self.database_url)
        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)

    def dispose(self) -> None:
        self.engine.dispose()

    @contextmanager
    def session(self) -> Iterator[Session]:
        db = self._session_factory()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()


def acquire_scheduler_lease(
    db: Session,
    *,
    lock_name: str,
    holder_id: str,
    ttl_seconds: int = 300,
    now_utc: datetime | None = None,
) -> bool:
    """Acquire or renew an expiring DB worker lease so overlapping ticks never collide.

    If a previous worker crashed, the lease automatically expires after ttl_seconds,
    enabling safe autonomous restart recovery without duplicate execution.
    """
    now = now_utc or datetime.now(UTC)
    expires = now + timedelta(seconds=ttl_seconds)

    row = db.execute(
        select(SchedulerLockRow).where(SchedulerLockRow.lock_name == lock_name)
    ).scalar_one_or_none()

    if row is None:
        db.add(
            SchedulerLockRow(
                lock_name=lock_name,
                holder_id=holder_id,
                acquired_at=now,
                expires_at=expires,
                last_status="RUNNING",
            )
        )
        db.flush()
        return True

    row_expires = row.expires_at
    if row_expires.tzinfo is None:
        row_expires = row_expires.replace(tzinfo=UTC)

    if row.holder_id == holder_id or row_expires <= now:
        row.holder_id = holder_id
        row.acquired_at = now
        row.expires_at = expires
        row.last_status = "RUNNING"
        db.flush()
        return True

    return False


def release_scheduler_lease(
    db: Session,
    *,
    lock_name: str,
    holder_id: str,
    status: str = "SUCCEEDED",
    metadata: dict[str, Any] | None = None,
    now_utc: datetime | None = None,
) -> None:
    """Release a held lease and record completion timestamp + status."""
    now = now_utc or datetime.now(UTC)
    row = db.execute(
        select(SchedulerLockRow).where(SchedulerLockRow.lock_name == lock_name)
    ).scalar_one_or_none()
    if row is not None and row.holder_id == holder_id:
        row.expires_at = now
        row.last_completed_at = now
        row.last_status = status
        if metadata is not None:
            row.metadata_json = metadata
        db.flush()
