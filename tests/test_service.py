from __future__ import annotations

from sqlalchemy import func, select

from job_scraping.models import IngestEvent, Job, Run, Source
from job_scraping.schemas import WechatArticleInput
from job_scraping.service import (
    account_company_name,
    article_to_job_facts,
    ingest_wechat_articles,
    wechat_source_key,
)


def article(external_id: str = "wx-1") -> WechatArticleInput:
    return WechatArticleInput(
        external_id=external_id,
        account_name="某科技校园招聘",
        title="2026届校园招聘",
        url="https://mp.weixin.qq.com/s/example",
        text=("## 后台开发工程师\n计算机专业，2026届，本科及以上\n## 产品经理\n负责产品规划，应届生"),
    )


def test_article_split_and_company_cleanup() -> None:
    value = article()
    facts = article_to_job_facts(value, wechat_source_key(value.account_name))
    assert [item.title for item in facts] == ["后台开发工程师", "产品经理"]
    assert account_company_name(value.account_name) == "某科技"


def test_non_recruitment_article_is_rejected() -> None:
    value = WechatArticleInput(
        external_id="news-1",
        account_name="某公司",
        title="公司新闻",
        url="https://mp.weixin.qq.com/s/news",
        text="今天发布了一款新产品。",
    )
    assert article_to_job_facts(value, "wechat-news") == []


def test_wechat_ingest_auth_payload_semantics_and_idempotency(session, settings) -> None:  # type: ignore[no-untyped-def]
    first = ingest_wechat_articles(session, [article()], settings)
    second = ingest_wechat_articles(session, [article()], settings)
    assert first.accepted == 1 and first.jobs_created == 2
    assert second.accepted == 0 and second.duplicates == 1
    assert session.scalar(select(func.count(Job.id))) == 2
    assert session.scalar(select(func.count(IngestEvent.id))) == 1
    assert session.scalar(select(func.count(Run.id))) == 1
    source = session.scalar(select(Source))
    assert source is not None
    assert source.schedule == "0 8,22 * * *"


def test_explicit_non_recruitment_hint_is_rejected(session, settings) -> None:  # type: ignore[no-untyped-def]
    value = article("wx-2").model_copy(update={"recruitment_hint": False})
    result = ingest_wechat_articles(session, [value], settings)
    assert result.accepted == 1
    assert result.jobs_created == 0
    assert result.rejected[0]["reason"] == "文章未识别为招聘内容"
