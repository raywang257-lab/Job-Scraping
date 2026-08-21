from __future__ import annotations

import pytest

from job_scraping.ownership import load_company_overrides, resolve_ownership, validate_subtype
from job_scraping.schemas import OwnershipGroup, OwnershipReviewStatus, OwnershipSuggestion


def suggestion(name: str, group: OwnershipGroup, *, verified: bool = False) -> OwnershipSuggestion:
    return OwnershipSuggestion(
        company_name=name,
        ownership_group=group,
        ownership_subtype="地方国企" if group == OwnershipGroup.STATE_OWNED else "民营非上市",
        evidence_url="https://example.com/evidence",
        confidence=1 if verified else 0.8,
        review_status=(OwnershipReviewStatus.VERIFIED if verified else OwnershipReviewStatus.SUGGESTED),
    )


def test_priority_verified_over_override(settings) -> None:  # type: ignore[no-untyped-def]
    overrides = load_company_overrides(settings.company_overrides_path)
    verified = suggestion("腾讯", OwnershipGroup.STATE_OWNED, verified=True)
    assert resolve_ownership("腾讯", verified=verified, overrides=overrides) is verified


def test_override_and_unknown_fallback(settings) -> None:  # type: ignore[no-untyped-def]
    overrides = load_company_overrides(settings.company_overrides_path)
    assert resolve_ownership("米哈游", overrides=overrides).ownership_group == OwnershipGroup.PRIVATE
    assert resolve_ownership("未知公司").ownership_group == OwnershipGroup.UNKNOWN


def test_evidence_requires_url_and_confidence() -> None:
    weak = suggestion("某公司", OwnershipGroup.PRIVATE)
    weak.confidence = 0.5
    assert resolve_ownership("某公司", evidence_suggestion=weak).ownership_group == OwnershipGroup.UNKNOWN


def test_subtype_must_belong_to_primary_group() -> None:
    with pytest.raises(ValueError, match="不属于"):
        validate_subtype(OwnershipGroup.PRIVATE, "央企")
