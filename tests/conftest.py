from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from job_scraping.config import Settings
from job_scraping.models import Base


@pytest.fixture
def settings() -> Settings:
    root = Path(__file__).resolve().parents[1]
    return Settings(
        database_url="sqlite+pysqlite:///:memory:",
        company_overrides_path=root / "config/company_overrides.yaml",
        llm_api_key=None,
        feishu_jobs_table_id="jobs",
        feishu_companies_table_id="companies",
        feishu_sources_table_id="sources",
        feishu_runs_table_id="runs",
    )


@pytest.fixture
def session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as active_session:
        yield active_session
    engine.dispose()
