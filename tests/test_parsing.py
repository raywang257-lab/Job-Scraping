from __future__ import annotations

from datetime import datetime

from job_scraping.parsing import (
    JobParser,
    _merge_validated_llm_output,
    canonicalise_title,
    extract_batch,
    extract_cohorts,
    extract_deadline,
    extract_experience,
)
from job_scraping.schemas import ParsedJobFields, RawJobFacts, RecruitmentType


def facts(text: str, *, title: str = "26届-AI工程师") -> RawJobFacts:
    return RawJobFacts(
        source_key="tencent",
        source_job_id="1",
        source_url="https://join.qq.com/campus/1",
        company_name="腾讯",
        title=title,
        requirements=text,
        recruitment_type_raw="校园招聘",
    )


def test_experience_range_and_minimum() -> None:
    assert extract_experience("要求3-5年工作经验")[:2] == (3, 5)
    assert extract_experience("要求2年以上经验")[:2] == (2, None)
    assert extract_experience("要求1年工作经验")[:2] == (1, 1)


def test_fresh_graduate_does_not_invent_years() -> None:
    minimum, maximum, evidence = extract_experience("应届生，经验不限")
    assert minimum is maximum is None
    assert evidence[0].source_excerpt == "应届"


def test_cohort_short_long_and_graduation_range() -> None:
    years, raw, evidence = extract_cohorts("面向25届、2026 届，毕业时间为2025.9至2026.8")
    assert years == [2025, 2026]
    assert "25届" in raw
    assert all(item.source_excerpt for item in evidence)


def test_parser_classifies_without_overwriting_facts(settings) -> None:  # type: ignore[no-untyped-def]
    original = facts("计算机、软件工程或人工智能相关专业，3-5年经验，本科及以上，2026届")
    parsed = JobParser(settings).parse(original)
    assert parsed.canonical_title == "AI工程师"
    assert parsed.majors == ["计算机科学与技术", "人工智能"]
    assert parsed.experience_min == 3
    assert parsed.experience_max == 5
    assert parsed.cohort_years == [2026]
    assert parsed.recruitment_type == RecruitmentType.CAMPUS
    assert original.title == "26届-AI工程师"


def test_campus_without_explicit_year_requires_review(settings) -> None:  # type: ignore[no-untyped-def]
    parsed = JobParser(settings).parse(facts("应届生，本科及以上", title="开发工程师"))
    assert parsed.cohort_years == []
    assert "校招/应届岗位未明确毕业届别" in parsed.review_reasons


def test_llm_output_requires_literal_evidence() -> None:
    parsed = ParsedJobFields()
    merged = _merge_validated_llm_output(
        "需要航空宇航专业",
        parsed,
        {
            "category": {"value": "研发", "evidence": "原文不存在"},
            "majors": [
                {"value": "航空宇航", "evidence": "航空宇航专业"},
                {"value": "数学", "evidence": "数学专业"},
            ],
        },
    )
    assert merged.category == ""
    assert merged.majors == ["航空宇航"]


def test_title_normalisation() -> None:
    assert canonicalise_title("急招-软件工程师") == "软件工程师"


def test_batch_deadline_target_and_delivery(settings) -> None:  # type: ignore[no-untyped-def]
    original = facts("2027届秋招提前批，投递截止：2026年9月15日", title="AI工程师")
    parsed = JobParser(settings).parse(original)
    assert parsed.batch == "提前批"
    assert parsed.recruitment_targets == ["2027届"]
    assert parsed.deadline_at == datetime(2026, 9, 15, 23, 59, 59)
    assert parsed.delivery_method == "官网投递：https://join.qq.com/campus/1"
    assert extract_batch("春招补录")[:1] == ("春招",)
    assert extract_deadline("截止时间：9月30日", datetime(2026, 8, 21))[0] == datetime(
        2026, 9, 30, 23, 59, 59
    )
