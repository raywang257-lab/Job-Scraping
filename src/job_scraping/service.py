from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .adapters import BytedanceAdapter, MeituanAdapter, MihoyoAdapter, TencentAdapter
from .adapters.base import BaseAdapter
from .config import Settings, get_settings
from .lifecycle import LifecycleService, ensure_source, stable_json_hash
from .models import IngestEvent, Run, Source
from .schemas import FetchResult, RawJobFacts, SourceType, WechatArticleInput, WechatBatchResult

ADAPTER_TYPES: dict[str, type[BaseAdapter]] = {
    "tencent": TencentAdapter,
    "meituan": MeituanAdapter,
    "bytedance": BytedanceAdapter,
    "mihoyo": MihoyoAdapter,
}

SOURCE_METADATA = {
    "tencent": ("腾讯校园招聘", "https://join.qq.com"),
    "meituan": ("美团校园招聘", "https://zhaopin.meituan.com/web/campus"),
    "bytedance": ("字节跳动校园招聘", "https://jobs.bytedance.com/campus/position"),
    "mihoyo": ("米哈游校园招聘", "https://jobs.mihoyo.com/#/campus/position"),
}


def seed_sources(session: Session) -> None:
    for key, (name, base_url) in SOURCE_METADATA.items():
        ensure_source(
            session,
            key=key,
            name=name,
            source_type=SourceType.CAREER_SITE.value,
            base_url=base_url,
            schedule="0 */6 * * *",
        )


def run_source(session: Session, source_key: str, settings: Settings | None = None) -> Run:
    active_settings = settings or get_settings()
    lifecycle = LifecycleService(active_settings)
    if source_key not in ADAPTER_TYPES:
        raise KeyError(f"未知来源: {source_key}")
    seed_sources(session)
    source = session.scalar(select(Source).where(Source.key == source_key))
    if source is None:
        raise KeyError(f"来源未初始化: {source_key}")
    run = lifecycle.start_run(session, source_key)
    session.commit()
    try:
        result = ADAPTER_TYPES[source_key]().fetch()
        lifecycle.process(session, source, run, result)
        if result.complete:
            source.last_success_at = datetime.now(UTC).replace(tzinfo=None)
            source.consecutive_failures = 0
            source.last_error = ""
        else:
            source.consecutive_failures += 1
            source.last_error = "\n".join(result.warnings)[:2000]
    except Exception as exc:
        lifecycle.fail_run(run, exc)
        source.consecutive_failures += 1
        source.last_error = run.error_summary
    session.commit()
    return run


RECRUITMENT_KEYWORDS = ("招聘", "校招", "实习", "岗位", "职位", "任职要求", "岗位职责")
JOB_HEADING = re.compile(
    r"(?m)^(?:#{1,4}\s*)?(?:岗位(?:名称)?[:：]\s*)?(?P<title>[^\n：:]{2,40}(?:工程师|经理|运营|产品|设计师|实习生|管培生))\s*$"
)


def wechat_source_key(account_name: str) -> str:
    digest = hashlib.sha256(account_name.encode("utf-8")).hexdigest()[:10]
    return f"wechat-{digest}"


def account_company_name(account_name: str) -> str:
    cleaned = re.sub(r"(?:校园)?招聘|人才|校招|实习", "", account_name)
    return cleaned.strip("-_ ｜|·") or account_name


def article_to_job_facts(article: WechatArticleInput, source_key: str) -> list[RawJobFacts]:
    text = article.text.strip() or re.sub(r"<[^>]+>", " ", article.html)
    if article.recruitment_hint is False:
        return []
    if article.recruitment_hint is None and not any(
        keyword in f"{article.title}\n{text}" for keyword in RECRUITMENT_KEYWORDS
    ):
        return []
    matches = list(JOB_HEADING.finditer(text))
    sections: list[tuple[str, str]] = []
    if matches:
        for index, match in enumerate(matches):
            end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
            sections.append((match.group("title").strip(), text[match.end() : end].strip()))
    else:
        sections.append((article.title, text))
    company_name = account_company_name(article.account_name)
    facts: list[RawJobFacts] = []
    for index, (title, section) in enumerate(sections):
        external_id = f"{article.external_id}:{index}"
        facts.append(
            RawJobFacts(
                source_key=source_key,
                source_job_id=external_id,
                source_url=str(article.url),
                company_name=company_name,
                title=title,
                description=section,
                responsibilities=section,
                requirements=section,
                published_at=article.published_at,
                captured_at=article.captured_at,
                raw_payload={
                    **article.raw_payload,
                    "article_title": article.title,
                    "account_name": article.account_name,
                },
            )
        )
    return facts


def ingest_wechat_articles(
    session: Session,
    articles: list[WechatArticleInput],
    settings: Settings | None = None,
) -> WechatBatchResult:
    active_settings = settings or get_settings()
    lifecycle = LifecycleService(active_settings)
    accepted = duplicates = jobs_created = 0
    rejected: list[dict[str, str]] = []
    grouped: dict[str, list[RawJobFacts]] = {}
    for article in articles:
        idempotency_key = f"wechat:{article.external_id}"
        if session.scalar(select(IngestEvent).where(IngestEvent.idempotency_key == idempotency_key)):
            duplicates += 1
            continue
        source_key = wechat_source_key(article.account_name)
        facts = article_to_job_facts(article, source_key)
        if not facts:
            rejected.append({"external_id": article.external_id, "reason": "文章未识别为招聘内容"})
        grouped.setdefault(source_key, []).extend(facts)
        session.add(
            IngestEvent(
                idempotency_key=idempotency_key,
                source_key=source_key,
                payload_hash=stable_json_hash(article.model_dump(mode="json")),
            )
        )
        accepted += 1

    for source_key, facts in grouped.items():
        account_name = next(
            article.account_name
            for article in articles
            if wechat_source_key(article.account_name) == source_key
        )
        source = ensure_source(
            session,
            key=source_key,
            name=f"微信公众号：{account_name}",
            source_type=SourceType.WECHAT.value,
            base_url="https://mp.weixin.qq.com",
            schedule="0 8,22 * * *",
        )
        run = lifecycle.start_run(session, source_key)
        lifecycle.process(session, source, run, FetchResult(items=facts, complete=False))
        source.last_success_at = datetime.now(UTC).replace(tzinfo=None)
        source.consecutive_failures = 0
        source.last_error = ""
        jobs_created += run.created_count
    session.commit()
    return WechatBatchResult(
        accepted=accepted,
        duplicates=duplicates,
        jobs_created=jobs_created,
        rejected=rejected,
    )


def list_runs(session: Session, limit: int = 50) -> list[Run]:
    return list(session.scalars(select(Run).order_by(Run.started_at.desc()).limit(limit)))
