# OcuPanel 项目结构

## 整改后的模块与数据归属

下表列出当前目录分工与独立验收的附件阶段。完整 HTTP 路径、输入和响应见 [项目接口](API.md)。

| 位置 | 状态 | 开发职责 |
| --- | --- | --- |
| `frontend/src/components/ProjectShell.jsx`、`routes.js` | 已实现 | 管理页面路由（含全站登录页 `/login` 与登录后的 `next` 回跳）。首页 `/` 打开 AI 医生，旧地址 `/ai-doctor` 回到首页。登录为可选能力，契约见[账号与登录接口](业务拓展/账号与登录接口.md) |
| `frontend/src/App.jsx`、`components/Sidebar.jsx` | 已实现 | 管理当前选中的 session_id。新建对话打开空白草稿，历史项恢复对应窗口。将每次请求和返回结果关联到发起时的会话 |
| `frontend/src/components/WorkspaceSection.jsx` | 已实现 | 设置与就医工具共用左侧分类、右侧内容布局。从会话侧栏底部「⋯」打开，返回聊天时恢复当前会话 |
| `frontend/src/components/patient/ConversationView.jsx` | 已实现 | 聊天首页与恢复窗口共用消息区和底部输入框。普通回复展示追问或解释，「给出建议」在回复中展开建议正文，可按消息保存摘要 |
| `frontend/src/components/PersonalView.jsx` | 已实现 | 展示当前身份下的提醒和摘要，支持摘要预览和下载 |
| `frontend/src/components/eyeRecords/`、`VisitPrep.jsx` | 首轮试点功能 | 眼健康业务前端（成长册、档案、儿童随访计划）与就诊准备单的大字预览 |
| `frontend/src/components/eyeRecords/`（档案部分） | 首轮试点功能 | 本人和儿童档案，负责录入与原文定位、检查时间线与对照、修订和打印 |
| `frontend/src/api.js` | 已实现 | 封装消息、资料、身份凭据、错误处理和逐行 JSON 流 |
| `backend/modules/chat/router.py`、`schemas.py`、`service.py` | 已实现 | 绑定并校验消息请求，核验会话及引用归属，协调追问、资料解释和规则评估 |
| `backend/modules/chat/services/turns.py`、`streaming.py` | 已实现 | 预检、LangChain 流式进度、输入版本复核与事务保存。保存后发送聊天正文和建议章节 |
| `backend/modules/chat/materials.py`、`attachments.py` | 文字已实现，文件属 P3 | `materials` 负责原文定位及核对。文件阶段将独立接入 PDF 文本、扫描页 OCR 与状态查询 |
| `backend/modules/chat/utils/signals.py`、`triage.py`、`safety_rules.py`、`actions.py`、`narrative.py` | 现有，复用 | 分别负责事实提取、执行分级、定义规则、组装卡片和撰写解释。急症走规则卡，同次发作的风险只升不降 |
| `backend/modules/chat/repositories/`、`backend/core/db.py` | 已实现 | 问询 SQL 按会话、消息、评估、个人记录和建库分组。消息与输入事件通过 `care_sessions` 关联，用户消息按会话和 client_message_id 去重 |
| `backend/modules/conversation/router.py`、`service.py` | 已实现 | 历史会话管理：列表、搜索、标签、置顶、归档、改名、删除、导出与消息分页。归属校验复用 `chat.service`，路径仍是 `/api/patient/*` |
| `backend/modules/eye_records/` | 首轮试点功能 | 管理本人和儿童检查摘录、附加修订、同眼同项目对照与打印选取，按账号和成员隔离 |
| `backend/modules/eye_records/`（随访计划部分） | 已实现（后端） | 由医嘱原文与已发布规则生成随访节点；日期无来源即留空，未逐项确认不能激活 |
| `backend/modules/visit_prep/` | 首轮试点功能 | 按账号管理就诊准备单、授权、版本和创建重试 |
| `backend/tests/` | 已实现 | 覆盖连续追问、切换窗口、匿名恢复、重试去重、跨会话引用和诊单文字核对 |

**一次对话如何运行。** 每条消息随所属窗口的 session_id 提交。服务端核对归属、提取症状并运行已发布规则。命中急症时，普通聊天回复立即给出就医提示。主动点击「给出建议」后，dialogue 整理当前规则评估，或在信息不足时先补问一项。前端逐行接收正文、建议章节及保存结果。纠正资料时会保留原文及更正。不同会话各自保存消息、资料、追问与评估。[数据模型](DATA_MODELS.md)

## 当前仓库目录

当前能力与运行入口见[项目 README](../README.md)。

```text
backend/
  main.py                 应用组装、路由注册、生命周期与前端托管
  database.py             建库编排：按依赖顺序调用各模块 init_schema
  core/                   全局配置、异常、路径与数据库连接基元
    config.py exceptions.py paths.py db.py
  common/
    deps.py               登录态依赖（含可选登录）
  modules/
    chat/                 对话与问询：agent、编排、资料、提醒、摘要
      services/           授权、会话、回合、评估和记录
      repositories/       SQLite 表结构和记录读写
      utils/              消息输入、回复、信号、规则、分级和行动卡
    conversation/         历史会话（患者记录与旧会话）的存储与读取
    knowledge/            语料读取、检索、向量存储与 graphrag/
    user/                 账号与会话归属
  data/knowledge/corpus/  可审阅语料数据（与检索代码分开）
  tests/                  离线回归
frontend/src/
  patient/                本地兜底清单与摘要格式化
  components/patient/     首页、急症短表单、行动卡、追问、资料与摘要
  components/             侧栏、登录、个人记录、设置与隐私
tools/                    账号隔离检查、存量数据清理、截图
```

代码分层约定见[后端约定](../backend/AGENT.md)。业务调用通过对方的 `service`，存储读写由 `repository` 提供。问询的业务与存储入口分别导出 `services/` 与 `repositories/` 中的实现。

检索栈：LangChain 负责语料切分（Markdown 标题 + 段落/句子）与模型调用（ChatOpenAI）；向量由 `intfloat/multilingual-e5-small` 编码，存入 Chroma（`chroma_store.py`），库中每条记录同时保存向量、原文与出处元数据。chromadb 的 `PersistentClient` 在 Windows 上无法打开持久化路径，因此采用「Chroma 内存索引 + 本地快照（passages.json / vectors.npy）」的组合，重启复用快照。

## 请求如何进入业务

入口是 `main.py`：它只做组装（中间件、路由注册、生命周期、前端托管），不含业务逻辑。

```mermaid
flowchart TD
  Browser[浏览器] --> Router[modules/chat/router.py：HTTP 绑定]
  Router --> Service[modules/chat/service.py：问询入口]
  Service --> Turns[services/turns.py：预检、版本复核、回合保存]
  Turns --> Assessment[services/assessment.py：评估与行动卡]
  Assessment --> Signals[utils/signals.py：读出症状、否定、时间、对象、眼别]
  Assessment --> Triage[utils/triage.py：按已发布规则定级]
  Assessment --> Card[utils/actions.py：组装行动卡]
  Turns --> Reply[utils/reply.py：选择回复、追问与来源]
  Turns --> Agent[chat/agent.py：LangChain 对话 Agent]
  Agent --> LLM[chat/llm.py：平台模型]
  Assessment --> Narrative[utils/narrative.py：兼容说明]
  Turns --> Repo[repositories：会话、消息、评估与记录]
  Assessment --> Repo
  Assessment --> Conversation[modules/conversation：兼容会话转录]
  Narrative --> LLM
  Repo --> DB[(SQLite)]
```

历史会话模块通过问询业务入口校验会话归属及可写状态，再通过问询存储入口访问已授权的记录。

## 患者问询的边界

`modules/chat/` 处理症状事实、风险分级、规则与行动卡。成长册和就诊准备单独立整理资料。症状问询沿用以下分层：

- **`signals.py` 只负责读**：把原话归一成信号与事实，不做任何处置判断；
- **`triage.py` 只负责分级**：对照 `safety_rules.py` 里的规则给出 `CareDecision`，模型与检索都没有入口把级别降下来；
- **`chat/agent.py` 提供患者对话 Agent**。普通问询由 Agent 选择文字回复或候选追问，主动请求建议时可交付规则结果。询问病因时，Agent 可结合本地检索的科普资料解释相关可能性，在正文里自然追问，并附上实际引用的来源。`utils/narrative.py` 校验兼容接口的固定说明附句。

急症规则命中后，聊天直接发送立即就医、就医去向和当下措施。提示依靠本地规则，匿名会话也可使用。

旧的聊天、报告与人工工作台接口已整体下线，`/api/*` 中不存在的路径统一返回 **410 Gone** 并指向 `/api/patient/*`，不保留任何可以绕过患者安全规则的旁路。

## 上传与资料

患者版首期只接受粘贴的检查单文字（PDF 与 OCR 属于后续经验收的能力）。资料按行保留原文并标出行号，能读到的数值、单位、眼别和日期单独列出，读不到的显式标成缺失；原件没写的诊断、用法、频次和复诊日期保持空缺。

眼别冲突的处理原则：同一份报告分别写左右眼属于正常记录；只有当"资料的说法"和"视觉标记"同时出现左右眼矛盾，或资料只写了另一只眼、与主诉对不上时，才记为冲突。冲突时不合并眼别、不据此判断哪只眼有问题，并请患者核对原件。

## 开发约定

- 每个业务模块的 `router.py` 只声明路由、HTTP 输入绑定和响应构造，不写分级、检索或数据库操作。
- `service.py` 接收已命名的数据对象，负责业务和资源生命周期；通过 `ApplicationError` 表达可预期错误，`main.py` 统一映射为 HTTP。
- `repository.py` 只做存储读写：本模块的 SQL 或底层调用集中在这里，`service` 不直接拼 SQL。
- `models.py` 放领域类型，`schemas.py` 放请求/响应结构。跨模块使用时直接导入拥有方，不复制定义。
- 公共接口标注参数与返回类型。异构 JSON 用 `dict[str, Any]`，已有明确结构时使用命名模型。
- 文件名体现实际职责：`signals`、`triage`、`actions`、`narrative`、`materials`；不使用缺少含义的 `workflow` 或万能业务工具模块。
- `core` 只收全局能力（配置、路径、错误、持久化），`common` 只收跨模块的公共依赖（认证）；领域工具放在领域内部。模型接入是业务能力，不在 `core`：平台模型的构造、调用与降级在 `chat/llm.py`，只有一个消费者时不另立共享层。
- 前端 URL、JSON 字段保持兼容；重构后用路由和业务回归测试验证。

## 当前能力与限制

- **已实现**连续分轮问询、急症短表单、自动分级、版本化行动卡、检查单逐行核对与更正、术语来源、提醒、摘要、导出及历史管理。
- **不能做的**：确诊、排除严重疾病、处方、新的剂量或疗程、代办停换药、签发医学报告；不接受图片上传与 PDF/OCR 判读；不做地区性就医导航（`region` 字段已预留）。
- **分级来源**：全部来自 `modules/chat/utils/safety_rules.py` 的规则，规则有稳定 ID、版本与来源，清单见 [患者行动卡规则](患者行动卡规则.md)。
- **模型的作用**是在患者对话中选择文字回复、规则追问或交付建议，在兼容接口中选择说明附句。不可用时按已知信息交付规则建议。兼容接口的说明回退会标记 `degraded`。

## 校验与降级的取舍

旧的引用核查链路（LangGraph 状态机、grounding、标注与改写）随报告流程一并下线。患者端不生成需要逐句核验的长篇结论，因此改为三道更窄的检查：

1. **规则决定内容**：时限、去向、自护措施和升级条件都来自规则，模型无法新增；
2. **结构化选择**只接收当前允许的补问键或说明 ID。其他返回值触发本地模板。
3. **兼容说明降级可见**。兼容接口回退时标出 `degraded`，页面显示使用固定说明。

## 会话与历史

患者自己的记录以 `care_sessions` 为主。新评估生成一版 `care_cards` 与关联的 `care_decisions`，消息引用当时的版本。会话内危险级别、事件、资料和引用用于回溯。建议卡交付后的文字解释引用已有卡片和决定。有新风险信息时按原规则评估并写入新版本。

## 隐私与日志

- 日志只记录会话 id、级别、条数等结构化信息，不写患者原文、资料内容或任何敏感字段。
- 未登录记录用 `guest_key`（本机生成）认领，服务端只存它的哈希；默认 30 天后清理。
- 登录记录随账号保存，患者可在单条记录里删除、在设置里整份导出。
- 真实数据启用前按 [部署指南](DEPLOY.md#隐私与合规) 核对处理依据与告知要求。
