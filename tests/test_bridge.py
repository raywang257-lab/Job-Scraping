from __future__ import annotations

from datetime import datetime

from bson import ObjectId

from job_scraping.bridge import load_cursor, mongo_article_to_payload, save_cursor


def test_mongo_mapping_and_cursor_roundtrip(tmp_path) -> None:  # type: ignore[no-untyped-def]
    mongo_id = ObjectId()
    payload = mongo_article_to_payload(
        {
            "_id": mongo_id,
            "mp_name": "测试招聘",
            "article_title": "2026届校招",
            "article_url": "https://mp.weixin.qq.com/s/test",
            "content_text": "岗位职责",
            "publish_time": datetime(2026, 8, 21, 8),
        }
    )
    assert payload["external_id"] == str(mongo_id)
    assert payload["published_at"] == "2026-08-21T08:00:00"
    state = tmp_path / "bridge-state.json"
    assert load_cursor(state) is None
    save_cursor(state, mongo_id)
    assert load_cursor(state) == mongo_id


def test_invalid_cursor_is_ignored(tmp_path) -> None:  # type: ignore[no-untyped-def]
    state = tmp_path / "bridge-state.json"
    state.write_text("not-json", encoding="utf-8")
    assert load_cursor(state) is None
