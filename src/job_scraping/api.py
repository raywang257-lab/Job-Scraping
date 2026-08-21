from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from .alerts import send_failure_alert
from .config import Settings, get_settings
from .db import get_db, init_db, is_ready, session_scope
from .feishu import FeishuSyncService, LarkBitableGateway
from .locks import default_owner, locked
from .models import Source
from .schemas import RunSummary, WechatBatchInput, WechatBatchResult
from .service import ADAPTER_TYPES, ingest_wechat_articles, list_runs, run_source, seed_sources


def _verify_token(provided: str | None, expected: str) -> None:
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="invalid bearer token")


def require_admin(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    token = authorization.removeprefix("Bearer ").strip() if authorization else None
    _verify_token(token, settings.admin_token.get_secret_value())


def require_ingest(
    settings: Annotated[Settings, Depends(get_settings)],
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    token = authorization.removeprefix("Bearer ").strip() if authorization else None
    _verify_token(token, settings.ingest_token.get_secret_value())


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    with session_scope() as session:
        seed_sources(session)
    yield


app = FastAPI(title="Job-Scraping", version="0.1.0", lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
def ready() -> dict[str, str]:
    if not is_ready():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="database unavailable")
    return {"status": "ready"}


@app.get("/api/v1/runs", response_model=list[RunSummary], dependencies=[Depends(require_admin)])
def runs(
    session: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RunSummary]:
    return [RunSummary.model_validate(item) for item in list_runs(session, limit)]


def _run_source_task(source_key: str) -> None:
    owner = default_owner()
    with (
        session_scope() as session,
        locked(session, f"source:{source_key}", owner, ttl_seconds=7200) as acquired,
    ):
        if not acquired:
            return
        run = run_source(session, source_key)
        settings = get_settings()
        if settings.feishu_enabled:
            try:
                FeishuSyncService(LarkBitableGateway(settings), settings).sync_all(session)
            except Exception as exc:
                send_failure_alert("飞书同步失败", [f"{type(exc).__name__}: {str(exc)[:500]}"])
            source = session.scalar(select(Source).where(Source.key == source_key))
            if run.status in {"failed", "partial"} and source and source.consecutive_failures >= 2:
                send_failure_alert(f"招聘采集失败：{source_key}", [run.error_summary])


@app.post(
    "/api/v1/sources/{source_key}/run",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_admin)],
)
def trigger_source(source_key: str, background_tasks: BackgroundTasks) -> dict[str, str]:
    if source_key not in ADAPTER_TYPES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unknown source")
    background_tasks.add_task(_run_source_task, source_key)
    return {"status": "accepted", "source_key": source_key}


@app.post(
    "/api/v1/ingest/wechat-articles:batch",
    response_model=WechatBatchResult,
    dependencies=[Depends(require_ingest)],
)
def ingest_wechat(
    batch: WechatBatchInput,
    session: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> WechatBatchResult:
    result = ingest_wechat_articles(session, batch.articles, settings)
    if settings.feishu_enabled:
        try:
            FeishuSyncService(LarkBitableGateway(settings), settings).sync_all(session)
        except Exception as exc:
            send_failure_alert("飞书同步失败", [f"{type(exc).__name__}: {str(exc)[:500]}"])
    return result
