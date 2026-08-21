from __future__ import annotations

import socket
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .models import SchedulerLock


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def default_owner() -> str:
    return f"{socket.gethostname()}:{uuid.uuid4().hex[:10]}"


def acquire_lock(session: Session, name: str, owner: str, ttl_seconds: int = 3600) -> bool:
    now = utcnow()
    session.execute(delete(SchedulerLock).where(SchedulerLock.name == name, SchedulerLock.expires_at <= now))
    session.flush()
    existing = session.scalar(select(SchedulerLock).where(SchedulerLock.name == name))
    if existing:
        return existing.owner == owner
    session.add(SchedulerLock(name=name, owner=owner, expires_at=now + timedelta(seconds=ttl_seconds)))
    try:
        session.flush()
        return True
    except IntegrityError:
        session.rollback()
        return False


def release_lock(session: Session, name: str, owner: str) -> None:
    session.execute(delete(SchedulerLock).where(SchedulerLock.name == name, SchedulerLock.owner == owner))


@contextmanager
def locked(session: Session, name: str, owner: str, ttl_seconds: int = 3600) -> Iterator[bool]:
    acquired = acquire_lock(session, name, owner, ttl_seconds)
    try:
        yield acquired
    finally:
        if acquired:
            release_lock(session, name, owner)
            session.commit()
