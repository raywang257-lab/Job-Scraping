from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class RecruitmentType(StrEnum):
    CAMPUS = "校招"
    SOCIAL = "社招"
    INTERNSHIP = "实习"
    MANAGEMENT_TRAINEE = "管培"
    OTHER = "其他"
    UNKNOWN = "未确认"


class JobStatus(StrEnum):
    ACTIVE = "招聘中"
    INACTIVE = "已下架"


class OwnershipGroup(StrEnum):
    PRIVATE = "民营"
    STATE_OWNED = "国有"
    FOREIGN = "外资"
    HK_MACAO_TAIWAN = "港澳台资"
    PUBLIC_INSTITUTION = "政府/事业单位"
    NONPROFIT = "社会组织/非营利"
    OTHER = "其他"
    UNKNOWN = "未确认"


class OwnershipReviewStatus(StrEnum):
    SUGGESTED = "待审核"
    VERIFIED = "已确认"
    REJECTED = "已驳回"


class SourceType(StrEnum):
    CAREER_SITE = "career_site"
    WECHAT = "wechat"


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


class RawJobFacts(BaseModel):
    """Facts copied from a source. Derived/model output must never mutate these values."""

    source_key: str
    source_job_id: str = ""
    source_url: str
    company_name: str
    employer_entity_name: str = ""
    title: str
    category_raw: str = ""
    locations: list[str] = Field(default_factory=list)
    education_raw: str = ""
    experience_raw: str = ""
    recruitment_type_raw: str = ""
    description: str = ""
    responsibilities: str = ""
    requirements: str = ""
    published_at: datetime | None = None
    captured_at: datetime = Field(default_factory=utcnow)
    raw_payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("locations", mode="before")
    @classmethod
    def normalise_locations(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [part.strip() for part in value.replace("，", ",").split(",") if part.strip()]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        return [str(value).strip()] if str(value).strip() else []

    @property
    def full_text(self) -> str:
        return "\n".join(
            value
            for value in (
                self.title,
                self.category_raw,
                self.education_raw,
                self.experience_raw,
                self.recruitment_type_raw,
                self.description,
                self.responsibilities,
                self.requirements,
            )
            if value
        )


class Evidence(BaseModel):
    field: str
    value: str
    source_excerpt: str
    method: str
    confidence: float = Field(ge=0, le=1)


class ParsedJobFields(BaseModel):
    canonical_title: str = ""
    category: str = ""
    majors: list[str] = Field(default_factory=list)
    experience_min: int | None = None
    experience_max: int | None = None
    recruitment_type: RecruitmentType = RecruitmentType.UNKNOWN
    cohort_years: list[int] = Field(default_factory=list)
    cohort_raw: str = ""
    education: str = ""
    batch: str = "未确认"
    recruitment_targets: list[str] = Field(default_factory=list)
    deadline_at: datetime | None = None
    delivery_method: str = ""
    confidence: float = Field(default=0, ge=0, le=1)
    review_reasons: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)


class FetchResult(BaseModel):
    items: list[RawJobFacts] = Field(default_factory=list)
    complete: bool = True
    warnings: list[str] = Field(default_factory=list)


class RunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    run_id: str
    source_key: str
    status: RunStatus
    created_count: int = 0
    updated_count: int = 0
    unchanged_count: int = 0
    deactivated_count: int = 0
    error_count: int = 0
    started_at: datetime
    finished_at: datetime | None = None
    error_summary: str = ""


class WechatArticleInput(BaseModel):
    external_id: str
    account_name: str
    title: str
    url: HttpUrl
    published_at: datetime | None = None
    captured_at: datetime = Field(default_factory=utcnow)
    text: str = ""
    html: str = ""
    recruitment_hint: bool | None = None
    raw_payload: dict[str, Any] = Field(default_factory=dict)


class WechatBatchInput(BaseModel):
    articles: list[WechatArticleInput] = Field(min_length=1, max_length=500)


class WechatBatchResult(BaseModel):
    accepted: int
    duplicates: int
    jobs_created: int
    rejected: list[dict[str, str]] = Field(default_factory=list)


class OwnershipSuggestion(BaseModel):
    company_name: str
    ownership_group: OwnershipGroup = OwnershipGroup.UNKNOWN
    ownership_subtype: str = ""
    evidence_url: str = ""
    evidence_summary: str = ""
    confidence: float = Field(default=0, ge=0, le=1)
    review_status: OwnershipReviewStatus = OwnershipReviewStatus.SUGGESTED
