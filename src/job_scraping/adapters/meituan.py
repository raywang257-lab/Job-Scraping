from __future__ import annotations

from typing import Any

from ..schemas import FetchResult, RawJobFacts
from .base import BaseAdapter, name_list, parse_datetime, text_value


class MeituanAdapter(BaseAdapter):
    key = "meituan"
    name = "美团校园招聘"
    base_url = "https://zhaopin.meituan.com"
    list_url = f"{base_url}/api/official/job/getJobList"
    detail_url = f"{base_url}/api/official/job/getJobDetail"
    job_types = (
        ("应届生", {"code": "1", "subCode": ["1", "3", "7"]}),
        ("实习生", {"code": "2", "subCode": ["1", "3", "6"]}),
    )

    def __init__(self, *, page_size: int = 50, max_pages: int = 100, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.page_size = page_size
        self.max_pages = max_pages

    def fetch(self) -> FetchResult:
        jobs: list[RawJobFacts] = []
        warnings: list[str] = []
        complete = True
        with self.client() as client:
            for type_name, type_payload in self.job_types:
                fetched_for_type = 0
                for page_index in range(1, self.max_pages + 1):
                    payload = {
                        "page": {"pageNo": page_index, "pageSize": self.page_size},
                        "jobShareType": "1",
                        "keywords": "",
                        "cityList": [],
                        "department": [],
                        "jfJgList": [],
                        "specialCode": [],
                        "jobType": [type_payload],
                    }
                    response = client.post(
                        self.list_url,
                        json=payload,
                        headers={"Referer": f"{self.base_url}/web/campus"},
                    )
                    response.raise_for_status()
                    data = response.json().get("data") or {}
                    positions = data.get("list") or []
                    if not positions:
                        break
                    for position in positions:
                        job_id = str(position.get("jobUnionId") or "")
                        detail_response = client.post(self.detail_url, json={"jobUnionId": job_id})
                        detail_response.raise_for_status()
                        detail = detail_response.json().get("data") or {}
                        jobs.append(self.parse_position(position, detail, type_name))
                        fetched_for_type += 1
                        self.polite_pause()
                    total = int((data.get("page") or {}).get("totalCount") or fetched_for_type)
                    if fetched_for_type >= total or len(positions) < self.page_size:
                        break
                else:
                    complete = False
                    warnings.append(f"美团{type_name}达到最大翻页数")
        return FetchResult(items=jobs, complete=complete, warnings=warnings)

    @classmethod
    def parse_position(cls, position: dict[str, Any], detail: dict[str, Any], type_name: str) -> RawJobFacts:
        merged = {**position, **detail}
        job_id = str(merged.get("jobUnionId") or "")
        return RawJobFacts(
            source_key=cls.key,
            source_job_id=job_id,
            source_url=f"{cls.base_url}/web/position/detail?jobUnionId={job_id}",
            company_name="美团",
            title=text_value(merged.get("name")),
            category_raw=text_value(merged.get("jobFamily") or merged.get("jobFamilyGroup")),
            locations=name_list(merged.get("cityList")),
            experience_raw=text_value(merged.get("workYear")),
            recruitment_type_raw=text_value(merged.get("projectName")) or type_name,
            description=text_value(merged.get("desc") or merged.get("highLight")),
            responsibilities=text_value(merged.get("jobDuty")),
            requirements=text_value(merged.get("jobRequirement")),
            published_at=parse_datetime(merged.get("firstPostTime") or merged.get("refreshTime")),
            raw_payload=merged,
        )
