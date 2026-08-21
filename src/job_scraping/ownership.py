from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

from .schemas import OwnershipGroup, OwnershipReviewStatus, OwnershipSuggestion

INDUSTRY_MAJOR_OVERRIDES = {
    "腾讯": "互联网与信息技术",
    "美团": "互联网与生活服务",
    "字节跳动": "互联网与信息技术",
    "米哈游": "游戏与数字文娱",
}


def resolve_industry_major(company_name: str) -> str:
    """Return only curated industry classifications; never infer from a company name."""

    return INDUSTRY_MAJOR_OVERRIDES.get(company_name.strip(), "未确认")

OWNERSHIP_SUBTYPES: dict[OwnershipGroup, set[str]] = {
    OwnershipGroup.PRIVATE: {"民营控股", "民营非上市", "民营上市"},
    OwnershipGroup.STATE_OWNED: {"央企", "地方国企", "国有控股"},
    OwnershipGroup.FOREIGN: {"外商独资", "中外合资", "外国企业分支"},
    OwnershipGroup.HK_MACAO_TAIWAN: {"港澳台独资", "港澳台合资"},
    OwnershipGroup.PUBLIC_INSTITUTION: {"政府机关", "事业单位"},
    OwnershipGroup.NONPROFIT: {"社会团体", "基金会", "其他非营利"},
    OwnershipGroup.OTHER: {"集体所有", "股份合作", "其他"},
    OwnershipGroup.UNKNOWN: set(),
}


def company_external_key(name: str, legal_entity_name: str = "") -> str:
    base = legal_entity_name.strip() or name.strip()
    return re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "-", base).strip("-").lower()


def load_company_overrides(path: Path) -> dict[str, OwnershipSuggestion]:
    if not path.exists():
        return {}
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    result: dict[str, OwnershipSuggestion] = {}
    for company in payload.get("companies", []):
        suggestion = OwnershipSuggestion(**company)
        validate_subtype(suggestion.ownership_group, suggestion.ownership_subtype)
        result[company_external_key(suggestion.company_name)] = suggestion
    return result


def validate_subtype(group: OwnershipGroup, subtype: str) -> None:
    if subtype and subtype not in OWNERSHIP_SUBTYPES[group]:
        raise ValueError(f"企业性质子类‘{subtype}’不属于‘{group.value}’")


def resolve_ownership(
    company_name: str,
    *,
    verified: OwnershipSuggestion | None = None,
    overrides: dict[str, OwnershipSuggestion] | None = None,
    evidence_suggestion: OwnershipSuggestion | None = None,
) -> OwnershipSuggestion:
    """Apply deterministic priority: verified > override > evidenced suggestion > unknown."""

    if verified and verified.review_status == OwnershipReviewStatus.VERIFIED:
        validate_subtype(verified.ownership_group, verified.ownership_subtype)
        return verified
    key = company_external_key(company_name)
    if overrides and key in overrides:
        override = overrides[key]
        validate_subtype(override.ownership_group, override.ownership_subtype)
        return override
    if evidence_suggestion and evidence_suggestion.evidence_url and evidence_suggestion.confidence >= 0.6:
        validate_subtype(evidence_suggestion.ownership_group, evidence_suggestion.ownership_subtype)
        return evidence_suggestion
    return OwnershipSuggestion(company_name=company_name)


def suggestion_from_mapping(company_name: str, payload: dict[str, Any]) -> OwnershipSuggestion:
    return OwnershipSuggestion(company_name=company_name, **payload)
