from __future__ import annotations

import httpx
import pytest
import respx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from job_scraping.alerts import send_failure_alert
from job_scraping.config import Settings
from job_scraping.db import init_db, is_ready, session_scope
from job_scraping.locks import acquire_lock, default_owner, locked, release_lock


def test_lock_is_exclusive_and_released(session) -> None:  # type: ignore[no-untyped-def]
    assert acquire_lock(session, "source:tencent", "owner-a") is True
    assert acquire_lock(session, "source:tencent", "owner-b") is False
    release_lock(session, "source:tencent", "owner-a")
    session.commit()
    with locked(session, "source:tencent", "owner-b") as acquired:
        assert acquired is True
    assert default_owner()


def test_database_readiness_and_session_rollback() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    init_db(engine)
    assert is_ready(engine) is True
    factory = sessionmaker(bind=engine)
    with pytest.raises(RuntimeError), session_scope(factory):
        raise RuntimeError("rollback")
    engine.dispose()


def test_alert_skips_without_webhook(settings) -> None:  # type: ignore[no-untyped-def]
    assert send_failure_alert("失败", ["原因"], settings) is False


@respx.mock
def test_alert_posts_aggregated_message() -> None:
    url = "https://open.feishu.cn/bot/v2/hook/test"
    route = respx.post(url).mock(return_value=httpx.Response(200, json={"code": 0}))
    settings = Settings(feishu_alert_webhook=url)
    assert send_failure_alert("采集失败", ["one", "two"], settings) is True
    assert route.called
    assert "one" in route.calls[0].request.content.decode()
