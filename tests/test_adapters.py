from __future__ import annotations

from job_scraping.adapters.bytedance import BytedanceAdapter
from job_scraping.adapters.meituan import MeituanAdapter
from job_scraping.adapters.mihoyo import MihoyoAdapter
from job_scraping.adapters.tencent import TencentAdapter


def test_tencent_contract_parser() -> None:
    result = TencentAdapter.parse_position(
        {"postId": 101, "positionTitle": "后台开发工程师"},
        {
            "workCityList": [{"name": "深圳"}],
            "positionFamilyName": "技术",
            "desc": "负责后台开发",
            "request": "计算机专业，2026届",
        },
    )
    assert result.source_job_id == "101"
    assert result.locations == ["深圳"]
    assert result.requirements.startswith("计算机")


def test_meituan_contract_parser() -> None:
    result = MeituanAdapter.parse_position(
        {"jobUnionId": "mt-1", "name": "产品经理"},
        {
            "cityList": [{"name": "北京"}, {"name": "上海"}],
            "jobDuty": "产品规划",
            "jobRequirement": "本科及以上",
            "firstPostTime": "2026-08-20 12:30:00",
        },
        "应届生",
    )
    assert result.source_job_id == "mt-1"
    assert result.locations == ["北京", "上海"]
    assert result.published_at is not None


def test_bytedance_contract_parser() -> None:
    parsed = BytedanceAdapter.parse_payload(
        {
            "data": {
                "job_post_list": [
                    {
                        "id": "bd-1",
                        "title": "算法工程师",
                        "job_category": {"name": "研发"},
                        "location_list": [{"name": "杭州"}],
                        "requirement": "人工智能专业",
                    }
                ]
            }
        }
    )
    assert len(parsed) == 1
    assert parsed[0].title == "算法工程师"
    assert parsed[0].locations == ["杭州"]


def test_mihoyo_contract_parser_nested_payload() -> None:
    parsed = MihoyoAdapter.parse_payload(
        {
            "data": {
                "data": {
                    "records": [
                        {
                            "jobId": "mh-1",
                            "jobName": "游戏客户端开发",
                            "addressDetailList": [{"addressDetail": "上海"}],
                            "jobRequire": "软件工程专业",
                        }
                    ]
                }
            }
        }
    )
    assert len(parsed) == 1
    assert parsed[0].source_job_id == "mh-1"
    assert parsed[0].company_name == "米哈游"
    assert parsed[0].locations == ["上海"]


def test_browser_payload_without_jobs_is_empty() -> None:
    assert BytedanceAdapter.parse_payload({"data": {}}) == []
    assert MihoyoAdapter.parse_payload({"data": {"message": "ok"}}) == []
