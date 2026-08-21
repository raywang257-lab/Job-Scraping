from __future__ import annotations

from typing import Any

from ..schemas import FetchResult, RawJobFacts
from .base import BaseAdapter, name_list, parse_datetime, text_value


class MihoyoAdapter(BaseAdapter):
    key = "mihoyo"
    name = "米哈游校园招聘"
    base_url = "https://jobs.mihoyo.com"
    page_url = f"{base_url}/#/campus/position"
    api_base_url = "https://ats.openout.mihoyo.com/ats-portal"
    list_url = f"{api_base_url}/v1/job/list"
    detail_url = f"{api_base_url}/v1/job/info"

    def __init__(self, *, page_size: int = 50, max_pages: int = 20, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.page_size = page_size
        self.max_pages = max_pages

    def fetch(self) -> FetchResult:
        jobs: list[RawJobFacts] = []
        warnings: list[str] = []
        complete = True
        with self.client() as client:
            for page_no in range(1, self.max_pages + 1):
                response = client.post(
                    self.list_url,
                    json={
                        "pageNo": page_no,
                        "pageSize": self.page_size,
                        "channelDetailIds": [1],
                        "hireType": 1,
                    },
                )
                response.raise_for_status()
                data = response.json().get("data") or {}
                positions = data.get("list") or []
                if not positions:
                    break
                for position in positions:
                    job_id = str(position.get("id") or "")
                    detail_response = client.post(
                        self.detail_url,
                        json={"id": job_id, "channelDetailIds": [1], "hireType": 1},
                    )
                    detail_response.raise_for_status()
                    detail = detail_response.json().get("data") or {}
                    jobs.extend(self.parse_payload({"data": {**position, **detail}}))
                    self.polite_pause()
                total = int(data.get("total") or len(jobs))
                if len(jobs) >= total or len(positions) < self.page_size:
                    break
            else:
                complete = False
                warnings.append("达到米哈游适配器最大翻页数")
        return FetchResult(items=jobs, complete=complete, warnings=warnings)

    @classmethod
    def parse_payload(cls, payload: dict[str, Any]) -> list[RawJobFacts]:
        data = payload.get("data")
        if isinstance(data, dict) and "data" in data and isinstance(data["data"], (dict, list)):
            data = data["data"]
        candidates: list[dict[str, Any]] = []
        if isinstance(data, list):
            candidates.extend(item for item in data if isinstance(item, dict))
        elif isinstance(data, dict):
            for key in ("list", "records", "jobList", "jobs", "rows"):
                values = data.get(key)
                if isinstance(values, list):
                    candidates.extend(item for item in values if isinstance(item, dict))
            if any(key in data for key in ("title", "jobName", "job_name")):
                candidates.append(data)
        results: list[RawJobFacts] = []
        for job in candidates:
            job_id = str(job.get("id") or job.get("jobId") or job.get("job_id") or "")
            title = text_value(job.get("title") or job.get("jobName") or job.get("job_name"))
            if not title:
                continue
            requirements = text_value(
                job.get("jobRequire") or job.get("requirements") or job.get("requirement")
            )
            results.append(
                RawJobFacts(
                    source_key=cls.key,
                    source_job_id=job_id,
                    source_url=f"{cls.base_url}/#/campus/position/{job_id}",
                    company_name="米哈游",
                    title=title,
                    category_raw=text_value(job.get("competencyType") or job.get("categoryName")),
                    locations=name_list(
                        job.get("addressDetailList")
                        or job.get("locations")
                        or job.get("cityList")
                        or job.get("workplace")
                    ),
                    education_raw=text_value(job.get("education")),
                    recruitment_type_raw=(
                        text_value(job.get("projectName") or job.get("jobNature")) or "校园招聘"
                    ),
                    description=text_value(job.get("description")),
                    responsibilities=text_value(job.get("jobDuty") or job.get("description")),
                    requirements=requirements,
                    published_at=parse_datetime(job.get("publishTime") or job.get("createTime")),
                    raw_payload=job,
                )
            )
        return results
