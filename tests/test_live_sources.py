from __future__ import annotations

import os

import pytest

from job_scraping.adapters.bytedance import BytedanceAdapter
from job_scraping.adapters.meituan import MeituanAdapter
from job_scraping.adapters.mihoyo import MihoyoAdapter
from job_scraping.adapters.tencent import TencentAdapter

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.getenv("RUN_LIVE_TESTS") != "1", reason="live network tests are opt-in"),
]


@pytest.mark.parametrize(
    "adapter",
    [
        TencentAdapter(page_size=1, max_pages=1, delay_seconds=0),
        MeituanAdapter(page_size=1, max_pages=1, delay_seconds=0),
        BytedanceAdapter(),
        MihoyoAdapter(page_size=1, max_pages=1, delay_seconds=0),
    ],
    ids=["tencent", "meituan", "bytedance", "mihoyo"],
)
def test_public_source_returns_job_details(adapter) -> None:  # type: ignore[no-untyped-def]
    result = adapter.fetch()
    assert result.items, result.warnings
    first = result.items[0]
    assert first.source_job_id
    assert first.title
    assert first.source_url.startswith("https://")
    assert first.requirements or first.responsibilities or first.description
