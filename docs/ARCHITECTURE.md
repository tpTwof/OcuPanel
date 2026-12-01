# OcuPanel 项目结构

## 整改后的模块与数据归属

下表列出当前目录分工与独立验收的附件阶段。完整 HTTP 路径、输入和响应见 [项目接口](API.md)。

| 位置 | 状态 | 开发职责 |
| --- | --- | --- |
| `frontend/src/components/ProjectShell.jsx`、`routes.js` | 已实现 | 管理页面路由（含全站登录页 `/login` 与登录后的 `next` 回跳）。首页 `/` 打开 AI 医生，旧地址 `/ai-doctor` 回到首页。平台业务需要登录，契约见[账号与登录接口](业务拓展/账号与登录接口.md) |
| `frontend/src/App.jsx`、`components/Sidebar.jsx` | 已实现 | 管理当前选中的 session_id。新建对话打开空白草稿，历史项恢复对应窗口。将每次请求和返回结果关联到发起时的会话 |
| `frontend/src/components/WorkspaceSection.jsx` | 已实现 | 设置与就医工具共用左侧分类、右侧内容布局。从会话侧栏底部「⋯」打开，返回聊天时恢复当前会话 |
| `frontend/src/components/patient/ConversationView.jsx` | 已实现 | 聊天首页与恢复窗口共用消息区和底部输入框。普通回复展示追问或解释，「给我建议」在普通消息中显示五段建议，可按消息保存摘要；用户与 AI 消息统一按 Markdown 呈现 |
| `frontend/src/components/PersonalView.jsx` | 已实现 | 展示当前身份下的提醒和摘要，摘要按 Markdown 预览并可下载 |
| `frontend/src/components/eyeRecords/`、`VisitPrep.jsx` | 首轮试点功能 | 眼健康业务前端（成长册、档案、儿童随访计划）与就诊准备单的大字预览 |
| `frontend/src/components/eyeRecords/`（档案部分） | 首轮试点功能 | 本人和儿童档案，负责录入与原文定位、检查时间线与对照、修订和打印 |
| `frontend/src/api.js` | 已实现 | 封装消息、资料、身份凭据、错误处理和逐行 JSON 流 |
| `backend/modules/chat/router.py`、`schemas.py`、`service.py` | 已实现 | 绑定并校验消息请求，核验会话及引用归属，协调追问、资料解释和规则评估 |
| `backend/modules/chat/agent.py`、`tools.py`、`streaming.py` | 已实现 | 在线 Agent、提示词与建议模板、工具绑定、逐字流式输出 |
| `backend/modules/chat/utils/` | 已实现 | 提醒来源核验、摘要（建议全文快照）和个人记录 |
| `backend/modules/chat/repository.py`、`utils/repository.py` | 已实现 | 会话与消息、提醒与摘要分别由所属模块存储 |
| `backend/modules/conversation/router.py`、`service.py` | 已实现 | 历史会话管理：列表、搜索、标签、置顶、归档、改名、删除、导出与消息分页。归属校验复用 `chat.service`，路径仍是 `/api/patient/*` |
| `backend/modules/eye_records/growth_book/` | 首轮试点功能 | 管理孩子与检查摘录，提供总览、复诊摘要与打印选取 |
| `backend/modules/eye_records/archive/` | 首轮试点功能 | 管理本人和儿童检查时间线、附加修订、同眼同项目对照与打印选取，按账号和成员隔离 |
| `backend/modules/eye_records/follow_up/` | 已实现（后端） | 由医嘱原文与已发布规则生成随访节点；日期无来源即留空，未逐项确认不能激活 |
| `backend/modules/visit_prep/` | 首轮试点功能 | 按账号管理就诊准备单、授权、版本和创建重试 |
| `backend/tests/` | 已实现 | 覆盖连续追问、登录、模型错误、五段建议、附件工具和幂等 |

每条消息经登录和会话权限校验后由在线 Agent 处理。用户可以选择「给我建议」，把五段结构化建议作为一条聊天消息保存。

## 当前仓库目录

当前能力与运行入口见[项目 README](../README.md)。

```text
backend/
  main.py                 应用组装、路由注册、生命周期与前端托管
  database.py             建库编排：按依赖顺序调用各模块 init_schema
  core/                   全局配置、异常、路径与数据库连接基元
    config.py exceptions.py paths.py db.py
  common/
    deps.py               登录态依赖
  modules/
    chat/                 基础会话、消息契约、模型接入和流式响应
      router.py service.py repository.py agent.py tools.py
      utils/              提醒、就医摘要和个人记录
    conversation/         历史会话（患者记录与旧会话）的存储与读取
    knowledge/            语料读取、检索、向量存储与 graphrag/
    user/                 账号与会话归属
  data/knowledge/corpus/  可审阅语料数据（与检索代码分开）
  tests/                  离线回归
frontend/src/
  patient/                摘要与历史建议格式化
  components/patient/     在线聊天、附件、建议和摘要
  components/             侧栏、登录、个人记录、设置与隐私
tools/                    账号隔离检查、存量数据清理、截图
```

代码分层约定见[后端约定](../backend/AGENT.md)。业务调用通过对方的 `service`，存储读写由 `repository` 提供。三个目录各自平铺路由、服务和存储。

检索栈：LangChain 负责语料切分（Markdown 标题 + 段落/句子）与模型调用（ChatOpenAI）；向量由 `intfloat/multilingual-e5-small` 编码，存入 Chroma（`chroma_store.py`），库中每条记录同时保存向量、原文与出处元数据。chromadb 的 `PersistentClient` 在 Windows 上无法打开持久化路径，因此采用「Chroma 内存索引 + 本地快照（passages.json / vectors.npy）」的组合，重启复用快照。

## 请求如何进入业务

`main.py` 组装业务路由、登录依赖和前端托管。未登录的业务请求在进入服务层前结束。

```mermaid
flowchart TD
  Browser[浏览器] --> Router[chat/router.py]
  Router --> Service[chat/service.py]
  Service --> Agent[chat/agent.py]
  Agent --> Tools[chat/tools.py]
  Tools --> Files[files/service.py]
  Tools --> Knowledge[knowledge/service.py]
  Service --> Messages[chat/repository.py]
  Router --> Personal[utils/router.py]
```

服务加载同一会话的消息与附件。LangChain Agent 自主决定要不要读附件、查科普。点击「给我建议」时提示词里带上五段模板，前端按普通消息呈现。模型失败时给出生成错误。服务在写事务外调用 Agent，保存前复核取消状态。

`agent.py` 里的提示词决定措辞与追问，五段模板决定建议版式。回复一律逐段流式返回，代码只在流结束后按段名判断这条是建议还是追问；分级、时限与去向由模型按模板给出，平台只保证模板、免责声明与账号隔离。

## 上传与资料

聊天从上传的文件或图片获取资料。文件服务按当前账号和会话校验 `read` 和 `ocr` 的访问权限。`read` 提取文档文字，`ocr` 将 JPEG、PNG 或渲染后的指定 PDF 页交给在线视觉模型抄录。缺项或冲突可追问，识别出的关键数据请患者核对原件，符合可比条件的读数可用确定性函数比较。

当 Agent 读取 JPEG、PNG，`inspect_image` 先通过文件服务校验权限与图片约束，再使用平台视觉模型确认类型。确认是单眼彩色眼底照才进入画质评估。文字图使用同一 OCR 逻辑，其余图片做常规视觉描述。

## 开发约定

- 每个业务模块的 `router.py` 只声明路由、HTTP 输入绑定和响应构造，不写分级、检索或数据库操作。
- `service.py` 接收已命名的数据对象，负责业务和资源生命周期；通过 `ApplicationError` 表达可预期错误，`main.py` 统一映射为 HTTP。
- `repository.py` 只做存储读写：本模块的 SQL 或底层调用集中在这里，`service` 不直接拼 SQL。
- `models.py` 放领域类型，`schemas.py` 放请求/响应结构。跨模块使用时直接导入拥有方，不复制定义。
- 公共接口标注参数与返回类型。异构 JSON 用 `dict[str, Any]`，已有明确结构时使用命名模型。
- 文件名体现实际职责，例如 `agent`、`tools`、`signals` 和 `triage`；不使用缺少含义的 `workflow` 或万能业务工具模块。
- `core` 只收全局能力（配置、路径、错误、持久化），`common` 只收跨模块的公共依赖（认证）；领域工具放在领域内部。模型接入是业务能力，不在 `core`：平台模型的构造与调用在 `chat/llm.py`，只有一个消费者时不另立共享层。
- 前端 URL、JSON 字段保持兼容；重构后用路由和业务回归测试验证。

## 会话与历史

患者记录以 `care_sessions` 和 `care_messages` 为主。建议就是一条助手消息（`kind=advice`），摘要是该消息正文的快照。

规则表下线后，`care_facts`、`care_decisions`、`care_cards`、`care_events`、`care_materials` 成为历史表：代码不再读写，数据留在库里；`care_cards` 保留表定义，因为 `care_messages.card_id` 的外键仍指向它。

## 隐私与日志

- 日志只记录会话 id、级别、条数等结构化信息，不写患者原文、资料内容或任何敏感字段。
- 平台业务校验登录状态，旧版访客记录继续按其保留周期清理。
- 登录记录随账号保存，患者可在单条记录里删除、在设置里整份导出。
- 模型服务处理对话内容及 Agent 请求读取的图片。
