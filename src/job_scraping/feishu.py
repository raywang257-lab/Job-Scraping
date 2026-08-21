from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any, Protocol

import lark_oapi as lark
from lark_oapi.api.bitable.v1 import (
    AppTableCreateHeader,
    AppTableFieldProperty,
    AppTableRecord,
    BatchCreateAppTableRecordRequest,
    BatchCreateAppTableRecordRequestBody,
    BatchUpdateAppTableRecordRequest,
    BatchUpdateAppTableRecordRequestBody,
    CreateAppRequest,
    CreateAppTableRequest,
    CreateAppTableRequestBody,
    ReqApp,
    ReqTable,
    SearchAppTableRecordRequest,
    SearchAppTableRecordRequestBody,
)
from sqlalchemy import select
from sqlalchemy.orm import Session
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from .config import Settings, get_settings
from .lifecycle import apply_verified_ownership
from .models import Company, Job, Run, Source
from .schemas import OwnershipGroup, OwnershipReviewStatus, OwnershipSuggestion

logger = logging.getLogger(__name__)
MAX_BATCH_SIZE = 500


class FeishuError(RuntimeError):
    pass


@dataclass
class RemoteRecord:
    record_id: str
    fields: dict[str, Any]


class BitableGateway(Protocol):
    def list_records(self, table_id: str) -> list[RemoteRecord]: ...

    def batch_create(self, table_id: str, records: list[dict[str, Any]]) -> list[RemoteRecord]: ...

    def batch_update(self, table_id: str, records: list[RemoteRecord]) -> list[RemoteRecord]: ...


class LarkBitableGateway:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.feishu_app_id or not self.settings.feishu_app_secret:
            raise ValueError("FEISHU_APP_ID/FEISHU_APP_SECRET 未配置")
        if not self.settings.feishu_base_app_token:
            raise ValueError("FEISHU_BASE_APP_TOKEN 未配置")
        self.app_token = self.settings.feishu_base_app_token
        self.client = (
            lark.Client.builder()
            .app_id(self.settings.feishu_app_id)
            .app_secret(self.settings.feishu_app_secret.get_secret_value())
            .log_level(lark.LogLevel.WARNING)
            .build()
        )

    @retry(
        retry=retry_if_exception_type(FeishuError),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    def list_records(self, table_id: str) -> list[RemoteRecord]:
        output: list[RemoteRecord] = []
        page_token = ""
        while True:
            builder = (
                SearchAppTableRecordRequest.builder()
                .app_token(self.app_token)
                .table_id(table_id)
                .page_size(500)
                .request_body(SearchAppTableRecordRequestBody.builder().automatic_fields(False).build())
            )
            if page_token:
                builder = builder.page_token(page_token)
            response = self.client.bitable.v1.app_table_record.search(builder.build())
            self._ensure_success(response, "list_records")
            body = response.data
            for item in body.items or []:
                output.append(RemoteRecord(record_id=item.record_id or "", fields=item.fields or {}))
            if not body.has_more:
                break
            page_token = body.page_token or ""
            if not page_token:
                break
        return output

    @retry(
        retry=retry_if_exception_type(FeishuError),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    def batch_create(self, table_id: str, records: list[dict[str, Any]]) -> list[RemoteRecord]:
        output: list[RemoteRecord] = []
        for chunk in chunks(records, MAX_BATCH_SIZE):
            body = (
                BatchCreateAppTableRecordRequestBody.builder()
                .records([AppTableRecord.builder().fields(serialize_fields(item)).build() for item in chunk])
                .build()
            )
            request = (
                BatchCreateAppTableRecordRequest.builder()
                .app_token(self.app_token)
                .table_id(table_id)
                .request_body(body)
                .build()
            )
            response = self.client.bitable.v1.app_table_record.batch_create(request)
            self._ensure_success(response, "batch_create")
            for item in response.data.records or []:
                output.append(RemoteRecord(item.record_id or "", item.fields or {}))
        return output

    @retry(
        retry=retry_if_exception_type(FeishuError),
        wait=wait_exponential(multiplier=1, min=1, max=20),
        stop=stop_after_attempt(5),
        reraise=True,
    )
    def batch_update(self, table_id: str, records: list[RemoteRecord]) -> list[RemoteRecord]:
        output: list[RemoteRecord] = []
        for chunk in chunks(records, MAX_BATCH_SIZE):
            body = (
                BatchUpdateAppTableRecordRequestBody.builder()
                .records(
                    [
                        AppTableRecord.builder()
                        .record_id(item.record_id)
                        .fields(serialize_fields(item.fields))
                        .build()
                        for item in chunk
                    ]
                )
                .build()
            )
            request = (
                BatchUpdateAppTableRecordRequest.builder()
                .app_token(self.app_token)
                .table_id(table_id)
                .request_body(body)
                .build()
            )
            response = self.client.bitable.v1.app_table_record.batch_update(request)
            self._ensure_success(response, "batch_update")
            for item in response.data.records or []:
                output.append(RemoteRecord(item.record_id or "", item.fields or {}))
        return output

    @staticmethod
    def _ensure_success(response: Any, operation: str) -> None:
        if not response.success():
            raise FeishuError(
                f"{operation} failed code={response.code} msg={response.msg} log_id={response.get_log_id()}"
            )


TEXT = 1
NUMBER = 2
SINGLE_SELECT = 3
MULTI_SELECT = 4
DATE = 5
URL = 15
RELATION = 18


def _field(
    name: str,
    field_type: int,
    *,
    options: list[str] | None = None,
    table_id: str = "",
) -> AppTableCreateHeader:
    builder = AppTableCreateHeader.builder().field_name(name).type(field_type)
    if options:
        from lark_oapi.api.bitable.v1 import AppTableFieldPropertyOption

        property_value = (
            AppTableFieldProperty.builder()
            .options([AppTableFieldPropertyOption.builder().name(option).build() for option in options])
            .build()
        )
        builder = builder.property(property_value)
    elif table_id:
        builder = builder.property(AppTableFieldProperty.builder().table_id(table_id).multiple(False).build())
    return builder.build()


def setup_feishu_base(settings: Settings | None = None) -> dict[str, str]:
    active = settings or get_settings()
    if not active.feishu_app_id or not active.feishu_app_secret or not active.feishu_folder_token:
        raise ValueError("setup-feishu 需要 FEISHU_APP_ID、FEISHU_APP_SECRET 和 FEISHU_FOLDER_TOKEN")
    client = (
        lark.Client.builder()
        .app_id(active.feishu_app_id)
        .app_secret(active.feishu_app_secret.get_secret_value())
        .log_level(lark.LogLevel.WARNING)
        .build()
    )
    create_request = (
        CreateAppRequest.builder()
        .request_body(
            ReqApp.builder()
            .name("Job-Scraping 招聘数据")
            .folder_token(active.feishu_folder_token)
            .time_zone(active.timezone)
            .build()
        )
        .build()
    )
    create_response = client.bitable.v1.app.create(create_request)
    if not create_response.success():
        raise FeishuError(f"create base failed code={create_response.code} msg={create_response.msg}")
    app_token = create_response.data.app.app_token
    companies_id = _create_table(client, app_token, "企业", company_table_fields())
    sources_id = _create_table(client, app_token, "来源", source_table_fields())
    jobs_id = _create_table(client, app_token, "岗位", job_table_fields(companies_id, sources_id))
    runs_id = _create_table(client, app_token, "运行记录", run_table_fields(sources_id))
    return {
        "FEISHU_BASE_APP_TOKEN": app_token,
        "FEISHU_JOBS_TABLE_ID": jobs_id,
        "FEISHU_COMPANIES_TABLE_ID": companies_id,
        "FEISHU_SOURCES_TABLE_ID": sources_id,
        "FEISHU_RUNS_TABLE_ID": runs_id,
    }


def _create_table(client: Any, app_token: str, name: str, fields: list[AppTableCreateHeader]) -> str:
    table = ReqTable.builder().name(name).default_view_name("全部记录").fields(fields).build()
    request = (
        CreateAppTableRequest.builder()
        .app_token(app_token)
        .request_body(CreateAppTableRequestBody.builder().table(table).build())
        .build()
    )
    response = client.bitable.v1.app_table.create(request)
    if not response.success():
        raise FeishuError(f"create table {name} failed code={response.code} msg={response.msg}")
    return response.data.table_id


def company_table_fields() -> list[AppTableCreateHeader]:
    return [
        _field("企业名称", TEXT),
        _field("企业外部键", TEXT),
        _field("法律主体", TEXT),
        _field("父集团外部键", TEXT),
        _field("企业性质", SINGLE_SELECT, options=[item.value for item in OwnershipGroup]),
        _field("性质子类", TEXT),
        _field("置信度", NUMBER),
        _field("证据链接", URL),
        _field("证据说明", TEXT),
        _field("审核状态", SINGLE_SELECT, options=[item.value for item in OwnershipReviewStatus]),
        _field("确认时间", DATE),
        _field("人工备注", TEXT),
    ]


def source_table_fields() -> list[AppTableCreateHeader]:
    return [
        _field("来源名称", TEXT),
        _field("来源键", TEXT),
        _field("来源类型", SINGLE_SELECT, options=["career_site", "wechat"]),
        _field("入口链接", URL),
        _field("调度", TEXT),
        _field("是否启用", SINGLE_SELECT, options=["是", "否"]),
        _field("连续失败数", NUMBER),
        _field("最后成功时间", DATE),
        _field("最后错误", TEXT),
    ]


def job_table_fields(company_table_id: str, source_table_id: str) -> list[AppTableCreateHeader]:
    return [
        _field("岗位名称", TEXT),
        _field("岗位外部键", TEXT),
        _field("来源岗位ID", TEXT),
        _field("原始岗位名", TEXT),
        _field("企业", RELATION, table_id=company_table_id),
        _field("来源", RELATION, table_id=source_table_id),
        _field("企业性质", SINGLE_SELECT, options=[item.value for item in OwnershipGroup]),
        _field("岗位类别", TEXT),
        _field("专业要求", MULTI_SELECT),
        _field("工作地点", MULTI_SELECT),
        _field("学历", TEXT),
        _field("经验原文", TEXT),
        _field("最低年限", NUMBER),
        _field("最高年限", NUMBER),
        _field("招聘类型", SINGLE_SELECT, options=["校招", "社招", "实习", "管培", "其他", "未确认"]),
        _field("届别", MULTI_SELECT),
        _field("任职要求", TEXT),
        _field("岗位职责", TEXT),
        _field("原文链接", URL),
        _field("发布时间", DATE),
        _field("首次发现", DATE),
        _field("最后发现", DATE),
        _field("岗位状态", SINGLE_SELECT, options=["招聘中", "已下架"]),
        _field("解析置信度", NUMBER),
        _field("待审核原因", TEXT),
        _field("人工岗位名", TEXT),
        _field("人工专业", MULTI_SELECT),
        _field("人工届别", MULTI_SELECT),
        _field("人工经验", TEXT),
        _field("审核状态", SINGLE_SELECT, options=["待审核", "已确认", "已驳回"]),
        _field("人工备注", TEXT),
    ]


def run_table_fields(source_table_id: str) -> list[AppTableCreateHeader]:
    return [
        _field("运行ID", TEXT),
        _field("来源", RELATION, table_id=source_table_id),
        _field("状态", SINGLE_SELECT, options=["running", "succeeded", "partial", "failed"]),
        _field("完整抓取", SINGLE_SELECT, options=["是", "否"]),
        _field("新增", NUMBER),
        _field("更新", NUMBER),
        _field("未变", NUMBER),
        _field("下架", NUMBER),
        _field("错误数", NUMBER),
        _field("错误摘要", TEXT),
        _field("开始时间", DATE),
        _field("结束时间", DATE),
    ]


def serialize_fields(fields: dict[str, Any]) -> dict[str, Any]:
    output: dict[str, Any] = {}
    for key, value in fields.items():
        if value is None:
            continue
        if isinstance(value, datetime):
            aware = value.replace(tzinfo=value.tzinfo or UTC)
            output[key] = int(aware.timestamp() * 1000)
        elif isinstance(value, date):
            output[key] = int(datetime.combine(value, time.min, tzinfo=UTC).timestamp() * 1000)
        else:
            output[key] = value
    return output


def chunks(items: list[Any], size: int) -> Iterable[list[Any]]:
    for index in range(0, len(items), size):
        yield items[index : index + size]


def _plain_value(value: Any) -> Any:
    if isinstance(value, list):
        if value and isinstance(value[0], dict):
            return [
                item.get("text") or item.get("name") or item.get("value") or item.get("id") for item in value
            ]
        return value
    if isinstance(value, dict):
        return value.get("text") or value.get("name") or value.get("value") or value
    return value


def _string_value(value: Any) -> str:
    value = _plain_value(value)
    if isinstance(value, list):
        return "、".join(str(item) for item in value if item)
    return str(value or "")


def _url_value(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("link") or value.get("url") or "")
    return _string_value(value)


class FeishuSyncService:
    def __init__(self, gateway: BitableGateway, settings: Settings | None = None) -> None:
        self.gateway = gateway
        self.settings = settings or get_settings()

    def sync_all(self, session: Session) -> dict[str, dict[str, int]]:
        table_ids = self._table_ids()
        self.pull_manual_reviews(session, table_ids["companies"], table_ids["jobs"])
        companies = list(session.scalars(select(Company).order_by(Company.created_at)))
        sources = list(session.scalars(select(Source).order_by(Source.created_at)))
        company_result = self._upsert(
            table_ids["companies"], companies, "企业外部键", company_fields, "feishu_record_id"
        )
        source_result = self._upsert(
            table_ids["sources"], sources, "来源键", source_fields, "feishu_record_id"
        )
        session.flush()
        jobs = list(session.scalars(select(Job).order_by(Job.created_at)))
        runs = list(session.scalars(select(Run).order_by(Run.started_at)))
        job_result = self._upsert(table_ids["jobs"], jobs, "岗位外部键", job_fields, "feishu_record_id")
        source_record_ids = {source.key: source.feishu_record_id for source in sources}
        run_result = self._upsert(
            table_ids["runs"],
            runs,
            "运行ID",
            lambda run: run_fields(run, source_record_ids.get(run.source_key, "")),
            "feishu_record_id",
        )
        session.commit()
        return {"companies": company_result, "sources": source_result, "jobs": job_result, "runs": run_result}

    def pull_manual_reviews(self, session: Session, companies_table_id: str, jobs_table_id: str) -> None:
        companies = {item.external_key: item for item in session.scalars(select(Company))}
        for remote in self.gateway.list_records(companies_table_id):
            key = _string_value(remote.fields.get("企业外部键"))
            company = companies.get(key)
            if not company:
                continue
            company.feishu_record_id = remote.record_id
            if _string_value(remote.fields.get("审核状态")) != OwnershipReviewStatus.VERIFIED.value:
                continue
            group_text = _string_value(remote.fields.get("企业性质"))
            try:
                group = OwnershipGroup(group_text)
            except ValueError:
                logger.warning("invalid_manual_ownership company=%s value=%s", company.name, group_text)
                continue
            try:
                apply_verified_ownership(
                    company,
                    OwnershipSuggestion(
                        company_name=company.name,
                        ownership_group=group,
                        ownership_subtype=_string_value(remote.fields.get("性质子类")),
                        evidence_url=_url_value(remote.fields.get("证据链接")),
                        evidence_summary=_string_value(remote.fields.get("证据说明")),
                        confidence=1,
                        review_status=OwnershipReviewStatus.VERIFIED,
                    ),
                )
            except ValueError as exc:
                logger.warning("invalid_manual_ownership company=%s error=%s", company.name, exc)
        jobs = {item.external_key: item for item in session.scalars(select(Job))}
        for remote in self.gateway.list_records(jobs_table_id):
            key = _string_value(remote.fields.get("岗位外部键"))
            job = jobs.get(key)
            if not job:
                continue
            job.feishu_record_id = remote.record_id
            manual_fields = {
                "canonical_title": _string_value(remote.fields.get("人工岗位名")),
                "majors": _plain_value(remote.fields.get("人工专业")) or [],
                "cohort_years": _plain_value(remote.fields.get("人工届别")) or [],
                "experience": _string_value(remote.fields.get("人工经验")),
                "notes": _string_value(remote.fields.get("人工备注")),
            }
            job.manual_overrides = {key: value for key, value in manual_fields.items() if value}
            review_status = _string_value(remote.fields.get("审核状态"))
            if review_status:
                job.review_status = review_status
        session.flush()

    def _upsert(
        self,
        table_id: str,
        entities: list[Any],
        external_field: str,
        mapper: Any,
        id_attribute: str,
    ) -> dict[str, int]:
        remote_by_key = {
            _string_value(record.fields.get(external_field)): record
            for record in self.gateway.list_records(table_id)
        }
        creates: list[tuple[Any, dict[str, Any]]] = []
        updates: list[tuple[Any, RemoteRecord]] = []
        for entity in entities:
            fields = mapper(entity)
            remote = remote_by_key.get(_string_value(fields.get(external_field)))
            if remote:
                setattr(entity, id_attribute, remote.record_id)
                updates.append((entity, RemoteRecord(remote.record_id, fields)))
            else:
                creates.append((entity, fields))
        created_remote = (
            self.gateway.batch_create(table_id, [fields for _, fields in creates]) if creates else []
        )
        for (entity, _), remote in zip(creates, created_remote, strict=False):
            setattr(entity, id_attribute, remote.record_id)
        if updates:
            self.gateway.batch_update(table_id, [remote for _, remote in updates])
        return {"created": len(created_remote), "updated": len(updates)}

    def _table_ids(self) -> dict[str, str]:
        values = {
            "jobs": self.settings.feishu_jobs_table_id,
            "companies": self.settings.feishu_companies_table_id,
            "sources": self.settings.feishu_sources_table_id,
            "runs": self.settings.feishu_runs_table_id,
        }
        missing = [key for key, value in values.items() if not value]
        if missing:
            raise ValueError(f"飞书表 ID 未配置: {', '.join(missing)}")
        return {key: str(value) for key, value in values.items()}


def company_fields(company: Company) -> dict[str, Any]:
    return {
        "企业名称": company.name,
        "企业外部键": company.external_key,
        "法律主体": company.legal_entity_name,
        "父集团外部键": company.parent.external_key if company.parent else "",
        "企业性质": company.ownership_group,
        "性质子类": company.ownership_subtype,
        "置信度": company.ownership_confidence,
        "证据链接": {"link": company.evidence_url, "text": "查看证据"} if company.evidence_url else None,
        "证据说明": company.evidence_summary,
        "审核状态": company.review_status,
        "确认时间": company.verified_at,
    }


def source_fields(source: Source) -> dict[str, Any]:
    return {
        "来源名称": source.name,
        "来源键": source.key,
        "来源类型": source.source_type,
        "入口链接": {"link": source.base_url, "text": "打开来源"} if source.base_url else None,
        "调度": source.schedule,
        "是否启用": "是" if source.enabled else "否",
        "连续失败数": source.consecutive_failures,
        "最后成功时间": source.last_success_at,
        "最后错误": source.last_error,
    }


def job_fields(job: Job) -> dict[str, Any]:
    overrides = job.manual_overrides or {}
    return {
        "岗位名称": overrides.get("canonical_title") or job.canonical_title or job.title_raw,
        "岗位外部键": job.external_key,
        "来源岗位ID": job.source_job_id,
        "原始岗位名": job.title_raw,
        "企业": [job.company.feishu_record_id] if job.company.feishu_record_id else [],
        "来源": [job.source.feishu_record_id] if job.source.feishu_record_id else [],
        "企业性质": job.company.ownership_group,
        "岗位类别": job.category,
        "专业要求": overrides.get("majors") or job.majors,
        "工作地点": job.locations,
        "学历": job.education,
        "经验原文": job.experience_raw,
        "最低年限": job.experience_min,
        "最高年限": job.experience_max,
        "招聘类型": job.recruitment_type,
        "届别": overrides.get("cohort_years") or [f"{year}届" for year in job.cohort_years],
        "任职要求": job.requirements[:100000],
        "岗位职责": job.responsibilities[:100000],
        "原文链接": {"link": job.source_url, "text": "查看原文"},
        "发布时间": job.published_at,
        "首次发现": job.first_seen_at,
        "最后发现": job.last_seen_at,
        "岗位状态": job.status,
        "解析置信度": job.extraction_confidence,
        "待审核原因": "\n".join(job.review_reasons),
    }


def run_fields(run: Run, source_record_id: str = "") -> dict[str, Any]:
    return {
        "运行ID": run.run_id,
        "来源": [source_record_id] if source_record_id else [],
        "状态": run.status,
        "完整抓取": "是" if run.complete else "否",
        "新增": run.created_count,
        "更新": run.updated_count,
        "未变": run.unchanged_count,
        "下架": run.deactivated_count,
        "错误数": run.error_count,
        "错误摘要": run.error_summary,
        "开始时间": run.started_at,
        "结束时间": run.finished_at,
    }
