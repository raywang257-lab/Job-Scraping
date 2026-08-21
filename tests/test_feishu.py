from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import select

from job_scraping.feishu import FeishuSyncService, RemoteRecord, job_fields, serialize_fields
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


def test_sync_pulls_manual_reviews_before_upsert(session, settings) -> None:  # type: ignore[no-untyped-def]
    job = seed_job(session, settings)
    company = session.scalar(select(Company))
    assert company is not None
    gateway = FakeGateway()
    gateway.tables["companies"] = [
        RemoteRecord(
            "company-manual",
            {
                "企业外部键": company.external_key,
                "企业性质": "国有",
                "性质子类": "地方国企",
                "审核状态": "已确认",
                "证据链接": {
                    "link": "https://example.com/manual-evidence",
                    "text": "人工证据",
                },
                "证据说明": "人工核验",
            },
        )
    ]
    gateway.tables["jobs"] = [
        RemoteRecord(
            "job-manual",
            {
                "岗位外部键": job.external_key,
                "人工岗位名": "后台研发工程师",
                "人工专业": ["软件工程"],
                "人工届别": ["2026届"],
                "人工经验": "应届",
                "审核状态": "已确认",
            },
        )
    ]
    result = FeishuSyncService(gateway, settings).sync_all(session)
    session.refresh(company)
    session.refresh(job)
    assert company.ownership_group == "国有"
    assert company.ownership_subtype == "地方国企"
    assert company.review_status == "已确认"
    assert company.evidence_url == "https://example.com/manual-evidence"
    assert job.manual_overrides["canonical_title"] == "后台研发工程师"
    assert job_fields(job)["岗位名称"] == "后台研发工程师"
    assert result["companies"] == {"created": 0, "updated": 1}
    assert job.feishu_record_id == "job-manual"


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
