from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from bson import ObjectId
from pymongo import MongoClient
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from .config import Settings, get_settings

logger = logging.getLogger(__name__)


def _first(document: dict[str, Any], *keys: str, default: Any = "") -> Any:
    for key in keys:
        if document.get(key) not in (None, ""):
            return document[key]
    return default


def mongo_article_to_payload(document: dict[str, Any]) -> dict[str, Any]:
    external_id = str(_first(document, "external_id", "article_id", "_id"))
    published = _first(document, "published_at", "publish_time", "publish_date", default=None)
    captured = _first(
        document,
        "captured_at",
        "created_at",
        default=datetime.now(UTC).replace(tzinfo=None),
    )
    return {
        "external_id": external_id,
        "account_name": str(_first(document, "account_name", "mp_name", "author", "official_account")),
        "title": str(_first(document, "title", "article_title")),
        "url": str(_first(document, "url", "article_url", "link")),
        "published_at": published.isoformat() if isinstance(published, datetime) else published,
        "captured_at": captured.isoformat() if isinstance(captured, datetime) else captured,
        "text": str(_first(document, "text", "content_text", "content")),
        "html": str(_first(document, "html", "content_html")),
        "raw_payload": {"mongo_id": str(document.get("_id", ""))},
    }


def load_cursor(path: Path) -> ObjectId | None:
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("last_mongo_id")
        return ObjectId(value) if value else None
    except (ValueError, json.JSONDecodeError):
        return None


def save_cursor(path: Path, cursor: ObjectId) -> None:
    path.write_text(json.dumps({"last_mongo_id": str(cursor)}, ensure_ascii=False), encoding="utf-8")


@retry(
    retry=retry_if_exception_type((httpx.HTTPError, OSError)),
    wait=wait_exponential(multiplier=1, min=2, max=30),
    stop=stop_after_attempt(5),
    reraise=True,
)
def upload_batch(settings: Settings, articles: list[dict[str, Any]]) -> dict[str, Any]:
    response = httpx.post(
        f"{settings.backend_url.rstrip('/')}/api/v1/ingest/wechat-articles:batch",
        headers={"Authorization": f"Bearer {settings.ingest_token.get_secret_value()}"},
        json={"articles": articles},
        timeout=60,
    )
    response.raise_for_status()
    return response.json()


def run_bridge(settings: Settings | None = None, *, batch_size: int = 100) -> dict[str, int]:
    active = settings or get_settings()
    client: MongoClient[Any] = MongoClient(active.wechat_mongo_uri.get_secret_value())
    collection = client[active.wechat_mongo_database][active.wechat_mongo_collection]
    cursor = load_cursor(active.bridge_state_path)
    query = {"_id": {"$gt": cursor}} if cursor else {}
    documents = list(collection.find(query).sort("_id", 1).limit(batch_size))
    if not documents:
        return {"uploaded": 0, "accepted": 0, "duplicates": 0}
    payloads = [mongo_article_to_payload(document) for document in documents]
    valid_payloads = [
        item
        for item in payloads
        if item["external_id"] and item["account_name"] and item["title"] and item["url"]
    ]
    if not valid_payloads:
        raise ValueError("新增 MongoDB 文章缺少公众号、标题或 URL，未推进游标")
    result = upload_batch(active, valid_payloads)
    save_cursor(active.bridge_state_path, documents[-1]["_id"])
    return {
        "uploaded": len(valid_payloads),
        "accepted": int(result.get("accepted", 0)),
        "duplicates": int(result.get("duplicates", 0)),
    }
