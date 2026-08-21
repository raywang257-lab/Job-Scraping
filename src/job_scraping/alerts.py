from __future__ import annotations

import logging

import httpx

from .config import Settings, get_settings

logger = logging.getLogger(__name__)


def send_failure_alert(title: str, lines: list[str], settings: Settings | None = None) -> bool:
    active = settings or get_settings()
    if not active.feishu_alert_webhook:
        logger.warning("alert_skipped title=%s reason=webhook_not_configured", title)
        return False
    content = f"{title}\n" + "\n".join(f"- {line}" for line in lines[:20])
    response = httpx.post(
        active.feishu_alert_webhook,
        json={"msg_type": "text", "content": {"text": content[:3500]}},
        timeout=15,
    )
    response.raise_for_status()
    payload = response.json()
    return payload.get("code", payload.get("StatusCode", 0)) == 0
