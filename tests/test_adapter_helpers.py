from __future__ import annotations

from datetime import datetime

from job_scraping.adapters.base import name_list, parse_datetime, text_value


def test_datetime_formats_and_invalid_values() -> None:
    assert parse_datetime(None) is None
    assert parse_datetime(datetime(2026, 8, 21)) == datetime(2026, 8, 21)
    assert parse_datetime("2026/08/21") == datetime(2026, 8, 21)
    assert parse_datetime(1_787_272_000) is not None
    assert parse_datetime("invalid") is None


def test_text_and_name_normalisation() -> None:
    assert text_value({"zh_cn": "开发"}) == "开发"
    assert text_value([{"name": "A"}, {"name": "B"}]) == "A\nB"
    assert name_list([{"name": "上海"}, {"name": "上海"}, "北京"]) == ["上海", "北京"]
