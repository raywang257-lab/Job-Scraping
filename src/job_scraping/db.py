from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings, get_settings
from .models import Base


def build_engine(settings: Settings | None = None) -> Engine:
    active = settings or get_settings()
    if active.database_url.startswith("sqlite"):
        db_path = active.database_url.rsplit("///", 1)[-1]
        if db_path not in {":memory:", ""}:
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        return create_engine(
            active.database_url,
            future=True,
            connect_args={"check_same_thread": False},
        )
    return create_engine(active.database_url, future=True, pool_pre_ping=True)


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)


def init_db(active_engine: Engine | None = None) -> None:
    Base.metadata.create_all(active_engine or engine)


def is_ready(active_engine: Engine | None = None) -> bool:
    try:
        with (active_engine or engine).connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


@contextmanager
def session_scope(factory: sessionmaker[Session] | None = None) -> Generator[Session, None, None]:
    session = (factory or SessionLocal)()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Generator[Session, None, None]:
    with session_scope() as session:
        yield session
