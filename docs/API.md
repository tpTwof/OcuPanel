# OcuPanel 项目接口

示例使用 Git Bash 和本地服务 http://127.0.0.1:8000。调用时将 TOKEN 和示例 ID 替换为实际值。登录请求使用 Authorization: Bearer <token>，匿名会话通过 X-Patient-Key 请求头认领。成功响应中的较大对象仅展示部分字段。当前业务错误使用 HTTP 状态码和 detail 字段，422 的 detail 为校验错误数组。运行服务后可访问 /docs 查看已注册接口。

**全站鉴权总则**：账号是可选能力，不是门槛——任何页面都不设登录门槛，不登录也能问诊、看急症指引、填写并本机保存就诊准备单、用成长册的虚构样例；登录只用于跨设备查看与长期保存。**401 与 404 分工**：401 是「我不知道你是谁」，只用于缺凭据或凭据失效的动作级判断，提示用户去登录；404 是「这个东西对你不存在」，用于对象级归属校验，把「不是你的」与「根本没有」合并成同一句文案，避免用状态码差异枚举他人资料。患者对话与急症走可选登录（`optional_user`），**登录失效也不会中断急症路径**。登录页是全站唯一的前端路由 `/login`（不是后端接口），成功后按 `?next=` 回到来源页，`next` 只接受站内白名单路径。完整矩阵见[账号与登录接口](业务拓展/账号与登录接口.md)。

[账号与登录接口](业务拓展/账号与登录接口.md)约定五个账号端点、全站鉴权矩阵、`next` 回跳规则与未登录可用性的验收条款，是全站账号口径的唯一来源。[就诊准备单接口](业务拓展/就诊准备单接口.md)说明本机保存、旧版迁移及 `/api/visit-prep/sheets` 账号接口。[儿童视力规划接口](业务拓展/儿童视力规划接口.md)约定随访计划的创建、激活、完成与提醒接口（后端已实现，默认关闭），机器可读契约见 [OpenAPI](业务拓展/儿童视力规划.openapi.yaml)。

## 儿童视力成长册

以下路径以 `/api/eye-records` 开头。除 `/availability` 外，一律使用监护人账号。直接访问不存在或不归属当前账号的对象返回 404，匿名密钥没有访问权限。未登录时 `GET /children` 与 `POST /children` 返回 401「未登录」，其余对象级端点返回 404「成长册不存在」；两者为何不同见[账号与登录接口](业务拓展/账号与登录接口.md)的「4. 鉴权矩阵」。

| 方法与路径 | 请求与响应 |
| --- | --- |
| `GET /availability` | 公开返回 `collection_enabled` |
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

账号是**可选能力**，不是使用门槛：不登录也能问诊、看急症指引、用就诊准备单与成长册的虚构样例。登录只用于「跨设备查看与长期保存」。

| 方法 | 路径 | 是否需要登录 | 一句话说明 |
| --- | --- | --- | --- |
| POST | `/api/account/register` | 否 | 注册并直接返回令牌（注册即登录） |
| POST | `/api/account/login` | 否 | 用户名密码换令牌，7 天有效 |
| PATCH | `/api/account/me` | 是 | 修改当前账号的昵称或头像 |
| POST | `/api/account/password` | 是 | 验证当前密码，改密后吊销该账号的其他令牌 |
| POST | `/api/account/logout` | 是，Bearer | 吊销当前令牌；令牌已过期也返回 200 |
| GET | `/api/account/me` | 是，Bearer | 当前账号与平台模型配置状态 |
| GET | `/api/account/usage` | 是，Bearer | 账号问询计数与最近一次时间 |

这五个接口的请求/响应字段、两种 401 文案、`next` 回跳规则、全站鉴权矩阵与前端状态约定，全部见[账号与登录接口](业务拓展/账号与登录接口.md)。

**为什么不在这里写细节**：同一套账号契约原先散落在四处（本章、[成长册鉴权段](业务拓展/儿童视力成长册接口.md)、[就诊准备单](业务拓展/就诊准备单接口.md)、[儿童视力规划](业务拓展/儿童视力规划接口.md)），改一处必漏三处。此后账号端点只在[账号与登录接口](业务拓展/账号与登录接口.md)维护，本表只作导航。

## 2. 患者接口（已实现）

### 2.1 获取急症指引

获取首页急症清单和行动说明，匿名用户也可访问。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| GET | `/api/patient/safety` | 否 | 200 |

**请求字段**

无路径参数和请求体。

**请求示例**

```bash
curl -X GET http://127.0.0.1:8000/api/patient/safety
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| guide | array | 静态急症清单 |
| rules_version | string | 规则集版本 |
| limits | array | 使用范围说明 |
| disclosure | string | AI 身份与用途说明 |
| escalation_note | string | 升级指引 |

**响应示例**

```json
{
  "guide": [
    {
      "flag": "curtain"
    }
  ],
  "rules_version": "2026-11-27",
  "limits": [],
  "disclosure": "AI 生成",
  "escalation_note": "就医指引"
}
```

**错误响应**

公开只读接口，无专属业务错误。

### 2.2 读取规则清单

查看已发布的分级规则、适用条件与版本。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| GET | `/api/patient/rules` | 否 | 200 |

**请求字段**

无路径参数和请求体。

**请求示例**

```bash
curl -X GET http://127.0.0.1:8000/api/patient/rules
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| version | string | 发布版本 |
| rules | array | 已发布规则与适用条件 |

**响应示例**

```json
{
  "version": "2026-11-27",
  "rules": [
    {
      "rule_id": "ocu-em-001"
    }
  ]
}
```

**错误响应**

公开只读接口，无专属业务错误。

### 2.3 开始问询

就一个眼部问题建立会话并返回初次评估。症状文字、追问答案、急症选项和诊单文字至少提供一项。匿名首次请求可省略 guest_key，之后用返回的密钥访问本次记录。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/intake` | 否 | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| text | body | string | 条件 | 本轮症状、回答或问题，最多 4000 字符，超长返回 422 |
| answers | body | object | 条件 | 以问题 key 为键，值为 yes、no 或 unknown |
| flags | body | string[] | 条件 | 急症选项，取 /safety 清单中的 flag |
| material_text | body | string | 条件 | 检查单原文。现有 intake 最多保留 4000 字符 |
| guest_key | body | string | 否 | 匿名认领密钥，当前 intake 最长 128 字符 |

**请求示例**

```bash
curl -X POST http://127.0.0.1:8000/api/patient/intake \
  -H "Content-Type: application/json" \
  -d '{"text":"左眼今天开始痛"}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| session | object | 当前患者会话，session_id 标识窗口 |
| decision | object | 本轮规则判断与依据 |
| card | object | 本轮行动卡，拟建消息接口允许为空 |
| questions | array | 待回答的问题 |
| facts | array | 带来源的事实 |
| degraded | boolean | 解释是否降级 |
| disclosure | string | AI 身份与用途说明 |
| guest_key | string / null | 匿名认领密钥，登录时为 null |

**响应示例**

```json
{
  "session": {
    "session_id": "s1"
  },
  "decision": {
    "level": "undetermined"
  },
  "card": {
    "version": 1,
    "level": "undetermined"
  },
  "questions": [],
  "facts": [],
  "degraded": false,
  "disclosure": "AI 生成",
  "guest_key": "示例匿名密钥"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 400 | 未提供有效输入 |
| 422 | 请求字段校验失败 |

```json
{"detail":"请先描述症状，或选择急症选项"}
```

### 2.4 问询历史

列出当前账号的患者问询，或当前匿名密钥可访问的患者问询。

聊天列表使用 `items[].session_id` 定位当前问询，使用 `items[].title` 显示标题。列表内删除和重命名见[聊天列表操作](#5-聊天列表操作已实现)。置顶、归档和设置中的归档入口见[置顶与归档](#6-问询置顶与归档)。搜索、分页与取消回复见[聊天历史与回复控制](#7-聊天历史与回复控制)。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| GET | `/api/patient/sessions` | Bearer 或 X-Patient-Key | 200 |

**请求字段**

无路径参数和请求体。

**请求示例**

```bash
curl -X GET http://127.0.0.1:8000/api/patient/sessions \
  -H "Authorization: Bearer TOKEN"
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| items | array | 当前记录列表 |
| rules_version | string | 规则集版本 |

**响应示例**

```json
{
  "items": [],
  "rules_version": "2026-11-27"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 401 | 登录令牌缺失或失效 |

```json
{"detail":"未登录"}
```

### 2.5 查看问询详情

恢复指定会话的事实、历史卡片、诊单与提醒。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| GET | `/api/patient/sessions/{session_id}` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |

**请求示例**

```bash
curl -X GET http://127.0.0.1:8000/api/patient/sessions/s1 \
  -H "Authorization: Bearer TOKEN"
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| session | object | 当前患者会话，session_id 标识窗口 |
| facts | array | 带来源的事实 |
| cards | array | 历史卡片版本 |
| latest_card | object / null | 最新卡片，可为空 |
| materials | array | 本会话资料 |
| reminders | array | 本会话提醒 |
| summary | object / null | 就医摘要快照 |
| transcript | array | 当前可读取的对话记录 |
| disclosure | string | AI 身份与用途说明 |
| limits | array | 使用范围说明 |

**响应示例**

```json
{
  "session": {
    "session_id": "s1"
  },
  "facts": [],
  "cards": [],
  "latest_card": null,
  "materials": [],
  "reminders": [],
  "summary": null,
  "transcript": [],
  "disclosure": "AI 生成",
  "limits": []
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在或归属不符 |

```json
{"detail":"记录不存在"}
```

### 2.6 回答追问

提交患者对追问的回答并更新评估。补充文字和结构化回答至少填写一项。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions/{session_id}/answers` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |
| text | body | string | 条件 | 本轮症状、回答或问题。现有接口去除首尾空白并截取前 4000 字 |
| answers | body | object | 条件 | 以问题 key 为键，值为 yes、no 或 unknown |

**请求示例**

```bash
curl -X POST http://127.0.0.1:8000/api/patient/sessions/s1/answers \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"answers":{"vision_loss":"unknown"}}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| session | object | 当前患者会话，session_id 标识窗口 |
| decision | object | 本轮规则判断与依据 |
| card | object | 本轮行动卡，拟建消息接口允许为空 |
| questions | array | 待回答的问题 |
| facts | array | 带来源的事实 |
| degraded | boolean | 解释是否降级 |
| disclosure | string | AI 身份与用途说明 |

**响应示例**

```json
{
  "session": {
    "session_id": "s1"
  },
  "decision": {
    "level": "undetermined"
  },
  "card": {
    "version": 1,
    "level": "undetermined"
  },
  "questions": [],
  "facts": [],
  "degraded": false,
  "disclosure": "AI 生成"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在或归属不符 |
| 400 | 回答为空 |
| 422 | 请求字段校验失败 |

```json
{"detail":"记录不存在"}
```

### 2.7 症状变化后复评

在原会话中记录症状变化并生成新版行动卡。补充文字和结构化回答至少填写一项。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions/{session_id}/reassess` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |
| text | body | string | 条件 | 本轮症状、回答或问题。现有接口去除首尾空白并截取前 4000 字 |
| answers | body | object | 条件 | 以问题 key 为键，值为 yes、no 或 unknown |

**请求示例**

```bash
curl -X POST http://127.0.0.1:8000/api/patient/sessions/s1/reassess \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"text":"今天症状有变化"}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| session | object | 当前患者会话，session_id 标识窗口 |
| decision | object | 本轮规则判断与依据 |
| card | object | 本轮行动卡，拟建消息接口允许为空 |
| questions | array | 待回答的问题 |
| facts | array | 带来源的事实 |
| degraded | boolean | 解释是否降级 |
| disclosure | string | AI 身份与用途说明 |

**响应示例**

```json
{
  "session": {
    "session_id": "s1"
  },
  "decision": {
    "level": "undetermined"
  },
  "card": {
    "version": 1,
    "level": "undetermined"
  },
  "questions": [],
  "facts": [],
  "degraded": false,
  "disclosure": "AI 生成"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在或归属不符 |
| 400 | 补充内容为空 |
| 422 | 请求字段校验失败 |

```json
{"detail":"记录不存在"}
```

### 2.8 粘贴诊单文字

保存粘贴的诊单原文并逐行提取，返回可核对的信息与眼别冲突提示。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions/{session_id}/materials` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |
| text | body | string | 是 | 粘贴的非空报告原文，最多保留 4000 字符 |
| kind | body | string | 否 | 资料类别，默认 report_text |

**请求示例**

```bash
curl -X POST http://127.0.0.1:8000/api/patient/sessions/s1/materials \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"text":"左眼 眼压 18 mmHg"}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| session | object | 当前患者会话，session_id 标识窗口 |
| decision | object | 本轮规则判断与依据 |
| card | object | 本轮行动卡，拟建消息接口允许为空 |
| questions | array | 待回答的问题 |
| facts | array | 带来源的事实 |
| degraded | boolean | 解释是否降级 |
| disclosure | string | AI 身份与用途说明 |
| material | object | 保存的资料 |
| material_analysis | object | 原文提取及冲突结果 |

**响应示例**

```json
{
  "session": {
    "session_id": "s1"
  },
  "decision": {
    "level": "undetermined"
  },
  "card": {
    "version": 1,
    "level": "undetermined"
  },
  "questions": [],
  "facts": [],
  "degraded": false,
  "disclosure": "AI 生成",
  "material": {
    "material_id": "d1"
  },
  "material_analysis": {
    "conflict": false
  }
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在或归属不符 |
| 422 | 请求字段校验失败 |

```json
{"detail":"记录不存在"}
```

### 2.9 记录已有计划

记录患者明确输入的计划或原医嘱中的安排。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions/{session_id}/reminders` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |
| due_text | body | string | 是 | 原计划时间，最多保留 200 字符 |
| note | body | string | 否 | 备注，最多保留 1000 字符 |
| source_kind | body | string | 否 | original_order（默认）或 patient_plan |
| source_text | body | string | 条件 | 原医嘱模式可直接填写原文，最多保留 1000 字符 |
| material_id | body | string | 条件 | 引用本窗口已有原医嘱时，和 `material_line` 一并提交 |
| material_line | body | integer | 条件 | 引用的原文行号，从 1 开始 |

**请求示例**

```bash
curl -X POST http://127.0.0.1:8000/api/patient/sessions/s1/reminders \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"due_text":"下周三","source_kind":"patient_plan"}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| reminder | object | 保存的提醒 |
| note | string | 计划记录说明 |

**响应示例**

```json
{
  "reminder": {
    "due_text": "下周三"
  },
  "note": "平台已记录你设置的计划"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在或归属不符 |
| 400 | 缺原医嘱原文 |
| 409 | 涉及停换药、剂量调整，或手输原文、时间与引用行不符 |
| 422 | 请求字段校验失败 |

```json
{"detail":"记录不存在"}
```

### 2.10 生成就医摘要

根据本次会话生成就医摘要，同时保存可回看的快照。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions/{session_id}/summary` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |
| GET | `/api/patient/sessions/{session_id}/summary`（兼容） | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |
| advice_message_id | query | string | 否 | 本会话中已交付建议的助手消息 ID。指定时保存对应快照，多次请求复用同一份摘要 |

**请求示例**

```bash
curl -N -X POST 'http://127.0.0.1:8000/api/patient/sessions/s1/summary?advice_message_id=m2' \
  -H "Authorization: Bearer TOKEN" \
  -H "Accept: application/x-ndjson"
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| summary | object | 就医摘要快照 |
| summary_id | string | 摘要快照 ID |

请求 `application/x-ndjson` 时，依次发送 `start`、多个带 `data` 的 `summary` 事件和带 `summary_id` 的 `done` 事件。会话或建议消息归属不符时返回 HTTP 404。

**响应示例**

```json
{
  "summary": {
    "session_id": "s1",
    "ai_generated": true
  },
  "summary_id": "sum1"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在或归属不符 |

```json
{"detail":"记录不存在"}
```

### 2.11 删除问询及资料

删除指定问询及其消息、检查单资料、行动卡、提醒和已保存的就医摘要。操作不可恢复。聊天列表和当前对话的删除操作共用此接口。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| DELETE | `/api/patient/sessions/{session_id}` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |

**请求示例**

```bash
curl -X DELETE http://127.0.0.1:8000/api/patient/sessions/s1 \
  -H "Authorization: Bearer TOKEN"
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| ok | boolean | 操作是否成功 |

**响应示例**

```json
{
  "ok": true
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在、已删除，或凭据缺失、无效、归属不符 |

```json
{"detail":"记录不存在"}
```

### 2.12 导出账号记录

导出当前账号的患者问询记录。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| GET | `/api/patient/export` | 是，Bearer | 200 |

**请求字段**

无路径参数和请求体。

**请求示例**

```bash
curl -X GET http://127.0.0.1:8000/api/patient/export \
  -H "Authorization: Bearer TOKEN"
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| exported_at | string | 导出时间 |
| ai_generated | boolean | AI 生成标记 |
| sessions | array | 导出的问询记录 |
| disclosure | string | AI 身份与用途说明 |

**响应示例**

```json
{
  "exported_at": "2026-11-28T10:00:00",
  "ai_generated": true,
  "sessions": [],
  "disclosure": "AI 生成"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 401 | 登录令牌缺失或失效 |

```json
{"detail":"未登录"}
```

### 2.13 读取个人记录

`GET /api/patient/personal` 返回当前账号或匿名密钥已经保存的 `reminders` 和 `summaries`，按保存时间从新到旧排列。摘要对象含 `summary_id`、`payload` 与 `created_at`，只读取现有快照。请求需带 Bearer 或 `X-Patient-Key`，缺少凭据返回 401。

## 3. 连续对话接口（已实现）

### 3.1 创建空白会话

为新的眼部问题建立独立会话。前端可在首次提交消息或附件时创建，保存返回的 session_id。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions` | 否 | 201 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| guest_key | body | string | 否 | 匿名认领密钥，16 至 128 字符；省略时由服务生成 |
| title | body | string | 否 | 窗口标题，默认「新的眼部问询」，最多 60 字符 |

**请求示例**

```bash
curl -X POST http://127.0.0.1:8000/api/patient/sessions \
  -H "Content-Type: application/json" \
  -d '{}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| session | object | 当前患者会话，session_id 标识窗口 |
| guest_key | string / null | 匿名认领密钥，登录时为 null |

**响应示例**

```json
{
  "session": {
    "session_id": "s1"
  },
  "guest_key": "示例匿名密钥"
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 422 | 请求字段校验失败 |

```json
{"detail":[{"loc":["body"],"msg":"Field required","type":"missing"}]}
```

### 3.2 提交对话消息

在指定窗口提交症状、回答、行动卡追问、术语问题、诊单原文、抄录核对或眼压读数对照。至少一项有内容。重复提交同一 `client_message_id` 和内容时返回原结果，使用相同 ID 变更内容返回 409。追问和资料引用均须属于当前会话。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions/{session_id}/messages` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |
| client_message_id | body | string | 是 | 本会话内唯一 ID，1–128 字符，允许字母、数字、下划线和连字符 |
| text | body | string | 条件 | 本轮症状、回答或问题。去除首尾空白，最多 4000 字符，超长返回 422 |
| answers | body | object | 条件 | 以问题 key 为键，值为 yes、no 或 unknown |
| flags | body | string[] | 条件 | 从急症清单选择的确定性规则信号 |
| finish_assessment | body | boolean | 条件 | `true` 请求给出建议。发送「给出建议」等明确请求也会触发。已有眼部情况时，按本次会话规则评估交付建议正文或先补问一项 |
| material_text | body | string | 条件 | 检查单原文，最多 4000 字符，超长返回 422 |
| material_checks | body | object[] | 条件 | 资料行的核对记录，含 `material_id`、`line`、`status`。状态为 `correct`、`uncertain` 或 `corrected`；更正时提供单行 `corrected_text` |
| material_comparison | body | object | 条件 | 对照已核对的两份报告。含按日期排列的 `first`、`second`，两者由 `material_id` 和 `line` 定位，且 `confirmed_comparable` 必须为 true |
| reply_to | body | string | 否 | 本窗口中被回答的追问消息 ID |
| attachment_ids | body | string[] | 否 | 保留字段，只接受空数组 |

**请求示例**

```bash
curl -X POST http://127.0.0.1:8000/api/patient/sessions/s1/messages \
  -H "Authorization: Bearer TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"client_message_id":"turn1","text":"我眼睛痛"}'
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| session_id | string | 窗口 ID |
| user_message | object | 保存的患者消息 |
| assistant_message | object | 本轮 AI 回复。meta 内的 card_delivery 可为 pending、final 或 reference。待补问时 chat_question 为当前一题。`emergency_guidance` 是在普通聊天中直接给出的急症提示 |
| questions | array | 待回答的问题 |
| card | object | 规则评估快照。`final` 在回复中展示完整建议。`pending` 和 `reference` 展示普通聊天内容 |
| decision | object | 对应决定，含 ID、依据事实 ID、事件 ID 与规则版本 |
| messages | array | 提交后的当前会话消息快照 |
| degraded | boolean | 解释是否降级 |

**响应示例**

```json
{
  "session_id": "s1",
  "user_message": {
    "id": "m1",
    "role": "user",
    "text": "我眼睛痛"
  },
  "assistant_message": {
    "id": "m2",
    "role": "assistant",
    "kind": "question",
    "text": "先确认下面这些会影响下一步的信息。",
    "ai_generated": true
  },
  "questions": [{"key":"sudden","question":"现在的症状是突然出现的吗？"}],
  "card": {"card_id":"c1","version":1,"level":"undetermined","ai_generated":true},
  "degraded": false
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在或归属不符 |
| 400 | 没有输入、行号无效、回答与所引用追问不一致或资料读数不可比 |
| 409 | 同一消息 ID 被用于不同内容 |
| 503 | 本轮评估失败，已保留的行动卡可继续查看，同 ID 同内容可重试 |
| 422 | 请求字段校验失败 |

```json
{"detail":"记录不存在"}
```

发送 `Accept: application/x-ndjson` 可逐行接收 `start`、可选的 `progress`、带完整正文的 `delta`、带 `data` 的 `advice` 和带完整结果的 `done`。`progress.phase` 为 `generating` 或 `reviewing`，分别表示已收到首个模型片段和已开始核对回复。进度事件仅携带阶段，正文在审核、规则复核与保存完成后发送。`advice` 在交付完整建议时发送。急症和加急提示使用带 `immediate: true` 的 `delta`。会话和引用归属在开始传输前校验。开始后发生的业务错误通过 `error` 事件返回 `status` 与 `detail`。未指定流式响应时返回 JSON。

服务端停止模型回复的接口见[中断模型回复](#741-中断模型回复)。

### 3.3 恢复窗口消息

按提交顺序恢复窗口中的消息与最新行动卡。切换窗口时按 session_id 读取。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| GET | `/api/patient/sessions/{session_id}/messages` | 所属账号 Bearer 或匿名 X-Patient-Key | 200 |

**请求字段**

| 字段 | 位置 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- | --- |
| session_id | path | string | 是 | 本次问询 ID |

**请求示例**

```bash
curl -X GET http://127.0.0.1:8000/api/patient/sessions/s1/messages \
  -H "Authorization: Bearer TOKEN"
```

**响应字段**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| items | array | 当前记录列表 |
| latest_card | object / null | 最新卡片，可为空 |

**响应示例**

```json
{
  "items": [],
  "latest_card": null
}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 记录不存在或归属不符 |

```json
{"detail":"记录不存在"}
```

## 4. 文件与聊天附件

独立上传、识别与确认见[文件与附件接口](业务拓展/文件与附件接口.md)。聊天附件使用 `POST /api/patient/sessions/{session_id}/attachments`，以 multipart 重复字段 `files` 提交，成功返回 201。接口支持 PDF、DOCX、UTF-8 TXT、Markdown、CSV、JPEG 和 PNG，每次最多 10 个，合计不超过 25 MiB，单文件不超过 10 MiB，PDF 最多 30 页。上传后可在消息中传 `attachment_ids` 引用，附件内容不会自动写入问询。

## 5. 聊天列表操作（已实现）

适用于[问询历史](#24-问询历史)的 `items`。

| 列表操作 | 请求方式与路径 | 实现状态 |
| --- | --- | --- |
| 删除 | [`DELETE /api/patient/sessions/{session_id}`](#211-删除问询及资料) | 已实现 |
| 重命名 | [`PATCH /api/patient/sessions/{session_id}`](#52-重命名问询) | 已实现 |

### 5.1 列表删除

从单条问询的列表操作发起删除。确认后调用[现有删除接口](#211-删除问询及资料)，成功后移除该条记录。删除正在查看的问询时回到新建对话，删除其他问询时保留当前对话。取消确认时不发送请求。失败时显示错误，收到 404 时重新读取问询历史以同步列表。

### 5.2 重命名问询

修改一条问询的显示标题，返回服务端保存的标题。标题同时用于问询历史和当前聊天页。重命名保留会话活动时间 `updated_at`、消息、行动卡与已保存的摘要快照。

| 请求方式 | 请求路径 | 是否需要登录或凭据 | 成功状态 |
| --- | --- | --- | --- |
| PATCH | `/api/patient/sessions/{session_id}` | 所属账号的 `Authorization: Bearer TOKEN` 或对应匿名会话的 `X-Patient-Key` | 200 |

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
| 404 | 问询不存在、已删除，或凭据缺失、无效、归属不符。其他账号和其他匿名密钥统一返回同一错误 |
| 422 | `title` 缺失、类型错误，或去掉首尾空白后长度超出 1 至 60 字符 |

```json
{"detail":"记录不存在"}
```

```json
{"detail":[{"type":"missing","loc":["body","title"],"msg":"Field required","input":{}}]}
```

保存成功后，列表和当前对话标题采用响应里的 `title`。失败时保留原显示标题，并允许用户修改后重试。

## 6. 问询置顶与归档

置顶控制普通对话列表的排序，归档将问询移入「设置与隐私 → 已归档对话」。两种操作都以原 `session_id` 保存状态，原会话的消息、检查单资料、行动卡、提醒和已保存的就医摘要继续随会话保存，活动时间 `updated_at` 保留。

| 功能 | 请求方式与路径 | 鉴权 |
| --- | --- | --- |
| 查询归档列表 | [`GET /api/patient/sessions?archived=true`](#61-查询列表) | 当前账号 Bearer 或匿名 `X-Patient-Key` |
| 置顶或取消置顶 | [`PATCH /api/patient/sessions/{session_id}/pin`](#62-置顶和取消置顶) | 所属账号 Bearer 或对应匿名 `X-Patient-Key` |
| 归档或恢复 | [`PATCH /api/patient/sessions/{session_id}/archive`](#63-归档和恢复) | 所属账号 Bearer 或对应匿名 `X-Patient-Key` |
| 查看归档内容 | [`GET /api/patient/sessions/{session_id}`](#25-查看问询详情) | 所属账号 Bearer 或对应匿名 `X-Patient-Key` |

`pinned_at` 和 `archived_at` 是服务端生成的 ISO 8601 时间。`null` 分别表示未置顶和未归档。既有会话初始两项均为 `null`。账号会话的状态随账号保存，访客会话继续由本机的匿名密钥认领。访客记录仍按原活动时间和现有保留周期清理。

### 6.1 查询列表

扩展[问询历史](#24-问询历史)。普通列表先按 `pinned_at` 从新到旧排列置顶项，再按 `updated_at` 从新到旧排列其余项。访客的普通列表沿用 50 条上限。归档列表返回当前凭据下仍保存的全部归档记录，按 `archived_at` 从新到旧排列。

| 请求方式 | 请求路径 | 鉴权 | 成功状态 |
| --- | --- | --- | --- |
| GET | `/api/patient/sessions` | 当前账号 Bearer 或匿名 `X-Patient-Key` | 200 |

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
| 401 | 没有有效的账号令牌且缺少匿名密钥 |
| 422 | `archived` 的值无效 |

```json
{"detail":"未登录"}
```

### 6.2 置顶和取消置顶

将普通问询移到聊天列表顶部，或恢复其按活动时间排列的位置。重复提交相同状态时返回现有状态和时间。

| 请求方式 | 请求路径 | 鉴权 | 成功状态 |
| --- | --- | --- | --- |
| PATCH | `/api/patient/sessions/{session_id}/pin` | 所属账号 Bearer 或对应匿名 `X-Patient-Key` | 200 |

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
| 404 | 问询不存在或无法用当前凭据认领，跨账号和跨匿名密钥返回同一错误 |
| 409 | 对已归档的问询提交 `pinned: true`，须先恢复 |
| 422 | `pinned` 缺失或类型无效 |

```json
{"detail":"请先恢复归档对话"}
```

### 6.3 归档和恢复

归档时同一事务写入 `archived_at` 并清除置顶。恢复时清除 `archived_at`，问询回到普通列表，按原活动时间排序。重复提交相同归档状态时返回现有状态和时间。

| 请求方式 | 请求路径 | 鉴权 | 成功状态 |
| --- | --- | --- | --- |
| PATCH | `/api/patient/sessions/{session_id}/archive` | 所属账号 Bearer 或对应匿名 `X-Patient-Key` | 200 |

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
| 404 | 问询不存在或无法用当前凭据认领，跨账号和跨匿名密钥返回同一错误 |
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
| latest_card | object / null | 当前会话最新行动卡，独立于页边界 |
| next_cursor | string / null | 仅分页模式返回；用于加载上一段 |

```bash
curl "$S/messages?limit=30" -H "$AUTH"
```

```json
{
  "items": [],
  "latest_card": null,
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

上例 JSON 是响应中的 `user_message` 字段节选；完整响应外层见 §3.2。引用、更正与追问答复 `reply_to` 三者至多使用一个。404 引用不存在或跨会话，422 多种引用并用、目标角色不符或缺文字，409 幂等键内容冲突或已归档。其余业务错误同 §3.2。幂等比较包含新增字段。引用文字不作为本轮新事实；更正保留原文、原决定及卡片，冲突眼别分别记录。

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

停止指定会话中的一轮模型回复。当前消息流会在回复生成和校验完成后分段展示。新增的停止操作由服务端管理本轮模型请求，在开放停止前保存患者输入和本地规则评估，并把取消传给正在执行的 LLM 生成或复核调用。只在模型适配器支持终止在途调用时开放该操作。服务端模型任务退出后，返回该轮的最终状态。

| 请求方式 | 请求路径 | 鉴权 | 成功状态 |
| --- | --- | --- | --- |
| POST | `/api/patient/sessions/{session_id}/messages/{client_message_id}/cancel` | 所属账号 Bearer 或对应会话的匿名 `X-Patient-Key` | 200 |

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
| `status` | string | `cancelled` 已停止，`completed` 回复已在停止前保存，`failed` 本轮先前已失败 |

**响应示例**

```json
{"session_id":"s1","client_message_id":"turn1","status":"cancelled"}
```

**错误响应**

| HTTP 状态码 | 触发条件 |
| --- | --- |
| 404 | 会话或该轮标识不存在，或当前账号、匿名密钥无法认领 |
| 409 | 该轮仍在执行本地规则，尚未进入可停止的模型阶段 |
| 503 | 服务暂时无法确认模型调用已退出。客户端重新读取本轮状态 |

```json
{"detail":"记录不存在"}
```

**流式事件与状态恢复**

- 扩展消息流。进入可停止的模型阶段时发送 `model_start`，事件带 `client_message_id`，前端显示「停止回复」。提交停止后，按钮显示「正在停止」并等待服务端结果。停止成功时，原消息流以 `cancelled` 事件结束，`data` 与停止接口响应一致。回复已先保存时沿用 `done`，展示完整回复。
- 停止与完成以服务端原子提交的终态为准。重复停止返回已确定的终态。已停止的轮次保留患者输入、规则评估和「回复已停止」状态。服务端丢弃该轮未提交的模型内容及迟到的模型结果，读取历史时只展示已校验并提交的完整模型回复。
- [恢复窗口消息](#33-恢复窗口消息)为相关的患者消息返回 `client_message_id` 和 `reply_status`。进行中的状态为 `generating` 或 `cancelling`，终态为 `cancelled`、`completed` 或 `failed`。停止后，同 ID 同内容的再次提交返回 HTTP 409「本轮回复已停止」。用户可继续发送带新 ID 的消息。失败重试仍按原接口处理。
- 急症与加急提示、已发布的行动卡及本地规则处理继续正常交付。浏览器切换对话或网络断开后，由消息状态反映服务端结果。「停止回复」只作用于请求指定的会话和轮次。

#### 7.6.2 导出单次问询

`GET /api/patient/sessions/{session_id}/export` 返回 200 和 `application/json`，支持普通及归档问询。无请求字段。服务端读取同一时点的已保存数据，使用 `Cache-Control: no-store`。对象不可见返回 404。

| 响应字段 | 类型 | 说明 |
| --- | --- | --- |
| schema_version | integer | 当前版本为 1 |
| exported_at | string | 导出时间 |
| session | object | §2.5 的患者可见会话信息，含标签、置顶和归档时间 |
| facts / events / decisions / cards | array | §2.5 的事实、输入事件、对应决定和全部卡片版本 |
| messages | array | 按 sequence 升序的已保存消息，含引用、轮次状态、收藏与反馈 |
| materials / reminders | array | 本会话资料原文、核对记录及提醒，按原有 ID 保留关联 |
| summaries | array | 全部已保存摘要版本，每项含 summary_id、created_at、payload |
| attachments | array | 本会话已保存文书的 attachment_id 及 §4.2 的 status、pages、issues。原始二进制不嵌入 JSON |
| disclosure | string | AI 身份与用途说明 |

```bash
curl "$S/export" -H "$AUTH" -o session-s1.json
```

空白问询示例：

```json
{"schema_version":1,"exported_at":"2026-11-29T08:00:00Z","session":{"session_id":"s1","title":"新的眼部问询","tags":[],"pinned_at":null,"archived_at":null},"facts":[],"events":[],"decisions":[],"cards":[],"messages":[],"materials":[],"reminders":[],"summaries":[],"attachments":[],"disclosure":"AI 生成，仅供健康信息与就医准备。"}
```

仅输出患者可见字段。凭据及其散列、模型内部请求、未提交的回复片段均排除。账号全量导出继续使用 §2.12。
