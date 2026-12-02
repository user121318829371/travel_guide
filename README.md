# 智能旅行规划助手 · Travel Guide

[![CI](https://github.com/user121318829371/travel_guide/actions/workflows/ci.yml/badge.svg)](https://github.com/user121318829371/travel_guide/actions/workflows/ci.yml)

输入目的地、日期和偏好，由多个 Agent 协作产出一份**可编辑、可分享、带预算**的逐日行程；后端通过 SSE 实时推送生成进度。

> 无需任何 API Key 即可启动：地图与 LLM 未配置时会自动降级为离线 fixture 数据与确定性实现，适合先跑通再接入真实服务。

---

## 功能特性

- **多 Agent 编排**：意图解析 → 目的地发现 → 日程规划 → 预算核算，分阶段流式返回
- **行程可编辑**：增 / 删 / 改 / 移动单个条目，改完可重算预算与门票参考价
- **地图能力**：高德 POI 检索、驾车/步行路径、静态地图代理；未配置 Key 时使用内置 SVG 地图兜底
- **配图**：Unsplash 景点图，带 24h 缓存；留空则不配图
- **协作与分享**：只读分享链接、邀请码协作、成员管理
- **免登录归属**：前端生成设备 UUID 走 `X-Device-Id`，后续可一键迁移到账号
- **可观测性**：Prometheus 指标、5xx 阈值告警、按 IP 限流

## 技术栈

| 层 | 选型 |
|---|---|
| 后端 | FastAPI 0.115 · Pydantic v2 · SQLAlchemy 2（异步）· SQLite / PostgreSQL · Redis |
| 前端 | Vue 3.5 · TypeScript · Vite 5 · Pinia · Vue Router · Element Plus · vue-i18n |
| 部署 | Docker Compose · Nginx（含 SSE 免缓冲配置） |

## 目录结构

```
.
├── backend/                    FastAPI 服务
│   ├── app/agents/             LLM Agent：intent / discovery / planner / budget
│   ├── app/api/v1/             路由层（itineraries / catalog / shares / collab）
│   ├── app/services/           编排、预算、排期、行程编辑、配图等业务逻辑
│   ├── app/tools/              高德、Unsplash 适配（MapProvider 抽象）
│   ├── app/schemas/            接口契约唯一来源
│   └── tests/                  pytest 用例
├── frontend/                   Vue 3 前端
│   └── src/{api,components,views,stores,composables}
├── deploy/                     docker-compose.yml 与部署环境变量模板
├── .github/workflows/ci.yml    CI（ruff + pytest / typecheck + build）
└── 智能旅行规划助手开发文档.md   完整设计与接口文档
```

---

## 快速开始

**前置要求**：Python 3.11 ~ 3.13、Node.js ≥ 20

### 1. 启动后端

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

cp .env.example .env               # 可留空，先跑通再填 Key
uvicorn app.main:app --reload
```

| 地址 | 用途 |
|---|---|
| <http://localhost:8000/healthz> | 健康检查 |
| <http://localhost:8000/docs> | Swagger 交互文档 |
| <http://localhost:8000/openapi.json> | OpenAPI 契约 |

### 2. 启动前端

```bash
cd frontend
npm install
npm run dev
```

打开 <http://localhost:5173>。前端统一请求 `/api/v1`，开发环境由 Vite 代理转发到 `8000`，无需处理跨域。

### 3. 验证一次生成

```bash
curl -X POST http://localhost:8000/api/v1/itineraries \
  -H "Content-Type: application/json" \
  -H "X-Device-Id: demo-device-0001" \
  -d '{
    "destination": "成都",
    "start_date": "2026-11-10",
    "end_date": "2026-11-12",
    "travelers": 2,
    "budget_level": "comfort",
    "preferences": ["美食", "人文历史"]
  }'
```

返回 `202` 及 `task_id` / `itinerary_id`，随后订阅
`GET /api/v1/itineraries/{task_id}/stream` 获取 SSE 进度。

---

## 环境变量

仓库**不包含任何真实密钥**。`backend/.env`、`deploy/.env` 均已被 `.gitignore` 排除，仓库内只保留 `.env.example` 模板：

```bash
cp backend/.env.example backend/.env
cp deploy/.env.example  deploy/.env
```

### 后端（`backend/.env`）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `APP_VERSION` | `0.1.0` | 版本号，随健康检查返回 |
| `DEBUG` | `true` | 调试模式 |
| `CORS_ORIGINS` | `["http://localhost:5173"]` | 允许的前端来源（JSON 数组） |
| `DATABASE_URL` | `sqlite+aiosqlite:///./dev.db` | 数据库连接串；生产用 `postgresql+asyncpg://...` |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis 连接串 |
| `MAP_PROVIDER` | `amap` | `amap` 或 `fixture` |
| `AMAP_WEB_KEY` | 空 | 高德 Web 服务 Key（地理编码 / POI / 路径），**仅后端持有** |
| `AMAP_JS_KEY` | 空 | 高德 JS API Key，经 `/api/v1/config` 下发给前端 |
| `AMAP_SECURITY_CODE` | 空 | JS API 2.0 安全密钥 |
| `UNSPLASH_ACCESS_KEY` | 空 | 景点配图；留空则关闭配图 |
| `PHOTO_CACHE_TTL_SECONDS` | `86400` | 配图检索缓存时长 |
| `LLM_BASE_URL` | `https://api.deepseek.com/v1` | OpenAI 兼容端点 |
| `LLM_API_KEY` | `dev-llm-key` | 保持占位值则使用确定性实现，不发起真实调用 |
| `LLM_MODEL` | `deepseek-chat` | 主模型 |
| `LLM_FALLBACK_MODEL` | 空 | 备用模型 |
| `MAX_GENERATE_PER_IP_DAY` | `20` | 单 IP 每日生成上限 |
| `MAX_CONCURRENT_GENERATE` | `20` | 并发生成任务上限 |
| `RATE_LIMIT_ENABLED` | `true` | 限流总开关 |
| `RATE_LIMIT_GENERATE` / `_WINDOW_SECONDS` | `5` / `600` | 生成接口 5 次 / 10 分钟 |
| `RATE_LIMIT_QUERY_PER_MINUTE` | `60` | 查询接口每分钟次数 |
| `MAX_SSE_PER_IP` | `3` | 单 IP 并发 SSE 连接数 |
| `ALERT_5XX_THRESHOLD` | `5` | 连续 5xx 触发 `ALERT` 日志 |
| `TICKET_PRICE_PROVIDER` | `fixture` | `fixture` 离线模拟；接 OTA 时切换 |
| `TICKET_PRICE_TTL_SECONDS` | `900` | 门票快照缓存 |

### 前端（`frontend/.env.development` / `.env.production`）

| 变量 | 说明 |
|---|---|
| `VITE_API_BASE` | 开发环境代理目标，默认 `http://localhost:8000`；生产为 `/` |
| `VITE_AMAP_JS_KEY` | JS API Key。**构建期注入，会出现在产物中**，须在高德控制台配置域名白名单 |
| `VITE_AMAP_SECURITY_CODE` | 安全密钥，建议生产改为代理下发 |

### 部署（`deploy/.env`）

在 `.env.example` 基础上额外需要：

| 变量 | 说明 |
|---|---|
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | 数据库账号，**生产务必改掉默认值** |
| `DATABASE_URL` | 指向 `db` 服务的 `postgresql+asyncpg://...` 连接串 |

### 降级行为

| 未配置项 | 表现 |
|---|---|
| `AMAP_WEB_KEY` 为空 | `MapProvider` 自动回退 fixture，日志输出 warning，前端用内置 SVG 地图 |
| `UNSPLASH_ACCESS_KEY` 为空 | 行程生成不带配图，其余流程正常 |
| `LLM_API_KEY` 为占位值 | 使用 `NullLLM`，走确定性规划实现 |

---

## 接口一览

统一前缀 `/api/v1`，全部请求建议携带 `X-Device-Id`（前端自动从 localStorage 生成 UUID）。

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/itineraries` | 提交生成请求，`202` 返回 `task_id` |
| `GET` | `/itineraries/{task_id}/stream` | SSE 流式进度 |
| `GET` | `/itineraries` | 历史行程列表 |
| `GET` | `/itineraries/{id}` | 行程详情 |
| `PATCH` | `/itineraries/{id}` | 编辑条目（增 / 删 / 改 / 移动） |
| `POST` | `/itineraries/{id}/recalculate` | 重算预算 |
| `GET` | `/itineraries/{id}/ticket-prices` | 门票参考价 |
| `PATCH` | `/itineraries/{id}/favorite` | 收藏 / 取消收藏 |
| `GET` | `/itineraries/{id}/static-map` | 静态地图代理 |
| `GET` | `/pois/search` | POI 检索 |
| `GET` | `/config` | 前端运行时配置（如 JS Key） |
| `POST` | `/itineraries/{id}/share` | 创建只读分享 |
| `GET` | `/shares/{share_id}` | 读取分享内容 |
| `POST` | `/itineraries/{id}/collab-invite` | 生成协作邀请 |
| `GET` | `/collab/{token}` | 邀请信息 |
| `POST` | `/collab/{token}/join` | 加入协作 |
| `GET` | `/itineraries/{id}/collaborators` | 协作成员列表 |
| `DELETE` | `/itineraries/{id}/collaborators/me` | 退出协作 |
| `POST` | `/auth/claim` | 设备名下行程迁移到账号 |
| `GET` | `/healthz` 与 `/api/v1/healthz` | 健康检查，根层直链便于反向代理探测 |
| `GET` | `/metrics` | Prometheus 指标（不在 OpenAPI 中展示） |

完整字段与校验规则见 Swagger `/docs`，或仓库根目录开发文档。

---

## 开发命令

### 后端

```bash
pytest -q                      # 全量测试
ruff check app tests           # 代码检查
```

### 前端

```bash
npm run typecheck              # vue-tsc 类型检查
npm run build                  # 生产构建
```

### 契约同步

改动 `backend/app/schemas/` 后，重新生成 OpenAPI 与前端类型，避免接口漂移：

```bash
cd backend && python scripts/export_openapi.py
cd ../frontend && npm run gen-types
```

---

## Docker 部署

```bash
cd deploy
cp .env.example .env           # 填入 Key 与数据库密码
docker compose up -d --build
```

启动后访问 <http://localhost:8080>。Nginx 已为 `/api/` 关闭 `proxy_buffering`，
保证 SSE 事件不被攒批。

---

## 安全说明

- 所有三方 Key 仅通过环境变量注入，仓库内只有 `.env.example` 占位模板
- `AMAP_WEB_KEY`、`UNSPLASH_ACCESS_KEY`、`LLM_API_KEY` 只在后端使用，不下发浏览器
- `VITE_AMAP_JS_KEY` 属于构建期公开变量，**必须**配合高德控制台域名白名单使用
- `.gitignore` 覆盖 `.env*`、本地数据库（`*.db`）、依赖目录与编译产物
- 若曾不慎提交真实密钥，请立即在对应平台轮换，而不是仅删除提交

## 许可证

MIT
