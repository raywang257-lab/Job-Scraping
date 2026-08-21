from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select

from job_scraping.feishu import (
    FeishuSyncService,
    RemoteRecord,
    job_fields,
    job_table_fields,
    serialize_fields,
)
from job_scraping.lifecycle import LifecycleService, ensure_source
from job_scraping.models import Company, Job
from job_scraping.schemas import FetchResult, RawJobFacts


class FakeGateway:
    def __init__(self) -> None:
        self.tables: dict[str, list[RemoteRecord]] = defaultdict(list)
        self.counter = 0

    def list_records(self, table_id: str) -> list[RemoteRecord]:
        return list(self.tables[table_id])

    def batch_create(self, table_id: str, records: list[dict[str, Any]]) -> list[RemoteRecord]:
        output = []
        for fields in records:
            self.counter += 1
            record = RemoteRecord(f"rec-{self.counter}", fields)
            self.tables[table_id].append(record)
            output.append(record)
        return output

    def batch_update(self, table_id: str, records: list[RemoteRecord]) -> list[RemoteRecord]:
        indexed = {item.record_id: item for item in self.tables[table_id]}
        for record in records:
            indexed[record.record_id] = record
        self.tables[table_id] = list(indexed.values())
        return records


def seed_job(session, settings) -> Job:  # type: ignore[no-untyped-def]
    source = ensure_source(
        session,
        key="tencent",
        name="腾讯校园招聘",
        source_type="career_site",
        base_url="https://join.qq.com",
    )
    lifecycle = LifecycleService(settings)
    run = lifecycle.start_run(session, source.key)
    lifecycle.process(
        session,
        source,
        run,
        FetchResult(
            items=[
                RawJobFacts(
                    source_key="tencent",
                    source_job_id="1",
                    source_url="https://join.qq.com/1",
                    company_name="腾讯",
                    title="软件工程师",
                    requirements="计算机专业，2026届",
                    recruitment_type_raw="校园招聘",
                )
            ]
        ),
    )
    session.commit()
    job = session.scalar(select(Job))
    assert job is not None
    return job


def test_single_table_sync_has_nine_business_fields(session, settings) -> None:  # type: ignore[no-untyped-def]
    job = seed_job(session, settings)
    company = session.scalar(select(Company))
    assert company is not None
    gateway = FakeGateway()
    result = FeishuSyncService(gateway, settings).sync_all(session)
    expected = [
        "企业性质",
        "行业大类",
        "批次",
        "招聘对象",
        "工作地点",
        "招聘岗位",
        "更新时间",
        "截止时间",
        "投递方式",
    ]
    assert [field.field_name for field in job_table_fields()] == expected
    assert list(job_fields(job)) == expected
    assert result == {"jobs": {"created": 1, "updated": 0}}
    assert company.industry_major == "互联网与信息技术"
    assert job_fields(job)["招聘对象"] == ["2026届"]
    assert job.feishu_record_id


def test_second_sync_updates_instead_of_creating_duplicates(session, settings) -> None:  # type: ignore[no-untyped-def]
    seed_job(session, settings)
    gateway = FakeGateway()
    service = FeishuSyncService(gateway, settings)
    first = service.sync_all(session)
    second = service.sync_all(session)
    assert first["jobs"]["created"] == 1
    assert second["jobs"] == {"created": 0, "updated": 1}
    assert len(gateway.tables["jobs"]) == 1


def test_datetime_serialization() -> None:
    from datetime import datetime

    result = serialize_fields({"when": datetime(2026, 8, 21, 8), "none": None, "value": 3})
    assert isinstance(result["when"], int)
    assert "none" not in result
    assert result["value"] == 3
