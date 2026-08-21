from __future__ import annotations

from typing import Any

from ..schemas import FetchResult, RawJobFacts
from .base import BaseAdapter, capture_json_responses, name_list, parse_datetime, text_value


class BytedanceAdapter(BaseAdapter):
    key = "bytedance"
    name = "字节跳动校园招聘"
    base_url = "https://jobs.bytedance.com"
    page_url = f"{base_url}/campus/position"

    def fetch(self) -> FetchResult:
        payloads, warnings = capture_json_responses(
            self.page_url,
            lambda response: "/search/job/posts" in response.url or "/job/posts/" in response.url,
        )
        positions: dict[str, RawJobFacts] = {}
        for payload in payloads:
            for facts in self.parse_payload(payload):
                positions[facts.source_job_id or facts.source_url] = facts
        complete = bool(positions)
        if not complete:
            warnings.append("未拦截到字节跳动岗位接口，不执行岗位下架")
        return FetchResult(items=list(positions.values()), complete=complete, warnings=warnings)

    @classmethod
    def parse_payload(cls, payload: dict[str, Any]) -> list[RawJobFacts]:
        data = payload.get("data") or {}
        candidates: list[dict[str, Any]] = []
        if isinstance(data.get("job_post_list"), list):
            candidates.extend(data["job_post_list"])
        detail = data.get("job_post_detail")
        if isinstance(detail, dict):
            candidates.append(detail)
        results: list[RawJobFacts] = []
        for job in candidates:
            job_id = str(job.get("id") or job.get("job_post_id") or "")
            title = text_value(job.get("title") or job.get("job_title"))
            if not title:
                continue
            results.append(
                RawJobFacts(
                    source_key=cls.key,
                    source_job_id=job_id,
                    source_url=f"{cls.base_url}/campus/position/{job_id}",
                    company_name="字节跳动",
                    title=title,
                    category_raw=text_value(job.get("job_category") or job.get("job_category_name")),
                    locations=name_list(job.get("location_list") or job.get("city_list")),
                    recruitment_type_raw=(
                        text_value(job.get("recruit_type") or job.get("job_subject")) or "校园招聘"
                    ),
                    description=text_value(job.get("description")),
                    responsibilities=text_value(job.get("description")),
                    requirements=text_value(job.get("requirement")),
                    published_at=parse_datetime(job.get("publish_time") or job.get("create_time")),
                    raw_payload=job,
                )
            )
        return results
