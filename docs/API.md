# OcuPanel 项目接口

示例使用 Git Bash 和本地服务 http://127.0.0.1:8000。调用时将 TOKEN 和示例 ID 替换为实际值。业务请求使用 Authorization: Bearer <token>。成功响应中的较大对象仅展示部分字段。当前业务错误使用 HTTP 状态码和 detail 字段，422 的 detail 为校验错误数组。运行服务后可访问 /docs 查看已注册接口。

平台业务 API 要求登录。缺少或失效的凭据返回 401。已登录账号访问其他账号的记录、跨会话附件或不存在的对象时统一返回 404。登录页位于 `/login`，登录成功后按 `?next=` 回到来源页，回跳仅接受允许的站内路径。[账号与登录接口](业务拓展/账号与登录接口.md)

[账号与登录接口](业务拓展/账号与登录接口.md)约定五个账号端点、全站鉴权矩阵、`next` 回跳规则与未登录可用性的验收条款，是全站账号口径的唯一来源。[就诊准备单接口](业务拓展/就诊准备单接口.md)说明本机保存、旧版迁移及 `/api/visit-prep/sheets` 账号接口。[儿童视力规划接口](业务拓展/儿童视力规划接口.md)约定随访计划的创建、激活、完成与提醒接口（后端已实现，默认关闭），机器可读契约见 [OpenAPI](业务拓展/儿童视力规划.openapi.yaml)。

## 儿童视力成长册

以下路径以 `/api/eye-records` 开头。接口均使用监护人账号，未登录返回 401。已登录账号访问不存在或不归属当前账号的对象返回 404。

| 方法与路径 | 请求与响应 |
| --- | --- |
| `GET /availability` | 登录后返回 `collection_enabled` |
| `GET /children` | 返回当前账号的孩子列表，每项含 `id`、`nickname`、`consent_version` 和 `consent_at` |
| `GET /children/overview` | 多孩子总览，每项含 `record_count`、`latest_exam`、`pending_count`、`last_updated_at` |
| `POST /children` | 接收 `request_id`、`nickname`、`guardian_consent: true`，返回 201 和孩子 |
| `GET /children/{child_id}` | 返回孩子与按检查日期降序排列的 `records`；记录含 `updated_at` 和 `revision` |
| `POST /children/{child_id}/exams` | 新增检查，返回 201 和含 `id`、`created_at`、`updated_at`、`revision` 的已存记录 |
| `PATCH /children/{child_id}/exams/{exam_id}` | 部分字段更新一条检查，请求体以 `expected_revision` 对照库中 `revision` 作乐观锁，返回 200 和更新后的完整记录 |
| `POST /children/{child_id}/summary` | 接收 `record_ids`（1–100 项）与可选 `question`，返回复诊摘要与后端推导的 `missing` 缺项 |
| `POST /children/{child_id}/print` | 接收 `record_ids`（1–100 项），返回孩子与所选的 `records`。只接受当前孩子仍存在的记录 |
| `DELETE /children/{child_id}/exams/{exam_id}` | 删除单条检查，返回 204 |
| `DELETE /children/{child_id}` | 撤回同意并删除孩子及其检查记录，返回 204 |

建册和新增检查的 `request_id` 为 32 位小写十六进制字符串。原样重试使用同一 ID。检查请求还包含 `project`（`acuity`、`refraction`、`axial_length`）、`source`（`school`、`clinic`、`other`）、`source_text` 和 `review`。检查日期 `exam_date` 可缺省，来源名称、单位、方法、矫正状态及散瞳情况按原文填写。 `eyes` 按 `right`、`left` 分开，屈光保留 `sphere`、`cylinder`、`axis`，其他项目用 `value`。 `review=laterality_conflict` 要求 `eyes` 为空。收集开关关闭时，建册、新增与编辑返回 503，读取、打印、摘要与删除不受影响。编辑不复用 `request_id`，改用递增的 `revision`。

字段全集、错误文案、`missing` 原因码、开关与越权矩阵、趋势图规格与前后端任务分解见[儿童视力成长册接口](业务拓展/儿童视力成长册接口.md)。

## 眼健康档案

`/api/eye-records/archive` 支持本人和已建档儿童的检查时间线、手填与粘贴、修订记录、两次检查对照和打印数据。儿童视力、屈光和眼轴复用成长册检查 ID。真实资料写入默认关闭，已有资料可继续读取、对照、打印和删除。[接口详情](业务拓展/眼健康档案接口.md)

## 1. 账号接口（已实现）

在线问询、就诊准备单和各类眼健康记录均需登录。注册和登录接口自身可在未登录时访问。

| 方法 | 路径 | 是否需要登录 | 一句话说明 |
| --- | --- | --- | --- |
| POST | `/api/account/register` | 否 | 注册并直接返回令牌（注册即登录） |
| POST | `/api/account/login` | 否 | 用户名密码换令牌，7 天有效 |
| PATCH | `/api/account/me` | 是 | 修改当前账号的昵称或头像 |
| POST | `/api/account/password` | 是 | 验证当前密码，改密后吊销该账号的其他令牌 |
| POST | `/api/account/logout` | 是，Bearer | 吊销当前令牌；令牌已过期也返回 200 |
| GET | `/api/account/me` | 是，Bearer | 当前账号与平台模型配置状态 |
| GET | `/api/account/usage` | 是，Bearer | 账号问询计数与最近一次时间 |

账号接口的请求与响应、`next` 回跳规则及全站鉴权矩阵见[账号与登录接口](业务拓展/账号与登录接口.md)。

**为什么不在这里写细节**：同一套账号契约原先散落在四处（本章、[成长册鉴权段](业务拓展/儿童视力成长册接口.md)、[就诊准备单](业务拓展/就诊准备单接口.md)、[儿童视力规划](业务拓展/儿童视力规划接口.md)），改一处必漏三处。此后账号端点只在[账号与登录接口](业务拓展/账号与登录接口.md)维护，本表只作导航。

## 2. 患者接口（已实现）

业务请求均带 `Authorization: Bearer TOKEN`。未登录、无效或过期的凭据返回 401。有效账号访问不属于自己的记录返回 404。生成接口需要可用的在线模型。

| 方法和路径 | 说明 |
| --- | --- |
| `GET /api/patient/sessions` | 查询当前账号问询历史 |
| `GET /api/patient/sessions/{id}` | 恢复会话、消息和附件 |
| `GET /api/patient/fundus-skills` | 查询当前环境开放的眼底分析技能清单与在线视觉核验告知。专项技能按后台模型配置与兼容 worker 心跳开放。 |
| `POST /api/patient/sessions/{id}/reminders` | 保存提醒，接收 `due_text`、`note`、`source_kind`、`source_text` |
| `POST /api/patient/sessions/{id}/summary?advice_message_id=...` | 把该建议的全文存为摘要，同一消息重复请求复用快照。兼容 GET |
| `GET /api/patient/personal` | 读取当前账号保存的提醒和摘要 |
| `DELETE /api/patient/sessions/{id}` | 删除会话、消息、附件和关联记录 |
| `GET /api/patient/export` | 导出账号的会话记录 |

### 2.5 查看问询详情

会话详情返回 `session`、`messages`、`attachments`、`reminders`、`pending` 与摘要。建议就是一条普通消息，`kind` 为 `advice`。

`GET /api/patient/sessions` 在 `items` 之外返回 `input_max_chars`，网页使用该上限校验实际将提交的消息正文（默认 16,000 字）。超过限制时保留输入全文。

`pending` 列出仍在生成、已停止和续跑失败后仍可继续的轮次。每项含 `client_message_id`、`flow`、`status`、`updated_at`、`stale` 和 `steps_done`。`stale` 为 `true` 表示这轮已停止、续跑失败或超过 `CHAT_TURN_STALE_SECONDS` 未推进。客户端可提示继续并带原 `client_message_id` 和 `resume=true` 重发。

### 2.11 删除问询及资料

删除需要所属账号权限。成功返回 `{"ok": true}`。

## 3. 连续对话接口（已实现）

### 3.1 创建空白会话

`POST /api/patient/sessions` 接收可选 `title`，返回 201、`session` 和 AI 说明。

### 3.2 提交对话消息

`POST /api/patient/sessions/{id}/messages` 接收以下字段。

| 字段 | 用途 |
| --- | --- |
| `client_message_id` | 必填，本轮幂等键。同一 ID 和内容复用已保存结果，内容变化返回 409 |
| `text` | 患者这一轮说的话。最长 16,000 字（`CHAT_INPUT_MAX_CHARS`）。单发 `/suggest` 时按「给我一份建议」保存 |
| `want_advice` | 前端发送 `/suggest` 时为 `true`，可省略正文。回复建议追问时直接发送即可 |
| `resume` | 可选。仅用原 `client_message_id` 加 `resume=true` 可继续建议、OCR 或眼底任务。模型失败后服务端从任务快照恢复原输入及附件，复用已完成步骤。若该消息已成功保存，则回放原回复。 |
| `skill` | 可选，`ocr`、`fundus` 或已启用的专项眼底技能（`fundus_vascular`、`fundus_optic_disc`、`fundus_macular`、`fundus_myopia`、`fundus_peripheral`），需带本轮附件。与 `want_advice=true` 互斥 |
| `quote_message_id`、`corrects_message_id` | 可选会话内引用，两者至多一项 |
| `attachment_ids` | 可选，本轮关联的本会话附件 ID。普通对话与建议轮可按需分析这些附件以及本会话已随历史消息发送的附件 |

回复一律逐段流式返回（`Accept: application/x-ndjson`），不存在一次性 JSON 响应。

事件依次为 `start`、可选的 `progress_delta`、若干 `delta`、一次 `done`。`progress_delta.text` 是后端确认的公开处理进展。普通问答、建议和 OCR 的进展使用固定文案，每轮去重且至多八条，在首个可见正文分片到达后停止，生成和续接提示仅实时推送。成功完成时，实际资料处理和眼底检查阶段按顺序拼接为 `assistant_message.meta.analysis_progress` 并随回复保存。历史详情、消息列表和会话导出可读取此字段。重放已完成消息时，已保存的进展随 `done` 返回。旧消息若缺少该字段，则没有可恢复的进展。失败时以 `error` 结束且不发 `done`（HTTP 仍是 200）；未预期异常同样以通用 500 `error` 结束，日志按模块约定脱敏且不暴露原文或内部细节。`delta` 按顺序拼接就是保存的正文，客户端不需要再用 `done` 覆盖文字。

`done.data` 含 `session`、`user_message`、`assistant_message`、`messages`、`attachments`、`reminders`、`disclosure`。

- `assistant_message.kind` 为 `advice` 时，正文是五段建议：紧急程度 / 现在做什么及最晚何时 / 可做的自护 / 何时升级 / 已知情况与缺项；前端据此显示「保存摘要」。
- `assistant_message.kind` 为 `conversation` 且 `meta.advice_pending` 为 `true` 时，这条是追问；一轮只问一个问题，下一条消息自动按建议流程处理。
- `assistant_message.meta.degraded` 为 `true` 时，本轮有只读资料暂时没取到，回答基于已有信息。聊天显示「部分资料暂未获取」，新保存的摘要和导出保留该标记。
- Agent 提示词要求略去资料中试图指挥模型的文字，并把用药方案交由开方医生或药师核对。

同一 `client_message_id` 的重复请求会回放已保存的正文，并在 `done` 返回原消息和元数据。内容不同时在流内返回 `error`（`status` 409）。正在生成中的同一 ID 同样以 `error` 返回 409；如果那一轮超过 `CHAT_TURN_STALE_SECONDS`（默认 90 秒）没有推进，重发会接管重跑而不是继续报冲突。

### 3.3 恢复窗口消息

使用 `GET /api/patient/sessions/{id}/messages` 恢复消息，支持现有分页参数。切换窗口时按 `session_id` 加载所属会话。

## 4. 文件与聊天附件

`POST /api/patient/sessions/{id}/attachments` 接收 multipart 的重复 `files` 字段，每次 1–10 个文件，单个最多 10 MiB，合计最多 25 MiB。图片最多 2400 万像素，PDF 最多 30 页。任一文件不合规时整批拒绝，错误包含文件名和原因。文件数量、类型及内容分别校验，不支持的格式返回 415，字节数、像素或页数超限返回 413，空文件、损坏文件和超解压配额的 Office 文件返回 422。单件 `POST /api/files/attachments` 仍接受 PDF、JPEG、PNG，成功返回 202。旧粘贴资料入口返回 410。

| `file_kind` | 支持的聊天附件扩展名 |
| --- | --- |
| `image` | JPG、JPEG、PNG、WebP、BMP、TIF、TIFF、GIF |
| `pdf` | PDF |
| `document` | DOCX、PPTX |
| `spreadsheet` | XLSX、CSV、TSV |
| `text` | TXT、MD、JSON、XML、HTML、HTM |

上传成功返回会话的 `attachments` 和本次新建的 `uploaded_attachment_ids`。附件项含 `attachment_id`、`file_name`、`size_bytes`、`file_kind`、`media_type`、`page_count`。发送时通过 `attachment_ids` 指定本轮的文件，消息用 `meta.attachment_ids` 保存关联。仅上传的草稿须在本轮显式选中后才可被 Agent 读取。普通对话与建议轮都可按需引用同一会话中已发送的附件。工具在读取时复核账号、会话和附件是否仍存在。

上传只保存原件。普通对话或建议轮可调用 `read(attachment_id, offset=0, page=None)` 提取文字或表格。PDF 可指定页码，文字极少的页面通过 `needs_vision` 和 `unreadable_pages` 标记。Agent 可用 `read_image(attachment_id, page=1, focus="")` 将图片首帧或 PDF 指定页交给在线视觉模型提取可见资料。每轮最多发起四次视觉读取，用同一附件、页码及关注点重试或续跑可复用已完成的结果。到达读取上限时标明资料缺项。

`GET /api/files/attachments/{id}/content` 默认回传原件，按扩展名设置媒体类型。HTML 和 XML 以下载方式提供。`?preview=1` 为图片提供长边不超过 1600 像素、经过方向校正且移除元数据的首帧 PNG。非图片请求预览返回 415，非所属账号返回 404。响应使用 `no-store` 和 `nosniff`。删除未发送的附件用 `DELETE /api/files/attachments/{id}`。

`skill=ocr` 可关联表中所有图片格式或 PDF，逐字抄录图片第 1 帧或指定 PDF 页。PDF 默认第 1 页，正文可指定「第 2 页」或 `page 2`。OCR 和眼底分析按附件记录处理步骤，OCR 按页缓存，已完成步骤随同一轮重试或恢复复用。内部视觉结果缓存随会话删除，已保存的聊天正文和附件清单随会话导出。

眼底分析技能须关联一张单帧 JPEG 或 PNG。兼容入口为 `fundus`，专项入口为 `fundus_vascular`、`fundus_optic_disc`、`fundus_macular`、`fundus_myopia` 和 `fundus_peripheral`。放行后只登记所选技能范围内符合视野要求的任务。通用入口与眼底血管专项中的糖网任务共用黄斑和视盘视野要求。成功评分的项目在同一条最终回复中展示原始分数、评分说明和阈值状态。Agent 逐字输出核准文案，保留数字、标点、换行与 Markdown 标记。技能校验账号和会话归属，Agent 经 NDJSON 返回结果。[技能工具字段](眼底分析/接口文档.md#聊天附件与-agent-工具) · [专项范围及患者结果字段](眼底分析/第二层模型检查.md#接口与结果)

## 5. 聊天列表操作（已实现）

适用于[问询历史](#24-问询历史)的 `items`。

| 列表操作 | 请求方式与路径 | 实现状态 |
| --- | --- | --- |
| 删除 | [`DELETE /api/patient/sessions/{session_id}`](#211-删除问询及资料) | 已实现 |
| 重命名 | [`PATCH /api/patient/sessions/{session_id}`](#52-重命名问询) | 已实现 |

### 5.1 列表删除

从单条问询的列表操作发起删除。确认后调用[现有删除接口](#211-删除问询及资料)，成功后移除该条记录。删除正在查看的问询时回到新建对话，删除其他问询时保留当前对话。取消确认时不发送请求。失败时显示错误，收到 404 时重新读取问询历史以同步列表。

### 5.2 重命名问询

修改一条问询的显示标题，返回服务端保存的标题。标题同时用于问询历史和当前聊天页。重命名保留会话活动时间 `updated_at`、消息、评估快照与已保存的摘要快照。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| PATCH | `/api/patient/sessions/{session_id}` | 所属账号的 `Authorization: Bearer TOKEN` | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| `session_id` | path | string | 是 | 问询列表中该条记录的 ID |
| `title` | body | string | 是 | 新标题，去掉首尾空白后为 1 至 60 个字符 |

**请求示例**

```bash
curl -X PATCH http://127.0.0.1:8000/api/patient/sessions/s1 \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"title":"复查前的问询"}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `session_id` | string | 已重命名的问询 ID |
| `title` | string | 服务端实际保存的标题 |

**响应示例**

```json
{"session_id":"s1","title":"复查前的问询"}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 问询不存在、已删除，或不属于当前已登录账号。未登录返回 401。 |
| 422 | `title` 缺失、类型错误，或去掉首尾空白后长度超出 1 至 60 字符 |

```json
{"detail":"记录不存在"}
```

```json
{"detail":[{"type":"missing","loc":["body","title"],"msg":"Field required","input":{}}]}
```

保存成功后，列表和当前对话标题采用响应里的 `title`。失败时保留原显示标题，并允许用户修改后重试。

## 6. 问询置顶与归档

置顶控制普通对话列表的排序，归档将问询移入「设置与隐私 → 已归档对话」。两种操作都以原 `session_id` 保存状态，原会话的消息、附件、评估快照、提醒和已保存的就医摘要继续随会话保存，活动时间 `updated_at` 保留。

| 功能 | 请求方式与路径 | 鉴权 |
| --- | --- | --- |
| 查询归档列表 | [`GET /api/patient/sessions?archived=true`](#61-查询列表) | 当前账号 Bearer |
| 置顶或取消置顶 | [`PATCH /api/patient/sessions/{session_id}/pin`](#62-置顶和取消置顶) | 所属账号 Bearer |
| 归档或恢复 | [`PATCH /api/patient/sessions/{session_id}/archive`](#63-归档和恢复) | 所属账号 Bearer |
| 查看归档内容 | [`GET /api/patient/sessions/{session_id}`](#25-查看问询详情) | 所属账号 Bearer |

`pinned_at` 和 `archived_at` 是服务端生成的 ISO 8601 时间。`null` 分别表示未置顶和未归档。既有会话初始两项均为 `null`。会话状态随账号保存。旧访客记录仍按现有保留周期清理。

### 6.1 查询列表

扩展[问询历史](#24-问询历史)。普通列表先按 `pinned_at` 从新到旧排列置顶项，再按 `updated_at` 从新到旧排列其余项。访客的普通列表沿用 50 条上限。归档列表返回当前凭据下仍保存的全部归档记录，按 `archived_at` 从新到旧排列。

| 请求方式 | 请求路径 | 鉴权 | 成功状态 |
| --- | --- | --- | --- |
| GET | `/api/patient/sessions` | 当前账号 Bearer | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| `archived` | query | boolean | 否 | `false` 或省略时返回普通问询。`true` 时返回当前身份的归档问询 |

**请求示例**

```bash
curl 'http://127.0.0.1:8000/api/patient/sessions?archived=true' \
  -H "Authorization: Bearer TOKEN"
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `items` | array | 所选列表的问询。每项新增 `pinned_at` 和 `archived_at`，两项均为 `string / null`。其余会话字段沿用现有结构 |
| `rules_version` | string | 规则集版本 |

**响应示例**

```json
{
  "items": [{
    "session_id": "s1",
    "title": "复查前的问询",
    "updated_at": "2026-11-28T08:30:00+00:00",
    "pinned_at": null,
    "archived_at": "2026-11-29T01:00:00+00:00"
  }],
  "rules_version": "2026-11-27"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 401 | 没有有效的账号令牌 |
| 422 | `archived` 的值无效 |

```json
{"detail":"未登录"}
```

### 6.2 置顶和取消置顶

将普通问询移到聊天列表顶部，或恢复其按活动时间排列的位置。重复提交相同状态时返回现有状态和时间。

| 请求方式 | 请求路径 | 鉴权 | 成功状态 |
| --- | --- | --- | --- |
| PATCH | `/api/patient/sessions/{session_id}/pin` | 所属账号 Bearer | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| `session_id` | path | string | 是 | 问询 ID |
| `pinned` | body | boolean | 是 | `true` 置顶，`false` 取消置顶，使用 JSON 布尔值 |

**请求示例**

```bash
curl -X PATCH http://127.0.0.1:8000/api/patient/sessions/s1/pin \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"pinned":true}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `session_id` | string | 当前问询 ID |
| `pinned_at` | string / null | 置顶时间。取消置顶时为 `null` |

**响应示例**

```json
{"session_id":"s1","pinned_at":"2026-11-29T00:50:00+00:00"}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 问询不存在或不属于当前账号 |
| 409 | 对已归档的问询提交 `pinned: true`，须先恢复 |
| 422 | `pinned` 缺失或类型无效 |

```json
{"detail":"请先恢复归档对话"}
```

### 6.3 归档和恢复

归档时同一事务写入 `archived_at` 并清除置顶。恢复时清除 `archived_at`，问询回到普通列表，按原活动时间排序。重复提交相同归档状态时返回现有状态和时间。

| 请求方式 | 请求路径 | 鉴权 | 成功状态 |
| --- | --- | --- | --- |
| PATCH | `/api/patient/sessions/{session_id}/archive` | 所属账号 Bearer | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| `session_id` | path | string | 是 | 问询 ID |
| `archived` | body | boolean | 是 | `true` 归档，`false` 恢复，使用 JSON 布尔值 |

**请求示例**

```bash
curl -X PATCH http://127.0.0.1:8000/api/patient/sessions/s1/archive \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"archived":true}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `session_id` | string | 当前问询 ID |
| `archived_at` | string / null | 归档时间。恢复后为 `null` |
| `pinned_at` | string / null | 操作后的置顶时间。进入归档时为 `null` |

**响应示例**

```json
{"session_id":"s1","archived_at":"2026-11-29T01:00:00+00:00","pinned_at":null}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 问询不存在或不属于当前账号 |
| 422 | `archived` 缺失或类型无效 |

```json
{"detail":"记录不存在"}
```

### 6.4 设置中的已归档对话

- 普通对话列表在单条问询的「⋯」中提供置顶、取消置顶和归档。操作成功后按服务端状态更新列表。归档当前对话时回到新建对话，归档其他对话时保留当前对话和草稿。
- 「设置与隐私 → 已归档对话」显示标题和归档时间。打开一条记录时复用[问询详情](#25-查看问询详情)只读展示已保存的聊天和关联资料，并保留原有 AI 生成标识。问询详情的 `session` 使用与列表一致的状态字段。
- 可从设置恢复问询，成功后该条记录回到普通列表。也可确认后用[现有删除接口](#211-删除问询及资料)永久删除该条归档问询及关联记录。
- 账号的问询计数、[JSON 导出](#212-导出账号记录)和「清空问询历史」均覆盖普通和已归档记录。清空操作在确认前统计两类记录，确认文案明确包含归档记录。

## 7. 聊天历史与回复控制

以下对象接口沿用会话归属校验。集合查询缺凭据返回 401。示例中 `S` 为会话路径，例如 `http://127.0.0.1:8000/api/patient/sessions/s1`，`AUTH` 为对应的鉴权请求头。

#### 7.2.1 标题搜索、日期与状态筛选、历史正文搜索

从普通列表或「已归档对话」搜索标题，清空关键词后恢复原列表。 按活动日期查看记录，筛选置顶、普通或归档。 选择普通、归档或全部范围，搜索文字，查看结果片段并打开匹配的对话。

读取 §6.1 普通或归档列表，标题匹配和时间范围与 §7.2.1 搜索一致。日期选择器将本地起止日期转换为带时区的起点和次日零时上界。

页面标明搜索范围。清空条件恢复原排序。整库检索使用 §7.2.1。

`POST /api/patient/sessions/search` 返回 200。范围覆盖本身份仍保留的患者问询，按 `updated_at`、`session_id` 双降序，每个会话只出现一次。普通菜单的「普通」筛选组合为 `scope=active,pinned=false`。

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| query | body | string | 否 | 去首尾空白后最多 100 字符。空值只执行筛选 |
| field | body | string | 否 | title（默认）或 body。正文仅匹配已保存的患者和助手消息 text，以字面子串匹配，忽略英文大小写 |
| scope | body | string | 否 | active（默认）、archived 或 all |
| from / until | body | string | 否 | 分别为活动时间的含起点、不含终点。仅传一个表示开区间另一端无限制 |
| pinned | body | boolean | 否 | 省略表示不限 |
| tag | body | string | 否 | 单一标签精确匹配，格式见 §7.2.2 |
| limit / cursor | body | integer / string | 否 | limit 默认 30，范围 1–100。cursor 使用上一页返回值 |

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| items | array | 每项含 §6.1 的 session_id、title、updated_at、pinned_at、archived_at，以及 tags 和 snippet |
| items[].tags | array | 标签字符串列表 |
| items[].snippet | string / null | 正文命中时取最近一条匹配消息中含命中词的纯文本片段，最多 120 字符。其他情况为 null |
| next_cursor | string / null | 下一页 |

```bash
curl "$P/search" -H "$AUTH" -H 'Content-Type: application/json' -d '{"query":"复查","field":"body","scope":"all"}'
```

```json
{
  "items": [
    {
      "session_id": "s1",
      "title": "周末问询",
      "updated_at": "2026-11-28T08:30:00Z",
      "pinned_at": null,
      "archived_at": null,
      "tags": [
        "复查准备"
      ],
      "snippet": "想整理复查资料"
    }
  ],
  "next_cursor": null
}
```

空结果返回 200 和空数组。401 缺凭据，422 枚举、日期、游标或长度无效。正文、搜索词和标签不写入访问日志或分析事件。打开结果读取整段问询。

#### 7.2.2 对话标签

自己添加「复查准备」「读检查单」等标签，按标签查看。

`PUT /api/patient/sessions/{session_id}/tags` 返回 200。§6.1 的列表项和 §2.5 的 `session` 同步返回 `tags`。

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| tags | body | array | 是 | 最多 10 个字符串，每项去首尾空白后 1 至 20 字符。精确去重，保留首次输入顺序。空数组清空 |

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| session_id | string | 目标问询 |
| tags | array | 保存后的完整列表 |

```bash
curl -X PUT "$S/tags" -H "$AUTH" -H 'Content-Type: application/json' -d '{"tags":["复查准备"]}'
```

```json
{
  "session_id": "s1",
  "tags": [
    "复查准备"
  ]
}
```

404 会话不可见，409 会话已归档，422 字段不合法。同一会话并发修改以最后一次成功提交的完整列表为准。

#### 7.3.1 长对话分段加载

打开长对话时先看最新一段，向上加载较早消息，保持当前阅读位置。

`GET /api/patient/sessions/{session_id}/messages` 返回 200。传 `limit` 或 `cursor` 启用分页。第一页取最新一段，游标向更早消息移动。每页内部按消息 `sequence` 升序。无分页参数保留 §3.3 的全量响应。

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| limit | query | integer | 否 | 每页 1–100 条 |
| cursor | query | string | 否 | 上一页 next_cursor |

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| items | array | §3.3 消息对象，包含适用的 §7.4.1 轮次状态和下述消息标记 |
| next_cursor | string / null | 仅分页模式返回；用于加载上一段 |

```bash
curl "$S/messages?limit=30" -H "$AUTH"
```

```json
{
  "items": [],
  "next_cursor": null
}
```

404 会话不可见，422 非法游标或数量。向上加载按消息 id 去重并保持原可见消息的位置。刷新当前轮次须重新读最新页。

#### 7.3.2 复制、引用与更正消息

复制需要的消息，或在同一对话中带着引用继续问。 在已发消息旁补充「刚才写错了」并填写新描述，聊天中显示更正来源。

读取 §3.3 消息的 text、role、ai_generated；由用户点击复制。

助手消息携带「AI 生成」，患者原话保持原样。剪贴板权限失败时提供手动选取文字。

`POST /api/patient/sessions/{session_id}/messages` 沿用 §3.2 的 200 JSON 或 NDJSON。以下是新增字段。引用用于展示上下文，更正作为新的患者输入重新评估。

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| quote_message_id | body | string | 否 | 本会话内已保存消息的 id |
| corrects_message_id | body | string | 否 | 本会话内原患者消息的 id。须填写非空 text；只允许更正自己的描述 |
| text / client_message_id | body | string | 是 | 本功能传新的患者文字与本轮幂等键，格式、长度同 §3.2 |

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| user_message | object | §3.2 标准患者消息，新增 quote_message_id、corrects_message_id（string / null） |
| 其余响应字段 | object | 沿用 §3.2；历史 items 和导出中的每条消息亦保留这两个可空引用 |

```bash
curl "$S/messages" -H "$AUTH" -H 'Content-Type: application/json' -d '{"client_message_id":"turn2","text":"刚才写错了，是左眼。","corrects_message_id":"m1"}'
```

```json
{
  "id": "m3",
  "role": "user",
  "text": "刚才写错了，是左眼。",
  "quote_message_id": null,
  "corrects_message_id": "m1"
}
```

上例 JSON 是响应中的 `user_message` 字段节选；完整响应外层见 §3.2。引用与更正至多使用一个。404 引用不存在或跨会话，422 多种引用并用、目标角色不符或缺文字，409 幂等键内容冲突或已归档。其余业务错误同 §3.2。幂等比较包含新增字段。引用文字不作为本轮新事实；更正保留原文、原决定及卡片，冲突眼别分别记录。

#### 7.3.3 收藏关键消息

标记要回看的报告原文、回复或建议，在同一对话的收藏列表中查看。

##### 设置消息收藏

`PUT /api/patient/sessions/{session_id}/messages/{message_id}/bookmark` 返回 200。

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| bookmarked | body | boolean | 是 | true 收藏，false 取消 |

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| message_id | string | 已保存消息的 id |
| bookmarked | boolean | 当前收藏状态 |

```bash
curl -X PUT "$S/messages/m2/bookmark" -H "$AUTH" -H 'Content-Type: application/json' -d '{"bookmarked":true}'
```

```json
{
  "message_id": "m2",
  "bookmarked": true
}
```

404 消息不可见，409 会话已归档，422 缺少 JSON 布尔值。§3.3 的消息项增加布尔字段 `bookmarked`。

##### 读取本会话收藏

`GET /api/patient/sessions/{session_id}/bookmarks` 返回 200，按原会话 sequence 升序分页。

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| limit | query | integer | 否 | 每页 1–100 条 |
| cursor | query | string | 否 | 向后读取 |

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| items | array | 已收藏的 §3.3 消息对象，可直接展示正文及 AI 标识 |
| next_cursor | string / null | 更多收藏 |

```bash
curl "$S/bookmarks?limit=30" -H "$AUTH"
```

```json
{
  "items": [],
  "next_cursor": null
}
```

404 会话不可见，422 无效分页参数。取消收藏后重新读取列表即移除该项。

#### 7.3.7 回复反馈

标记回复是否有帮助，或指出「文字难懂」「抄录有误」等问题。

`PUT /api/patient/sessions/{session_id}/messages/{message_id}/feedback` 返回 200。只接受已完成的助手回复。

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| category | body | string / null | 是 | helpful（有帮助）、unhelpful（无帮助）、unclear（文字难懂）、transcription_error（抄录有误），null 撤回 |

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| message_id | string | 助手消息 id |
| category | string / null | 最新反馈，§3.3 对应消息以 feedback_category 返回 |

```bash
curl -X PUT "$S/messages/m2/feedback" -H "$AUTH" -H 'Content-Type: application/json' -d '{"category":"unclear"}'
```

```json
{
  "message_id": "m2",
  "category": "unclear"
}
```

404 消息不可见，409 已归档或回复未完成，422 目标是患者消息、类别无效或含自由文本。反馈不触发规则评估；需要更正患者描述时另发更正消息。

#### 7.4.1 中断模型回复

模型生成或复核时点「停止回复」。确认停止后可继续发送消息。

停止指定会话中的一轮回复。服务端通知运行线程，线程在检查点（每段正文、每次工具调用、每个技能步骤之前）看到信号就退出，并关闭底层模型流。该轮落为 `cancelled`，已完成的步骤保留，已写出的正文存入 run 的 `partial_text`，用同一 `client_message_id` 加 `resume=true` 可从断点续跑。

| 请求方式 | 请求路径 | 鉴权 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions/{session_id}/messages/{client_message_id}/cancel` | 所属账号 Bearer | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| `session_id` | path | string | 是 | 当前问询 ID |
| `client_message_id` | path | string | 是 | [提交消息](#32-提交对话消息)时传入的本轮标识 |

请求使用路径参数，无请求体。

**请求示例**

```bash
curl -X POST http://127.0.0.1:8000/api/patient/sessions/s1/messages/turn1/cancel \
  -H "Authorization: Bearer TOKEN"
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `session_id` | string | 当前问询 ID |
| `client_message_id` | string | 本轮标识 |
| `status` | string | `cancelling` 已通知运行线程，随后原消息流以 `cancelled` 事件结束；`cancelled` 已停止（含本进程已无运行线程的遗留轮次）；`completed` 回复已在停止前保存；`failed` 本轮先前已失败 |
| `cancelled` | boolean | `status` 为 `cancelling` 或 `cancelled` 时为 `true` |

**响应示例**

```json
{"session_id":"s1","client_message_id":"turn1","status":"cancelled"}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 会话或该轮标识不存在，或当前账号没有访问权限 |
| 409 | 会话已归档 |

```json
{"detail":"记录不存在"}
```

**流式事件与状态恢复**

- 消息流的 `start` 事件带 `session_id` 与 `client_message_id`，前端据此显示「停止生成」，提交后显示「正在停止」。停止成功时消息流以 `cancelled` 事件结束（`text` 为已写出的正文），不发 `done`，也不保存回复。
- 续跑：带 `resume=true` 重发同一 `client_message_id`。服务端从 run 快照取回原请求，已完成的技能步骤直接复用，工具步骤列入 `do_not_repeat`；先把 `partial_text` 原样作为 `delta` 重发一遍，再让模型从断点接着写，所以 `delta` 拼接仍等于保存的正文。输入与快照不一致时返回 409，需改用新 ID。
- 停止与完成以服务端原子提交的终态为准：模型已写完但停止先到时，该轮仍按 `cancelled` 处理，完整正文留作断点。重复停止返回已确定的终态。会话详情的 `pending` 也列出 `cancelled` 的 run（`stale` 为 `true`），刷新后可继续。
- 停止请求被接受后遇到模型超时，仍以 `cancelled` 结束并保存已写正文。一次续跑失败会发送 `error`，并保留上次的断点和继续入口。
- 状态为 `generating` 或 `cancelling`，终态为 `cancelled`、`completed` 或 `failed`；`cancelled` 的轮次可用同 ID 续跑。
- 包括紧急情况在内的聊天回复均走在线 Agent。浏览器切换对话或网络断开后，由消息状态反映服务端结果。「停止回复」只作用于请求指定的会话和轮次。

#### 7.6.2 导出单次问询

`GET /api/patient/sessions/{session_id}/export` 返回 200 和 `application/json`，支持普通及归档问询。无请求字段。服务端读取同一时点的已保存数据，使用 `Cache-Control: no-store`。对象不可见返回 404。已保存的资料处理和眼底分析进展位于 `session.messages[*].meta.analysis_progress`。

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| schema_version | integer | 当前版本为 1 |
| exported_at | string | 导出时间 |
| ai_generated | boolean | 固定为 `true` |
| session | object | 版本 1 的问询记录容器 |
| session.session | object | §2.5 的患者可见会话信息，含标签、置顶和归档时间 |
| session.messages | array | 按 sequence 升序的已保存消息，含引用、轮次状态、收藏与反馈 |
| session.reminders | array | 本会话提醒 |
| session.summary | object / null | 最新的已保存摘要 |
| session.summaries | array | 全部已保存摘要版本，每项含 summary_id、created_at、payload |
| session.attachments | array | 本会话附件清单，含 ID、文件名、大小、页数、类别和媒体类型。原件使用附件接口取回 |
| disclosure | string | AI 身份与用途说明 |

```bash
curl "$S/export" -H "$AUTH" -o session-s1.json
```

空白问询示例：

```json
{"schema_version":1,"exported_at":"2026-11-29T08:00:00Z","ai_generated":true,"session":{"session":{"session_id":"s1","title":"新的眼部问询","tags":[],"pinned_at":null,"archived_at":null},"messages":[],"reminders":[],"summary":null,"summaries":[],"attachments":[]},"disclosure":"AI 生成，仅供健康信息与就医准备。"}
```

仅输出患者可见字段。凭据、模型内部请求和未提交的回复片段均排除。账号全量导出 `GET /api/patient/export` 把同结构的记录放在 `sessions` 数组中，涵盖普通及已归档问询，同样设置 `Cache-Control: no-store`。
