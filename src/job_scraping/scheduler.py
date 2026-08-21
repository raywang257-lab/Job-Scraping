from __future__ import annotations

import logging
from datetime import datetime

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from .alerts import send_failure_alert
from .config import get_settings
from .db import init_db, session_scope
from .feishu import FeishuSyncService, LarkBitableGateway
from .lifecycle import LifecycleService
from .locks import default_owner, locked
from .models import Source
from .service import ADAPTER_TYPES, run_source, seed_sources

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)
OWNER = default_owner()


def scheduled_source_run(source_key: str) -> None:
    with (
        session_scope() as session,
        locked(session, f"source:{source_key}", OWNER, ttl_seconds=7200) as acquired,
    ):
        if not acquired:
            logger.info("source_run_skipped source=%s reason=lock_held", source_key)
            return
        run = run_source(session, source_key)
        logger.info(
            "source_run_finished source=%s status=%s created=%s updated=%s inactive=%s",
            source_key,
            run.status,
            run.created_count,
            run.updated_count,
            run.deactivated_count,
        )
        settings = get_settings()
        if settings.feishu_enabled:
            try:
                FeishuSyncService(LarkBitableGateway(settings), settings).sync_all(session)
            except Exception as exc:
                logger.exception("feishu_sync_failed")
                send_failure_alert("飞书同步失败", [f"{type(exc).__name__}: {str(exc)[:500]}"])
        source = session.scalar(select(Source).where(Source.key == source_key))
        if run.status in {"failed", "partial"} and source and source.consecutive_failures >= 2:
            send_failure_alert(f"招聘采集失败：{source_key}", [run.error_summary])


def cleanup_snapshots() -> None:
    with session_scope() as session:
        count = LifecycleService().cleanup_snapshots(session)
        logger.info("snapshot_cleanup removed=%s", count)


def main() -> None:
    settings = get_settings()
    init_db()
    with session_scope() as session:
        seed_sources(session)
    scheduler = BlockingScheduler(timezone=settings.timezone)
    for source_key in ADAPTER_TYPES:
        scheduler.add_job(
            scheduled_source_run,
            trigger=CronTrigger.from_crontab("0 */6 * * *", timezone=settings.timezone),
            args=[source_key],
            id=f"source-{source_key}",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=1800,
        )
    scheduler.add_job(
        cleanup_snapshots,
        trigger=CronTrigger(hour=3, minute=20, timezone=settings.timezone),
        id="cleanup-snapshots",
        replace_existing=True,
    )
    logger.info("scheduler_started timezone=%s time=%s", settings.timezone, datetime.now().isoformat())
    scheduler.start()


if __name__ == "__main__":
    main()
