from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
from playwright.sync_api import Page, Response, sync_playwright

from ..schemas import FetchResult

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Job-Scraping/0.1"
    ),
}


def parse_datetime(value: Any) -> datetime | None:
    if value in (None, "", 0):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        timestamp = value / 1000 if value > 10_000_000_000 else value
        try:
            return datetime.fromtimestamp(timestamp, UTC).replace(tzinfo=None)
        except (ValueError, OSError):
            return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).replace(tzinfo=None)
    except ValueError:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
    return None


def text_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        for key in ("zh_cn", "zh-CN", "name", "label", "value", "addressDetail"):
            if value.get(key):
                return text_value(value[key])
        return ""
    if isinstance(value, list):
        return "\n".join(filter(None, (text_value(item) for item in value)))
    return str(value).strip()


def name_list(value: Any) -> list[str]:
    if not value:
        return []
    values = value if isinstance(value, list) else [value]
    output: list[str] = []
    for item in values:
        name = text_value(item)
        if name and name not in output:
            output.append(name)
    return output


class BaseAdapter(ABC):
    key: str
    name: str
    base_url: str

    def __init__(self, *, timeout: float = 30, delay_seconds: float = 0.35) -> None:
        self.timeout = timeout
        self.delay_seconds = delay_seconds

    @abstractmethod
    def fetch(self) -> FetchResult:
        raise NotImplementedError

    def client(self) -> httpx.Client:
        return httpx.Client(headers=DEFAULT_HEADERS, timeout=self.timeout, follow_redirects=True)

    def polite_pause(self) -> None:
        time.sleep(self.delay_seconds)


def capture_json_responses(
    page_url: str,
    response_matcher: Callable[[Response], bool],
    *,
    max_actions: int = 40,
    timeout_ms: int = 45_000,
) -> tuple[list[dict[str, Any]], list[str]]:
    payloads: list[dict[str, Any]] = []
    warnings: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(user_agent=DEFAULT_HEADERS["User-Agent"])
        page = context.new_page()

        def on_response(response: Response) -> None:
            if not response_matcher(response):
                return
            try:
                payload = response.json()
                if isinstance(payload, dict):
                    payloads.append(payload)
            except Exception as exc:  # network response may be aborted while navigating
                warnings.append(f"response_parse:{type(exc).__name__}")

        page.on("response", on_response)
        page.goto(page_url, wait_until="domcontentloaded", timeout=timeout_ms)
        page.wait_for_timeout(2500)
        _paginate_browser(page, max_actions=max_actions)
        browser.close()
    return payloads, list(dict.fromkeys(warnings))


def _paginate_browser(page: Page, *, max_actions: int) -> None:
    unchanged = 0
    previous_height = 0
    for _ in range(max_actions):
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(900)
        next_button = page.locator(
            "button[aria-label*='下一'], li[title='下一页'], .atsx-pagination-next, button.btn-next"
        ).first
        if next_button.count() and next_button.is_visible():
            disabled = next_button.get_attribute("aria-disabled") == "true" or next_button.is_disabled()
            classes = next_button.get_attribute("class") or ""
            if not disabled and "disabled" not in classes:
                next_button.click()
                page.wait_for_timeout(1200)
                unchanged = 0
                continue
        height = page.evaluate("document.body.scrollHeight")
        unchanged = unchanged + 1 if height == previous_height else 0
        previous_height = height
        if unchanged >= 3:
            break
