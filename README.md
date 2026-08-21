# Job-Scraping

招聘官网与微信公众号招聘信息的自动采集、结构化、生命周期管理和飞书多维表格同步服务。

## 首版能力

- 腾讯、美团、字节跳动、米哈游招聘官网适配器。
- 规则优先提取企业性质、行业大类、招聘批次、招聘对象、地点、岗位、截止时间和投递方式。
- 集团与法律主体分层的企业性质分类，支持人工确认和证据链接。
- PostgreSQL 去重、版本记录、连续两次缺失后下架、再现恢复。
- 飞书多维表格单表同步，固定为 9 个业务字段，按稳定记录 ID 和岗位/投递方式组合去重更新。
- Windows 微信 RPA 桥接，通过 HTTPS Bearer Token 批量上传公众号文章。
- FastAPI 健康检查和运维 API，APScheduler 单 Worker 调度，Docker Compose 部署。

## 快速开始

```bash
cp .env.example .env
docker compose up --build
```

API 默认位于 `http://localhost:8000`：

```bash
curl http://localhost:8000/health
```

本地开发：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
pytest
```

详细配置、飞书建表、Windows RPA 和部署见 [运维手册](docs/operations.md)。

## 安全与边界

- 只采集公开招聘信息，请遵守目标站点条款、`robots.txt` 和低频访问限制。
- 不把模型推测写成已确认事实；没有充分证据的企业性质保持“未确认”。
- 不提交 `.env`、Cookie、微信登录信息、飞书密钥或原始生产数据。
