from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    database_url: str = "sqlite+pysqlite:///./data/job_scraping.db"
    public_base_url: str = "http://localhost:8000"
    admin_token: SecretStr = SecretStr("development-admin-token")
    ingest_token: SecretStr = SecretStr("development-ingest-token")
    timezone: str = "Asia/Shanghai"
    source_interval_hours: int = Field(default=6, ge=1, le=24)
    raw_snapshot_retention_days: int = Field(default=180, ge=1)
    company_overrides_path: Path = Path("config/company_overrides.yaml")

    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_model: str = "gpt-5-mini"

    feishu_app_id: str | None = None
    feishu_app_secret: SecretStr | None = None
    feishu_folder_token: str | None = None
    feishu_base_app_token: str | None = None
    feishu_jobs_table_id: str | None = None
    # Deprecated v1 multi-table values remain accepted so old deployments can upgrade in place.
    feishu_companies_table_id: str | None = None
    feishu_sources_table_id: str | None = None
    feishu_runs_table_id: str | None = None
    feishu_alert_webhook: str | None = None

    backend_url: str = "http://localhost:8000"
    wechat_mongo_uri: SecretStr = SecretStr("mongodb://127.0.0.1:27019/")
    wechat_mongo_database: str = "weixin"
    wechat_mongo_collection: str = "article"
    bridge_state_path: Path = Path("bridge-state.json")

    @field_validator("llm_api_key", mode="before")
    @classmethod
    def empty_secret_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key and self.llm_api_key.get_secret_value())

    @property
    def feishu_enabled(self) -> bool:
        return bool(self.feishu_app_id and self.feishu_app_secret and self.feishu_base_app_token)


@lru_cache
def get_settings() -> Settings:
    return Settings()
