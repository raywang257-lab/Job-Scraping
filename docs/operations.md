# 运维手册

## 1. 架构与调度

Docker Compose 启动三个服务：`api`、`worker` 和 `db`。只有 `worker` 启动 APScheduler；每个来源任务再通过 PostgreSQL 运行锁防止重入。

- 腾讯、美团、字节跳动、米哈游：每 6 小时整点采集。
- 公众号：Windows 任务计划程序在 08:00 和 22:00 运行桥接命令。
- 原始快照：每天 03:20 清理超过 180 天的记录；结构化版本不清理。

所有调度均使用 `Asia/Shanghai`。完整抓取时岗位连续两次缺失才下架；失败或不完整抓取不会下架任何岗位。

## 2. 服务器部署

```bash
cp .env.example .env
# 填写强随机 ADMIN_TOKEN、INGEST_TOKEN、POSTGRES_PASSWORD 和飞书凭据
docker compose up --build -d
docker compose ps
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
```

对外提供公众号批量入口时，必须在 API 前放置 HTTPS 反向代理。不要将 PostgreSQL 端口暴露到公网。

常用命令：

```bash
docker compose exec api job-scraping init-db
docker compose exec api job-scraping run-source tencent
docker compose exec api job-scraping sync-feishu
curl -H "Authorization: Bearer $ADMIN_TOKEN" \
  "https://example.com/api/v1/runs?limit=20"
```

## 3. 飞书 Base 初始化

1. 创建飞书自建应用，为应用开通多维表格应用的创建、读取和写入权限，并让应用可访问目标飞书文件夹。
2. 在 `.env` 填写 `FEISHU_APP_ID`、`FEISHU_APP_SECRET` 和 `FEISHU_FOLDER_TOKEN`。
3. 运行 `job-scraping setup-feishu`。命令会创建一个 Base 和“企业、来源、岗位、运行记录”四张关联表，并输出需回填的 Base/table ID。
4. 将输出值写入 `.env`，重启 `api` 和 `worker`，执行一次 `job-scraping sync-feishu`。

飞书人工字段是权威审核层：

- 企业表的“企业性质、性质子类、审核状态”设为“已确认”后，后续同步会先拉取并锁定该结论。
- 岗位表的“人工岗位名、人工专业、人工届别、人工经验、人工备注”与机器字段分开保存，重新抓取不会覆盖。

## 4. Windows 公众号桥接

公众号 RPA 使用 [Dhaizei/wechat-article-rpa `51086fe`](https://github.com/Dhaizei/wechat-article-rpa/tree/51086fe) 的固定版本。该项目与本仓库分开安装；本仓库不复制其代码、Cookie 或微信登录信息。

```powershell
git clone https://github.com/Dhaizei/wechat-article-rpa.git
cd wechat-article-rpa
git checkout 51086fe
```

RPA 结果写入本机 MongoDB 后，在本仓库的 Windows 环境配置：

```powershell
$env:BACKEND_URL="https://job-scraping.example.com"
$env:INGEST_TOKEN="replace-with-ingest-only-token"
$env:WECHAT_MONGO_URI="mongodb://127.0.0.1:27019/"
$env:WECHAT_MONGO_DATABASE="weixin"
$env:WECHAT_MONGO_COLLECTION="article"
$env:BRIDGE_STATE_PATH="C:\Job-Scraping\bridge-state.json"
job-scraping bridge-wechat --batch-size 100
```

用 Windows 任务计划程序分别在每天 08:00 和 22:00 运行该命令。桥接只在 HTTPS 上传成功后推进 `bridge-state.json` 游标；断网或 5xx 会指数退避重试，同一文章由后端幂等键去重。

## 5. 告警与排障

配置 `FEISHU_ALERT_WEBHOOK` 后，连续两次采集失败、飞书同步异常会发送汇总告警；普通成功不通知。微信授权失效通常表现为 RPA 无新文章或本地任务失败，应由 Windows 任务计划程序将非零退出码纳入本机监控。

检查顺序：

1. `GET /ready` 确认数据库可用。
2. `GET /api/v1/runs` 检查最近错误摘要。
3. `docker compose logs worker --since 2h` 检查抓取和飞书限流重试。
4. Windows 上确认微信仍登录、MongoDB 有新文章，且 `BACKEND_URL` 证书有效。

## 6. 本地验证

```bash
make verify
pip-audit
docker compose config
docker build -t job-scraping:local .
```

普通 CI 不访问招聘站点。只在获得运行环境授权且安装 Chromium 后手动执行：

```bash
playwright install chromium
RUN_LIVE_TESTS=1 pytest -m live tests/test_live_sources.py
```
