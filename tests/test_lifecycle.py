from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from job_scraping.lifecycle import LifecycleService, ensure_source, job_external_key, normalise_url
from job_scraping.models import Job, JobVersion, RawSnapshot
from job_scraping.schemas import FetchResult, JobStatus, RawJobFacts, RunStatus


def make_facts(
    *, requirements: str = "计算机专业，2026届", captured_at: datetime | None = None
) -> RawJobFacts:
    return RawJobFacts(
        source_key="tencent",
        source_job_id="job-1",
        source_url="https://join.qq.com/post/1?utm_source=test",
        company_name="腾讯",
        title="软件工程师",
        locations=["深圳", "北京"],
        requirements=requirements,
        recruitment_type_raw="校园招聘",
        captured_at=captured_at or datetime(2026, 8, 21, 8),
    )


def setup_source(session):  # type: ignore[no-untyped-def]
    return ensure_source(
        session,
        key="tencent",
        name="腾讯校园招聘",
        source_type="career_site",
        base_url="https://join.qq.com",
    )


def process(session, lifecycle, source, result):  # type: ignore[no-untyped-def]
    run = lifecycle.start_run(session, source.key)
    lifecycle.process(session, source, run, result)
    session.commit()
    return run


def test_duplicate_change_history_and_manual_overrides(session, settings) -> None:  # type: ignore[no-untyped-def]
    source = setup_source(session)
    lifecycle = LifecycleService(settings)
    first = process(session, lifecycle, source, FetchResult(items=[make_facts()]))
    assert first.created_count == 1
    job = session.scalar(select(Job))
    assert job is not None
    job.manual_overrides = {"canonical_title": "人工确认标题"}
    session.commit()

    duplicate = process(session, lifecycle, source, FetchResult(items=[make_facts()]))
    assert duplicate.unchanged_count == 1
    assert session.scalar(select(func.count(Job.id))) == 1

    changed = process(
        session,
        lifecycle,
        source,
        FetchResult(items=[make_facts(requirements="计算机专业，2026届，本科及以上")]),
    )
    assert changed.updated_count == 1
    session.refresh(job)
    assert job.manual_overrides == {"canonical_title": "人工确认标题"}
    assert session.scalar(select(func.count(JobVersion.id))) == 2
    assert session.scalar(select(func.count(RawSnapshot.id))) == 3


def test_only_two_complete_misses_deactivate_and_reappearance_recovers(session, settings) -> None:  # type: ignore[no-untyped-def]
    source = setup_source(session)
    lifecycle = LifecycleService(settings)
    process(session, lifecycle, source, FetchResult(items=[make_facts()]))
    partial = process(session, lifecycle, source, FetchResult(items=[], complete=False))
    job = session.scalar(select(Job))
    assert job is not None
    assert partial.status == RunStatus.PARTIAL.value
    assert job.missing_count == 0

    first_miss = process(session, lifecycle, source, FetchResult(items=[]))
    session.refresh(job)
    assert first_miss.deactivated_count == 0
    assert job.status == JobStatus.ACTIVE.value
    assert job.missing_count == 1

    second_miss = process(session, lifecycle, source, FetchResult(items=[]))
    session.refresh(job)
    assert second_miss.deactivated_count == 1
    assert job.status == JobStatus.INACTIVE.value

    recovered = process(
        session,
        lifecycle,
        source,
        FetchResult(items=[make_facts(captured_at=datetime(2026, 8, 22, 8))]),
    )
    session.refresh(job)
    assert recovered.updated_count == 1
    assert job.status == JobStatus.ACTIVE.value
    assert job.missing_count == 0


def test_failed_run_does_not_touch_jobs(session, settings) -> None:  # type: ignore[no-untyped-def]
    source = setup_source(session)
    lifecycle = LifecycleService(settings)
    process(session, lifecycle, source, FetchResult(items=[make_facts()]))
    run = lifecycle.start_run(session, source.key)
    lifecycle.fail_run(run, RuntimeError("network unavailable"))
    session.commit()
    job = session.scalar(select(Job))
    assert run.status == RunStatus.FAILED.value
    assert job is not None and job.status == JobStatus.ACTIVE.value and job.missing_count == 0


def test_snapshot_retention_and_stable_url_fallback(session, settings) -> None:  # type: ignore[no-untyped-def]
    source = setup_source(session)
    lifecycle = LifecycleService(settings)
    old = make_facts(captured_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(days=181))
    process(session, lifecycle, source, FetchResult(items=[old]))
    assert lifecycle.cleanup_snapshots(session) == 1
    no_id = old.model_copy(update={"source_job_id": ""})
    key, generated_id = job_external_key(no_id)
    assert key == f"tencent:{generated_id}"
    assert "utm_source" not in normalise_url(no_id.source_url)
