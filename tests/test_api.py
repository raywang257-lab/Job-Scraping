from __future__ import annotations

from collections.abc import Generator

from fastapi.testclient import TestClient

from job_scraping.api import app
from job_scraping.config import get_settings
from job_scraping.db import get_db


def test_health_auth_runs_and_wechat_ingest(session, settings) -> None:  # type: ignore[no-untyped-def]
    def override_db() -> Generator:
        yield session

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_settings] = lambda: settings
    client = TestClient(app)
    try:
        assert client.get("/health").json() == {"status": "ok"}
        assert client.get("/api/v1/runs").status_code == 401
        admin_headers = {"Authorization": "Bearer development-admin-token"}
        assert client.get("/api/v1/runs", headers=admin_headers).json() == []

        payload = {
            "articles": [
                {
                    "external_id": "api-wx-1",
                    "account_name": "某科技招聘",
                    "title": "2026届招聘",
                    "url": "https://mp.weixin.qq.com/s/api-test",
                    "text": "开发工程师\n计算机专业，2026届",
                }
            ]
        }
        assert client.post("/api/v1/ingest/wechat-articles:batch", json=payload).status_code == 401
        response = client.post(
            "/api/v1/ingest/wechat-articles:batch",
            json=payload,
            headers={"Authorization": "Bearer development-ingest-token"},
        )
        assert response.status_code == 200
        assert response.json()["accepted"] == 1
        runs = client.get("/api/v1/runs", headers=admin_headers).json()
        assert len(runs) == 1
        assert runs[0]["source_key"].startswith("wechat-")
    finally:
        app.dependency_overrides.clear()


def test_unknown_source_is_rejected(settings) -> None:  # type: ignore[no-untyped-def]
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        response = TestClient(app).post(
            "/api/v1/sources/unknown/run",
            headers={"Authorization": "Bearer development-admin-token"},
        )
        assert response.status_code == 404
    finally:
        app.dependency_overrides.clear()
