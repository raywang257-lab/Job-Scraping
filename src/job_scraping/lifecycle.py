from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .models import Company, Job, JobVersion, RawSnapshot, Run, Source
from .ownership import (
    company_external_key,
    load_company_overrides,
    resolve_industry_major,
    resolve_ownership,
    validate_subtype,
)
from .parsing import JobParser
from .schemas import (
    FetchResult,
    JobStatus,
    OwnershipReviewStatus,
    OwnershipSuggestion,
    RawJobFacts,
    RunStatus,
)

TRACKING_PARAMETERS = {"from", "ref", "source", "utm_campaign", "utm_content", "utm_medium", "utm_source"}


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def stable_json_hash(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def normalise_url(url: str) -> str:
    parts = urlsplit(url.strip())
    query = urlencode(
        sorted((key, value) for key, value in parse_qsl(parts.query) if key not in TRACKING_PARAMETERS)
    )
    path = re.sub(r"/{2,}", "/", parts.path).rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, parts.fragment))


def job_external_key(facts: RawJobFacts) -> tuple[str, str]:
    source_job_id = facts.source_job_id.strip()
    if not source_job_id:
        source_job_id = stable_json_hash(normalise_url(facts.source_url))[:24]
    return f"{facts.source_key}:{source_job_id}", source_job_id


def facts_for_hash(facts: RawJobFacts) -> dict[str, Any]:
    payload = facts.model_dump(mode="json", exclude={"captured_at", "raw_payload"})
    payload["source_url"] = normalise_url(facts.source_url)
    return payload


def ensure_source(
    session: Session,
    *,
    key: str,
    name: str,
    source_type: str,
    base_url: str,
    schedule: str = "0 */6 * * *",
) -> Source:
    source = session.scalar(select(Source).where(Source.key == key))
    if source:
        return source
    source = Source(key=key, name=name, source_type=source_type, base_url=base_url, schedule=schedule)
    session.add(source)
    session.flush()
    return source


def ensure_company(session: Session, facts: RawJobFacts, settings: Settings) -> Company:
    key = company_external_key(facts.company_name, facts.employer_entity_name)
    company = session.scalar(select(Company).where(Company.external_key == key))
    if company:
        if company.industry_major == "未确认":
            company.industry_major = resolve_industry_major(facts.company_name)
        return company
    overrides = load_company_overrides(settings.company_overrides_path)
    suggestion = resolve_ownership(facts.company_name, overrides=overrides)
    company = Company(
        external_key=key,
        name=facts.company_name,
        legal_entity_name=facts.employer_entity_name,
        ownership_group=suggestion.ownership_group.value,
        ownership_subtype=suggestion.ownership_subtype,
        industry_major=resolve_industry_major(facts.company_name),
        ownership_confidence=suggestion.confidence,
        evidence_url=suggestion.evidence_url,
        evidence_summary=suggestion.evidence_summary,
        review_status=suggestion.review_status.value,
    )
    session.add(company)
    session.flush()
    return company


def apply_verified_ownership(company: Company, suggestion: OwnershipSuggestion) -> None:
    if suggestion.review_status != OwnershipReviewStatus.VERIFIED:
        raise ValueError("仅允许写入已人工确认的企业性质")
    validate_subtype(suggestion.ownership_group, suggestion.ownership_subtype)
    company.ownership_group = suggestion.ownership_group.value
    company.ownership_subtype = suggestion.ownership_subtype
    company.ownership_confidence = 1.0
    company.evidence_url = suggestion.evidence_url
    company.evidence_summary = suggestion.evidence_summary
    company.review_status = suggestion.review_status.value
    if company.verified_at is None:
        company.verified_at = utcnow()


class LifecycleService:
    def __init__(self, settings: Settings | None = None, parser: JobParser | None = None) -> None:
        self.settings = settings or get_settings()
        self.parser = parser or JobParser(self.settings)

    def start_run(self, session: Session, source_key: str) -> Run:
        run = Run(source_key=source_key, status=RunStatus.RUNNING.value)
        session.add(run)
        session.flush()
        return run

    def fail_run(self, run: Run, error: Exception) -> None:
        run.status = RunStatus.FAILED.value
        run.error_count += 1
        run.error_summary = f"{type(error).__name__}: {str(error)[:500]}"
        run.finished_at = utcnow()

    def process(self, session: Session, source: Source, run: Run, result: FetchResult) -> Run:
        seen_job_ids: set[str] = set()
        for facts in result.items:
            external_key, source_job_id = job_external_key(facts)
            seen_job_ids.add(source_job_id)
            raw_hash = stable_json_hash(facts_for_hash(facts))
            parsed = self.parser.parse(facts)
            company = ensure_company(session, facts, self.settings)
            job = session.scalar(select(Job).where(Job.external_key == external_key))
            session.add(
                RawSnapshot(
                    source_key=facts.source_key,
                    external_key=external_key,
                    content_hash=raw_hash,
                    payload=facts.raw_payload or facts.model_dump(mode="json"),
                    captured_at=facts.captured_at,
                )
            )
            if job is None:
                job = Job(
                    external_key=external_key,
                    source_id=source.id,
                    source_job_id=source_job_id,
                    source_url=normalise_url(facts.source_url),
                    company_id=company.id,
                    content_hash=raw_hash,
                    title_raw=facts.title,
                )
                self._apply_fields(job, facts, parsed.model_dump(mode="json"))
                session.add(job)
                session.flush()
                self._append_version(session, job, facts, parsed.model_dump(mode="json"), raw_hash)
                run.created_count += 1
                continue

            reactivated = job.status == JobStatus.INACTIVE.value
            job.last_seen_at = facts.captured_at
            job.missing_count = 0
            job.status = JobStatus.ACTIVE.value
            if job.content_hash != raw_hash:
                job.content_hash = raw_hash
                job.source_url = normalise_url(facts.source_url)
                job.company_id = company.id
                self._apply_fields(job, facts, parsed.model_dump(mode="json"))
                self._append_version(session, job, facts, parsed.model_dump(mode="json"), raw_hash)
                run.updated_count += 1
            elif reactivated:
                run.updated_count += 1
            else:
                run.unchanged_count += 1

        if result.complete:
            unseen = session.scalars(
                select(Job).where(
                    Job.source_id == source.id,
                    Job.status == JobStatus.ACTIVE.value,
                    Job.source_job_id.not_in(seen_job_ids),
                )
            ).all()
            for job in unseen:
                job.missing_count += 1
                if job.missing_count >= 2:
                    job.status = JobStatus.INACTIVE.value
                    run.deactivated_count += 1

        run.complete = result.complete
        run.status = RunStatus.SUCCEEDED.value if result.complete else RunStatus.PARTIAL.value
        run.error_count = len(result.warnings)
        run.error_summary = "\n".join(result.warnings)[:2000]
        run.finished_at = utcnow()
        return run

    @staticmethod
    def _apply_fields(job: Job, facts: RawJobFacts, parsed: dict[str, Any]) -> None:
        job.employer_entity_name = facts.employer_entity_name
        job.title_raw = facts.title
        job.canonical_title = parsed["canonical_title"]
        job.category_raw = facts.category_raw
        job.category = parsed["category"]
        job.majors = parsed["majors"]
        job.locations = facts.locations
        job.education_raw = facts.education_raw
        job.education = parsed["education"]
        job.experience_raw = facts.experience_raw
        job.experience_min = parsed["experience_min"]
        job.experience_max = parsed["experience_max"]
        job.recruitment_type_raw = facts.recruitment_type_raw
        job.recruitment_type = parsed["recruitment_type"]
        job.cohort_raw = parsed["cohort_raw"]
        job.cohort_years = parsed["cohort_years"]
        job.batch = parsed["batch"]
        job.recruitment_targets = parsed["recruitment_targets"]
        job.deadline_at = parsed["deadline_at"]
        job.delivery_method = parsed["delivery_method"]
        job.description = facts.description
        job.responsibilities = facts.responsibilities
        job.requirements = facts.requirements
        job.published_at = facts.published_at
        job.extraction_confidence = parsed["confidence"]
        job.extraction_evidence = parsed["evidence"]
        job.review_reasons = parsed["review_reasons"]
        job.last_seen_at = facts.captured_at

    @staticmethod
    def _append_version(
        session: Session,
        job: Job,
        facts: RawJobFacts,
        parsed: dict[str, Any],
        content_hash: str,
    ) -> None:
        session.add(
            JobVersion(
                job_id=job.id,
                content_hash=content_hash,
                facts=facts.model_dump(mode="json", exclude={"raw_payload"}),
                parsed_fields=parsed,
                captured_at=facts.captured_at,
            )
        )

    def cleanup_snapshots(self, session: Session) -> int:
        cutoff = utcnow() - timedelta(days=self.settings.raw_snapshot_retention_days)
        result = session.execute(delete(RawSnapshot).where(RawSnapshot.captured_at < cutoff))
        return int(getattr(result, "rowcount", 0) or 0)
