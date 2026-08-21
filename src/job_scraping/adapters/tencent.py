from __future__ import annotations

from typing import Any

from ..schemas import FetchResult, RawJobFacts
from .base import BaseAdapter, name_list, text_value


class TencentAdapter(BaseAdapter):
    key = "tencent"
    name = "腾讯校园招聘"
    base_url = "https://join.qq.com"
    list_url = f"{base_url}/api/v1/position/searchPosition"
    detail_url = f"{base_url}/api/v1/jobDetails/getJobDetailsByPostId"

    def __init__(self, *, page_size: int = 50, max_pages: int = 100, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.page_size = page_size
        self.max_pages = max_pages

    def fetch(self) -> FetchResult:
        jobs: list[RawJobFacts] = []
        warnings: list[str] = []
        complete = True
        with self.client() as client:
            for page_index in range(1, self.max_pages + 1):
                response = client.post(
                    self.list_url,
                    json={"pageIndex": page_index, "pageSize": self.page_size, "projectId": 1},
                    headers={"Referer": f"{self.base_url}/post.html?query=p_1"},
                )
                response.raise_for_status()
                payload = response.json()
                data = payload.get("data") or {}
                positions = data.get("positionList") or []
                if not positions:
                    break
                for position in positions:
                    post_id = str(position.get("postId") or position.get("id") or "")
                    detail = self._fetch_detail(client, post_id)
                    jobs.append(self.parse_position(position, detail))
                    self.polite_pause()
                total = int(data.get("count") or len(jobs))
                if len(jobs) >= total or len(positions) < self.page_size:
                    break
            else:
                complete = False
                warnings.append("达到腾讯适配器最大翻页数")
        return FetchResult(items=jobs, complete=complete, warnings=warnings)

    def _fetch_detail(self, client: Any, post_id: str) -> dict[str, Any]:
        if not post_id:
            return {}
        response = client.get(self.detail_url, params={"postId": post_id})
        response.raise_for_status()
        return response.json().get("data") or {}

    @classmethod
    def parse_position(cls, position: dict[str, Any], detail: dict[str, Any]) -> RawJobFacts:
        merged = {**position, **detail}
        post_id = str(merged.get("postId") or merged.get("id") or "")
        locations = name_list(merged.get("workCityList") or merged.get("recruitCityList"))
        if not locations:
            locations = name_list(merged.get("workCity") or merged.get("recruitCity"))
        title = text_value(merged.get("positionTitle") or merged.get("title"))
        return RawJobFacts(
            source_key=cls.key,
            source_job_id=post_id,
            source_url=f"{cls.base_url}/post.html?query=p_1#/{post_id}",
            company_name="腾讯",
            title=title,
            category_raw=text_value(merged.get("positionFamilyName") or merged.get("techTagName")),
            locations=locations,
            recruitment_type_raw=(
                text_value(merged.get("projectName") or merged.get("recruitLabelName")) or "校园招聘"
            ),
            description=text_value(merged.get("introduction")),
            responsibilities=text_value(merged.get("desc")),
            requirements=text_value(merged.get("request")),
            raw_payload=merged,
        )
