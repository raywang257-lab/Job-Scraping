from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from openai import OpenAI

from .config import Settings, get_settings
from .schemas import Evidence, ParsedJobFields, RawJobFacts, RecruitmentType

MAJOR_ALIASES: dict[str, tuple[str, ...]] = {
    "计算机科学与技术": ("计算机", "软件工程", "网络工程", "信息安全"),
    "人工智能": ("人工智能", "智能科学", "机器学习", "深度学习"),
    "电子信息": ("电子信息", "通信工程", "微电子", "集成电路"),
    "数学": ("数学", "应用数学", "统计学", "数据科学"),
    "自动化": ("自动化", "控制科学", "机器人"),
    "机械工程": ("机械", "机械工程", "机械设计"),
    "飞行器设计": ("飞行器", "航空宇航", "空气动力"),
    "经济学": ("经济学", "金融学", "国际贸易"),
    "工商管理": ("工商管理", "市场营销", "人力资源", "会计学", "财务管理"),
    "新闻传播": ("新闻", "传播学", "广告学", "编导"),
    "设计学": ("设计学", "视觉传达", "工业设计", "交互设计", "数字媒体"),
    "法学": ("法学", "法律"),
    "中国语言文学": ("中文", "汉语言文学", "中国语言文学"),
}

TITLE_PREFIXES = re.compile(r"^(?:急招|校招|社招|实习生?|202\d届|\d{2}届)[-_—·\s]*")
EXPERIENCE_RANGE = re.compile(r"(?P<min>\d+)\s*(?:[-–—~至到])\s*(?P<max>\d+)\s*年")
EXPERIENCE_MIN = re.compile(r"(?P<min>\d+)\s*年(?:以上|及以上|起)")
EXPERIENCE_EXACT = re.compile(r"(?<![-–—~至到\d])(?P<years>\d+)\s*年(?:左右)?(?:工作)?经验")
COHORT_SHORT = re.compile(r"(?<!\d)(?P<year>2[0-9])\s*届")
COHORT_LONG = re.compile(r"(?<!\d)(?P<year>20[0-9]{2})\s*届")
GRADUATION_CONTEXT = re.compile(
    r"(?:毕业(?:时间|年份)?|graduat(?:e|ion))[^\n。；;]{0,80}",
    re.I,
)
FOUR_DIGIT_YEAR = re.compile(r"20[0-9]{2}")
EDUCATION_TERMS = ("博士", "硕士", "研究生", "本科", "大专", "专科", "学历不限")
DEADLINE_PATTERNS = (
    re.compile(r"(?:截止(?:时间|日期)?|网申截止|投递截止)[：:\s]*(?P<year>20\d{2})[年./-](?P<month>\d{1,2})[月./-](?P<day>\d{1,2})日?"),
    re.compile(r"(?:截止(?:时间|日期)?|网申截止|投递截止)[：:\s]*(?P<month>\d{1,2})月(?P<day>\d{1,2})日"),
)
EMAIL_PATTERN = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.I)


def _excerpt(text: str, match: re.Match[str], radius: int = 28) -> str:
    return text[max(0, match.start() - radius) : min(len(text), match.end() + radius)].strip()


def canonicalise_title(title: str) -> str:
    cleaned = TITLE_PREFIXES.sub("", title.strip())
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip("-_—· ") or title.strip()


def extract_experience(text: str) -> tuple[int | None, int | None, list[Evidence]]:
    evidence: list[Evidence] = []
    if any(token in text for token in ("应届", "经验不限", "无经验要求")):
        token = next(token for token in ("应届", "经验不限", "无经验要求") if token in text)
        evidence.append(
            Evidence(
                field="experience",
                value="未限定年限",
                source_excerpt=token,
                method="rule",
                confidence=0.98,
            )
        )
        return None, None, evidence
    match = EXPERIENCE_RANGE.search(text)
    if match:
        minimum, maximum = int(match.group("min")), int(match.group("max"))
        evidence.append(
            Evidence(
                field="experience",
                value=f"{minimum}-{maximum}",
                source_excerpt=_excerpt(text, match),
                method="rule",
                confidence=0.99,
            )
        )
        return minimum, maximum, evidence
    match = EXPERIENCE_MIN.search(text)
    if match:
        minimum = int(match.group("min"))
        evidence.append(
            Evidence(
                field="experience",
                value=f">={minimum}",
                source_excerpt=_excerpt(text, match),
                method="rule",
                confidence=0.99,
            )
        )
        return minimum, None, evidence
    match = EXPERIENCE_EXACT.search(text)
    if match:
        years = int(match.group("years"))
        evidence.append(
            Evidence(
                field="experience",
                value=str(years),
                source_excerpt=_excerpt(text, match),
                method="rule",
                confidence=0.94,
            )
        )
        return years, years, evidence
    return None, None, evidence


def extract_cohorts(text: str) -> tuple[list[int], str, list[Evidence]]:
    years: set[int] = set()
    snippets: list[str] = []
    evidence: list[Evidence] = []
    for match in COHORT_LONG.finditer(text):
        year = int(match.group("year"))
        years.add(year)
        snippets.append(match.group(0))
        evidence.append(
            Evidence(
                field="cohort",
                value=str(year),
                source_excerpt=_excerpt(text, match),
                method="rule",
                confidence=0.99,
            )
        )
    for match in COHORT_SHORT.finditer(text):
        year = 2000 + int(match.group("year"))
        years.add(year)
        snippets.append(match.group(0))
        evidence.append(
            Evidence(
                field="cohort",
                value=str(year),
                source_excerpt=_excerpt(text, match),
                method="rule",
                confidence=0.98,
            )
        )
    for context_match in GRADUATION_CONTEXT.finditer(text):
        context = context_match.group(0)
        for year_match in FOUR_DIGIT_YEAR.finditer(context):
            year = int(year_match.group(0))
            years.add(year)
            snippets.append(context)
            evidence.append(
                Evidence(
                    field="cohort",
                    value=str(year),
                    source_excerpt=context,
                    method="rule",
                    confidence=0.9,
                )
            )
    raw = "、".join(dict.fromkeys(snippets))
    return sorted(years), raw, evidence


def extract_majors(text: str) -> tuple[list[str], list[Evidence]]:
    majors: list[str] = []
    evidence: list[Evidence] = []
    for canonical, aliases in MAJOR_ALIASES.items():
        for alias in aliases:
            index = text.find(alias)
            if index < 0:
                continue
            majors.append(canonical)
            evidence.append(
                Evidence(
                    field="majors",
                    value=canonical,
                    source_excerpt=text[max(0, index - 24) : index + len(alias) + 24].strip(),
                    method="rule",
                    confidence=0.92,
                )
            )
            break
    return majors, evidence


def extract_education(text: str) -> tuple[str, list[Evidence]]:
    for term in EDUCATION_TERMS:
        index = text.find(term)
        if index >= 0:
            value = "硕士" if term == "研究生" else term
            return value, [
                Evidence(
                    field="education",
                    value=value,
                    source_excerpt=text[max(0, index - 24) : index + len(term) + 24].strip(),
                    method="rule",
                    confidence=0.94,
                )
            ]
    return "", []


def extract_recruitment_type(text: str) -> tuple[RecruitmentType, list[Evidence]]:
    mapping = (
        (RecruitmentType.MANAGEMENT_TRAINEE, ("管培生", "管理培训生")),
        (RecruitmentType.INTERNSHIP, ("实习生", "日常实习", "暑期实习")),
        (RecruitmentType.CAMPUS, ("校招", "校园招聘", "应届")),
        (RecruitmentType.SOCIAL, ("社招", "社会招聘")),
    )
    for value, tokens in mapping:
        for token in tokens:
            index = text.find(token)
            if index >= 0:
                return value, [
                    Evidence(
                        field="recruitment_type",
                        value=value.value,
                        source_excerpt=text[max(0, index - 20) : index + len(token) + 20].strip(),
                        method="rule",
                        confidence=0.98,
                    )
                ]
    return RecruitmentType.UNKNOWN, []


def extract_batch(text: str) -> tuple[str, list[Evidence]]:
    mapping = (
        ("提前批", ("提前批",)),
        ("秋招", ("秋招", "秋季校园招聘")),
        ("春招", ("春招", "春季校园招聘")),
        ("补录", ("补录", "补招")),
        ("暑期实习", ("暑期实习",)),
        ("日常实习", ("日常实习",)),
        ("实习", ("实习招聘", "实习生")),
        ("校招", ("校园招聘", "校招")),
        ("社招", ("社会招聘", "社招")),
    )
    for value, tokens in mapping:
        for token in tokens:
            index = text.find(token)
            if index >= 0:
                return value, [
                    Evidence(
                        field="batch",
                        value=value,
                        source_excerpt=text[max(0, index - 20) : index + len(token) + 20].strip(),
                        method="rule",
                        confidence=0.96,
                    )
                ]
    return "未确认", []


def recruitment_targets(
    cohort_years: list[int], recruitment_type: RecruitmentType, text: str
) -> list[str]:
    if cohort_years:
        return [f"{year}届" for year in cohort_years]
    if recruitment_type == RecruitmentType.INTERNSHIP:
        return ["在校生/实习生"]
    if recruitment_type == RecruitmentType.SOCIAL:
        return ["社会人才"]
    if recruitment_type == RecruitmentType.MANAGEMENT_TRAINEE:
        return ["管培生"]
    if recruitment_type == RecruitmentType.CAMPUS or "应届" in text:
        return ["应届生（届别未明确）"]
    return ["未确认"]


def extract_deadline(text: str, reference: datetime) -> tuple[datetime | None, list[Evidence]]:
    for pattern in DEADLINE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        year = int(match.groupdict().get("year") or reference.year)
        try:
            value = datetime(year, int(match.group("month")), int(match.group("day")), 23, 59, 59)
        except ValueError:
            continue
        return value, [
            Evidence(
                field="deadline_at",
                value=value.date().isoformat(),
                source_excerpt=_excerpt(text, match),
                method="rule",
                confidence=0.96 if match.groupdict().get("year") else 0.82,
            )
        ]
    return None, []


def extract_delivery_method(facts: RawJobFacts) -> tuple[str, list[Evidence]]:
    text = facts.full_text
    emails = list(dict.fromkeys(EMAIL_PATTERN.findall(text)))
    if emails:
        value = "邮箱投递：" + "、".join(emails)
        return value, [
            Evidence(
                field="delivery_method",
                value=value,
                source_excerpt="、".join(emails),
                method="rule",
                confidence=0.99,
            )
        ]
    channel = "公众号投递" if facts.source_key.startswith("wechat-") else "官网投递"
    return f"{channel}：{facts.source_url}", [
        Evidence(
            field="delivery_method",
            value=channel,
            source_excerpt=facts.source_url,
            method="source",
            confidence=0.95,
        )
    ]


@dataclass
class LLMExtractor:
    settings: Settings

    def enrich(self, facts: RawJobFacts, parsed: ParsedJobFields) -> ParsedJobFields:
        if not self.settings.llm_enabled:
            return parsed
        client = OpenAI(
            api_key=self.settings.llm_api_key.get_secret_value() if self.settings.llm_api_key else "",
            base_url=self.settings.llm_base_url or None,
        )
        response = client.chat.completions.create(
            model=self.settings.llm_model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "你只能从原文提取专业和岗位类别，不得补造。"
                        "每个结果必须包含原文中逐字存在的 evidence。"
                        "返回 JSON: {category:{value,evidence}, majors:[{value,evidence}]}"
                    ),
                },
                {"role": "user", "content": facts.full_text[:12000]},
            ],
        )
        try:
            payload = json.loads(response.choices[0].message.content or "{}")
        except (json.JSONDecodeError, IndexError, AttributeError):
            return parsed
        return _merge_validated_llm_output(facts.full_text, parsed, payload)


def _merge_validated_llm_output(
    text: str, parsed: ParsedJobFields, payload: dict[str, Any]
) -> ParsedJobFields:
    data = parsed.model_dump()
    evidence = list(parsed.evidence)
    category = payload.get("category") or {}
    category_value = str(category.get("value") or "").strip()
    category_evidence = str(category.get("evidence") or "").strip()
    if not parsed.category and category_value and category_evidence and category_evidence in text:
        data["category"] = category_value
        evidence.append(
            Evidence(
                field="category",
                value=category_value,
                source_excerpt=category_evidence,
                method="llm",
                confidence=0.72,
            )
        )
    majors = list(parsed.majors)
    for item in payload.get("majors") or []:
        value = str(item.get("value") or "").strip()
        excerpt = str(item.get("evidence") or "").strip()
        if value and excerpt and excerpt in text and value not in majors:
            majors.append(value)
            evidence.append(
                Evidence(
                    field="majors",
                    value=value,
                    source_excerpt=excerpt,
                    method="llm",
                    confidence=0.7,
                )
            )
    data["majors"] = majors
    data["evidence"] = [item.model_dump() for item in evidence]
    if any(item.method == "llm" for item in evidence):
        data["confidence"] = max(float(data["confidence"]), 0.7)
    return ParsedJobFields(**data)


class JobParser:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.llm = LLMExtractor(self.settings)

    def parse(self, facts: RawJobFacts) -> ParsedJobFields:
        text = facts.full_text
        experience_min, experience_max, experience_evidence = extract_experience(text)
        cohort_years, cohort_raw, cohort_evidence = extract_cohorts(text)
        majors, major_evidence = extract_majors(text)
        education, education_evidence = extract_education(text)
        recruitment_type, recruitment_evidence = extract_recruitment_type(text)
        if (
            recruitment_type == RecruitmentType.UNKNOWN
            and facts.source_key in {"tencent", "meituan", "bytedance", "mihoyo"}
            and ("campus" in facts.source_url or "校园" in facts.recruitment_type_raw)
        ):
            recruitment_type = RecruitmentType.CAMPUS
        batch, batch_evidence = extract_batch(text)
        targets = recruitment_targets(cohort_years, recruitment_type, text)
        deadline_at, deadline_evidence = extract_deadline(text, facts.captured_at)
        delivery_method, delivery_evidence = extract_delivery_method(facts)
        evidence = (
            experience_evidence
            + cohort_evidence
            + major_evidence
            + education_evidence
            + recruitment_evidence
            + batch_evidence
            + deadline_evidence
            + delivery_evidence
        )
        review_reasons: list[str] = []
        if recruitment_type == RecruitmentType.CAMPUS and not cohort_years:
            review_reasons.append("校招/应届岗位未明确毕业届别")
        if not majors:
            review_reasons.append("原文未识别到明确专业名称")
        confidence = sum(item.confidence for item in evidence) / len(evidence) if evidence else 0.35
        parsed = ParsedJobFields(
            canonical_title=canonicalise_title(facts.title),
            category=facts.category_raw.strip(),
            majors=majors,
            experience_min=experience_min,
            experience_max=experience_max,
            recruitment_type=recruitment_type,
            cohort_years=cohort_years,
            cohort_raw=cohort_raw,
            education=education,
            batch=batch,
            recruitment_targets=targets,
            deadline_at=deadline_at,
            delivery_method=delivery_method,
            confidence=round(confidence, 3),
            review_reasons=review_reasons,
            evidence=evidence,
        )
        return self.llm.enrich(facts, parsed)
