# 后端

FastAPI 应用，负责患者问询、分级与行动卡，同时托管前端构建产物。入口 [`main.py`](main.py) 只做组装；业务在 `modules/`，全局能力在 `core/` 与 `common/`。

模块职责与请求流向见[架构说明](../docs/ARCHITECTURE.md)，领域对象见[数据对象](../docs/DATA_MODELS.md)，分级规则见[患者行动卡规则](../docs/患者行动卡规则.md)。

## 启动

```powershell
# 仓库根目录
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --app-dir backend
```

启动时自动建表与迁移、清理过期登录态与过期匿名记录。接口文档在 `/docs`。

## 模块

| 模块 | 职责 | 说明 |
| --- | --- | --- |
| [`chat/`](modules/chat/README.md) | 连续对话、分级、行动卡、资料、提醒、摘要；分级与规则在 `chat/utils/` | 症状问询与分级入口 |
| [`eye_records/`](modules/eye_records/README.md) | 眼健康业务：成长册、眼健康档案、儿童视力随访计划（原 `child_vision/`） | 账号私有，新增资料默认关闭 |


| [`visit_prep/`](modules/visit_prep/README.md) | 账号就诊准备单、授权、版本与重试 | 账号私有，默认暂停新增与更新 |
| [`conversation/`](modules/conversation/README.md) | 历史会话管理：列表、搜索、标签、收藏、置顶、归档、导出、消息分页 | 单会话内的对话仍在 `chat/` |
| [`knowledge/`](modules/knowledge/README.md) | 语料、检索、向量存储与图检索 | 支撑患者病因科普与离线评估 |
| [`user/`](modules/user/README.md) | 注册、登录、登出、账号资料与密码管理 | 资料读写只作用于当前账号 |
| `core/` | 配置、异常、路径、SQLite | 模型接入在 `chat/llm.py` |
| `common/` | 登录态依赖（含可选登录） | 急症入口不需要账号 |

## 接口

所有接口在 `/api` 下。已下线的路径统一返回 **410 Gone**，响应里指回 `/api/patient/*`。

### 账号

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/account/register` | 注册并返回 token |
| `POST /api/account/login` | 登录 |
| `PATCH /api/account/me` | 修改当前账号的昵称或头像 |
| `POST /api/account/password` | 核对当前密码后改密，并吊销该账号的其他令牌 |
| `POST /api/account/logout` | 注销当前 token |
| `GET /api/account/me` | 当前账号；`model_configured` 表示平台是否配好模型 |
| `GET /api/account/usage` | 问询次数与最近一次时间 |

### 就诊准备单

`/api/visit-prep/sheets` 提供账号准备单的列表、创建、详情、更新与删除。创建使用 `Idempotency-Key`，更新和删除核对 `expected_revision`，响应禁止缓存。[请求与响应](../docs/业务拓展/就诊准备单接口.md#账号-http-接口)

### 眼健康档案

`/api/eye-records/archive` 提供本人启用、成员列表、检查时间线、保存、更正、删除、对照和打印数据。真实资料写入受 `EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED` 控制，儿童写入还需 `EYE_RECORDS_COLLECTION_ENABLED`。关停收集后已有资料可以读取、对照、打印和删除。[接口文档](../docs/业务拓展/眼健康档案接口.md)

### 患者问询

| 方法与路径 | 说明 |
| --- | --- |
| `GET /api/patient/safety` | 首屏急症清单与就医指引；不依赖登录、模型与检索 |
| `GET /api/patient/rules` | 已发布规则清单（ID、版本、来源），供审核核对 |
| `POST /api/patient/intake` | 开始规则化问询，兼容急症短表单。**无需登录** |
| `POST /api/patient/sessions` | 建立空白对话，返回 201 |
| `POST /api/patient/sessions/{id}/messages` | 提交一轮聊天、急症选项、追问回答或显式建议请求。支持 NDJSON 流和同 ID 重试 |
| `GET /api/patient/sessions/{id}/messages` | 恢复有序消息和最新行动卡 |
| `POST /api/patient/sessions/{id}/answers` | 回答追问，重新评估 |
| `POST /api/patient/sessions/{id}/reassess` | 症状变化后复评（与 answers 同一套逻辑） |
| `POST /api/patient/sessions/{id}/materials` | 保存粘贴的检查单文字并逐行核对 |
| `POST /api/patient/sessions/{id}/reminders` | 记录提醒（只接受能指出来源的安排） |
| `POST /api/patient/sessions/{id}/summary` | 按建议消息保存就医摘要至个人记录，支持 NDJSON 流与兼容 GET |
| `GET /api/patient/personal` | 当前账号或匿名密钥下已保存的提醒和摘要 |
| `DELETE /api/patient/sessions/{id}` | 删除这次问询及其资料与提醒 |
| `GET /api/patient/sessions` | 登录用户的问询历史，或本机匿名历史 |
| `GET /api/patient/export` | 导出当前账号的全部患者记录 |

**匿名会话**：`POST /api/patient/intake` 不带 token 时会创建匿名会话，返回 `guest_key`。未登录时用请求头 `X-Patient-Key` 认领。归属不匹配与不存在都返回 404。详细字段见[项目接口](../docs/API.md)。

`POST /api/patient/intake` 的请求体支持四种输入，可以组合：

```json
{
  "text": "刚才右眼像拉了黑窗帘",
  "answers": { "vision_loss": "yes", "pain": "no" },
  "flags": ["curtain"],
  "material_text": "左眼 眼压 21 mmHg",
  "guest_key": null
}
```

- `answers` 的键固定为 `sudden` / `vision_loss` / `curtain` / `flashes` / `pain` / `trauma` / `laterality`，值为 `yes` / `no` / `unknown`；
- `flags` 是急症短表单选项，取值与 `EMERGENCY_GUIDE` 里的 `flag` 一致（`sudden_vision_loss`、`curtain`、`floaters_flashes`、`severe_pain`、`chemical_injury`、`penetrating_injury`、`blunt_trauma`、`post_surgery`）。

响应结构：

```json
{
  "session": { "session_id": "...", "title": "...", "created_at": "..." },
  "decision": { "level": "emergency", "level_label": "立即就医", "rules": [], "missing": [], "generated_at": "..." },
  "card": { "headline": "...", "timeframe": "...", "self_actions": [], "escalation": [], "basis": [], "narrative_source": "template", "ai_generated": true },
  "questions": [{ "key": "vision_loss", "question": "...", "why": "..." }],
  "facts": [],
  "degraded": false,
  "disclosure": "本内容由 AI 按平台已发布规则生成…",
  "guest_key": null
}
```

`card.level` 只有五种：`emergency` / `urgent` / `routine` / `self_care` / `undetermined`，与「立即就医 / 尽快就医 / 预约或按计划复查 / 可短期自护并观察 / 暂无法判断」一一对应。

## 配置

服务端配置位于 `backend/.env`（模板见 [`.env.example`](.env.example)）。修改后重启服务。

| 配置项 | 默认 | 用途 |
| --- | --- | --- |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | 监听地址 |
| `RELOAD` | `0` | 开发热重载；开启会重载 torch，内存翻倍 |
| `PLATFORM_LLM_API_KEY` | 空 | 平台模型凭据，用于对话 Agent、回复审核与兼容说明。留空时使用本地规则和模板 |
| `PLATFORM_LLM_BASE_URL` / `PLATFORM_LLM_MODEL` | 空 / `gpt-4.1` | OpenAI 兼容端点与模型名 |
| `LLM_TIMEOUT` / `LLM_MAX_RETRIES` | `60` / `1` | 单次调用超时（秒）与重试 |
| `LLM_DISABLE_THINKING` | `1` | 关闭 DeepSeek thinking 以降低延迟 |
| `PATIENT_MAX_QUESTIONS` | `3` | 一轮最多追问几个问题 |
| `PATIENT_GUEST_RETENTION_DAYS` | `30` | 匿名记录保留天数；`0` 不自动清理 |
| `PATIENT_NARRATIVE_ENABLED` | `1` | 旧版非急症接口是否允许模型从固定说明中选择附句 |
| `PATIENT_NARRATIVE_MAX_CHARS` | `600` | 解释字数上限，超过回退模板 |
| `EYE_HEALTH_ARCHIVE_COLLECTION_ENABLED` | `0` | `1` 开启本人资料写入。儿童写入另受成长册开关控制 |
| `VISIT_PREP_COLLECTION_ENABLED` | `0` | `1` 允许本人和受托成年家属的账号准备单新增与更新，关闭时仍可读和删除已有准备单 |
| `RAG_ENABLED` / `RAG_TOP_K` / `RAG_MIN_SCORE` | `1` / `6` / `0.35` | 患者科普与通用检索的开关、条数与相对阈值 |
| `RAG_MODE` | `hybrid` | 通用检索支持 `bm25` / `vector` / `hybrid`。患者科普使用本地 BM25 |
| `RAG_VECTOR_MODEL` | `intfloat/multilingual-e5-small` | 多语言向量模型 |
| `RAG_LANG_GATE` | `0.89` | 跨语言配额门控；换模型或语料大改后必须重标 |
| `GRAPH_RAG_ENABLED` | `0` | 图检索（研究用途） |
| `CORS_ORIGINS` | `127.0.0.1:5500`、`localhost:5500` | 只有 Vite 开发服务器需要 |
| `FRONTEND_DIST` | `../frontend/dist` | 前端构建产物目录 |
| `HF_ENDPOINT` | 空 | 模型下载镜像 |

旧的 `REPORT_*`、`VERIFY_*`、`CHAT_*`、`RETRIEVAL_*`、`MULTI_AGENT_MODE`、`ANALYSIS_PIPELINE`、`ORIGINAL_RETENTION_DAYS` 已不再读取；单用户模式的 `OPENAI_API_KEY` 只作为 `PLATFORM_LLM_*` 的兼容回退。

## 数据与迁移

SQLite 固定在 `backend/ocupanel.db`。启动时的 `database.init_db()` 会：

1. 建 `users` / `sessions` / `conversations` / `messages` 与 `care_*` 表，增量创建 `care_events`、`care_messages`，并给旧提醒补可空的来源列；
2. 建 `eye_*`、`visit_prep_*` 和 `vision_plan*` 表。启动时清理超过 24 小时的准备单创建幂等记录与规划创建幂等记录。

数据库迁移以增量建表与加列完成，保留已有会话和关联资料的外键。

旧表（`llm_configs`、`reports`、`report_jobs`、`agent_traces`、`screening_*`）不再读写、也不在新库创建；存量数据用 [`tools/legacy_cleanup.py`](../tools/legacy_cleanup.py) 盘点与清理，步骤见[部署指南](../docs/DEPLOY.md#存量数据)。

会话输入、版本化决定、行动卡和消息在一个 SQLite 事务中保存。旧版非急症接口在保存后才调用可选模型，模型只收到级别和固定说明选项。

## 平台模型自检

在 `backend/` 下使用项目 Python 环境运行。

```powershell
..\.venv\Scripts\python.exe -m common.utils
```

自检向配置的端点发送两次合成请求，分别验证文本补全和结构化候选追问，报告耗时与端点提供的用量信息。两项通过时退出码为 0，任一失败时为 1。文本通过而结构化动作失败时，核对端点和模型的工具调用支持。凭据留空时，患者仍可通过本地规则使用问询和行动卡。

## 测试

```powershell
# 全部离线回归（不加载向量模型、不调真实模型）
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests
```

用例组织见 [`tests/README.md`](tests/README.md)。

## 开发约定

见 [`AGENT.md`](AGENT.md)：`router` 只做 HTTP，`service` 管业务，`repository` 只读写存储；分级与放行条件只能在 `modules/chat` 里改，并同步规则版本与文档。
