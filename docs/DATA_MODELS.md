# 数据对象

患者问询使用三个核心领域对象和对应的存储表。类型定义在 [`backend/modules/chat/models.py`](../backend/modules/chat/models.py)。

## PatientFact（患者事实）

一条影响行动的信息：患者说过什么、从哪一句读出来的、哪只眼、什么时候、确认到什么程度。

| 字段 | 说明 |
| --- | --- |
| `fact_id` | 稳定 ID（入库时生成） |
| `key` | 事实类型，如 `vision_loss`、`curtain`、`onset`、`laterality` |
| `value` | 读到的内容（症状词、否认、选项文字） |
| `source_type` | `patient_report`（患者自述）、`document_quote`（原报告所载内容）、`rule`（平台规则）、`ai_inference`（AI 推断） |
| `source_ref` | 原文位置，例如「第2句「去年左眼突然模糊过」（原文第 8–17 字）」 |
| `laterality` | `right` / `left` / `both` / `unknown`，未知显式写 `unknown` |
| `event_time` | 原文时间表达（「去年」「刚才」）；未知写 `unknown` |
| `confirm_status` | `clear` / `needs_confirmation` / `missing` / `conflict` |
| `subject` | `self` / `family` / `unknown`，检查资料的主体需核对 |
| `recorded_at` | 记录时间 |

几条约定：

- 追问中的更正是**新增一条**事实，旧记录保留，不做覆盖式改写；
- 眼别或时间不清时 `confirm_status` 记为 `needs_confirmation`，并用一句话确认；
- 既往描述照常入库，但 `event_time` 标明是过去，不参与本次分级；
- 同一 `(会话, key, source_ref)` 只入库一次：复评会把整段描述重新解析，没有这条约束就会产生重复事实。

## CareDecision（分级结论）

由代码计算，模型无权修改。

| 字段 | 说明 |
| --- | --- |
| `level` | `emergency` / `urgent` / `routine` / `self_care` / `undetermined` |
| `fact_ids` | 本次引用的持久化事实 ID |
| `decision_id` / `event_id` | 分级决定 ID 和对应输入事件 ID |
| `rule_version` | 评估时的规则集版本 |
| `retained_from_decision_id` | 沿用的较高就医级别所对应的原决定，可为空 |
| `rules` | 命中的规则 `rule_id + version + title` |
| `advisories` | 额外命中的咨询类规则（停药、结果解读等） |
| `missing` | 缺失且会改变行动的信息（一轮不超过三条） |
| `allowed_actions` | 这一类级别允许的动作类型 |
| `rationale` | 固定模板解释，模型不可用时直接交付 |
| `generated_at` / `input_version` | 生成时间与输入版本 |
| `degraded` | 是否处于降级（检索或模型不可用） |

级别只升不降：`triage.py` 里没有任何路径能让模型、资料上传或旧报告把 `emergency` 改成观察。

## PatientAction / ActionCard（患者行动）

患者实际看到的一张卡。顺序固定，不允许前端或模型重排：

1. 紧急程度；
2. 现在做什么及最晚何时（`timeframe` + `timeframe_source` + `destination`）；
3. 我自己能做什么（最多五项，自护规则最多三项）；
4. 什么情况需要升级；
5. 依据与缺项（`basis`、`missing`、`sources`、`rules`）。

`PatientAction` 描述单个动作：内容、时限及其来源、去向、自护条件、升级条件、规则 ID。`ActionCard` 是这些动作的汇总，额外带 `narrative`（解释）、`narrative_source`（`model` / `template`）、`degraded`、`version` 与 `ai_generated`。

时限只有两种合法来源：原医嘱写明的日期，或已发布规则里的说明；规则没有核定具体时段时写「尽快」并注明按接诊机构安排，不生成看起来精确但没有来源的数字。

## 存储表

| 表 | 内容 |
| --- | --- |
| `users` / `sessions` | 账号与登录态 |
| `eye_children` / `eye_exams` | 监护人账号下的儿童昵称、同意版本与时间，以及按孩子保存的检查摘录和逐眼手填值。以账号或孩子为范围使用请求 ID 去重。 |
| `eye_archive_self_members` / `eye_archive_records` | 本人称呼与同意版本，以及本人检查与儿童眼压、其他项目的检查内容、来源和当前修订。儿童视力、屈光和眼轴沿用 `eye_exams`。 |
| `eye_archive_exam_details` / `eye_archive_revisions` | 共享儿童检查的录入方式、原文行、测量条件，以及档案与成长册每次修改前的版本。删除检查时级联删除。 |
| `eye_archive_requests` / `eye_archive_cursor_key` | 幂等请求状态、删除标记和时间线游标签名密钥。删除后请求标记移除内容指纹和记录 ID。 |
| `vision_plans` / `vision_plan_milestones` | 随访计划头部（孩子归属、依据记录、状态、同意版本、规则版本）与 1–6 个节点（复查窗口、去向类别、携带与观察项、完成或跳过原因）。只存 `exam_id` 引用，不复制检查数值。 |
| `vision_plan_requests` / `vision_plan_events` | 创建与重新规划的幂等记录，以及只记动作类型、对象 ID、规则版本和状态迁移的事件表，不含昵称、原文与数值。 |
| `visit_prep_sheets` | 账号准备单内容、递增版本、创建及更新时间、首次写入时的授权角色和告知确认。 |
| `visit_prep_creations` / `visit_prep_cursor_key` | 账号范围的 24 小时创建幂等记录，以及分页游标签名密钥。删除准备单时清空幂等记录的内容摘要和记录 ID。 |
| `conversations` / `messages` | 会话与消息，用于患者问询的请求与结论摘要 |
| `care_sessions` | 一次患者问询：归属（`user_id` 或 `guest_key_hash`）、标题、累积的原始输入（`complaint` / `answers` / `flags`）与最近一张行动卡 |
| `care_events` | 会话内的输入事件及递增版本 |
| `care_messages` | 有序用户消息、AI 回复、追问引用、结果状态、卡片关系及幂等键 |
| `care_facts` | 上面定义的 `PatientFact`，按会话累积 |
| `care_decisions` | 每次分级的 `CareDecision` 快照（JSON） |
| `care_cards` | 行动卡版本化快照（JSON），`version` 递增 |
| `care_materials` | 患者粘贴的检查单原文，整段保留不改写 |
| `care_reminders` | 提醒：时间文字、来源类型、原文以及可选的资料行和卡片 ID |
| `care_summaries` | 生成过的就医摘要快照 |

匿名问询（急症入口）不建 `conversations` 行，只写 `care_sessions` 与它下面的记录，用 `guest_key` 的哈希认领。登录问询建对应的 `conversations` 行。新连续对话由 `care_messages` 统一保存，兼容接口的历史摘要仍写入 `messages`。

级联删除：删除 `care_sessions` 会连带删掉它的全部记录；删除登录问询时同时删除对应的 `conversations` 行。

已知的展示限制：事实是**追加**记录，同一句原文后补上的眼别不会改写先前那条事实的 `confirm_status`。行动卡与摘要使用当前合并输入，历史事实保留生成时的确认状态。资料更正追加到核对记录，原文始终可回看。

## 领域类型的归属

统一放在业务模块内的 `models.py`，不使用 `backend/models/` 集中存放，也不同时使用 `types.py`、`schemas/` 等同义结构。

| 位置 | 职责 |
| --- | --- |
| `modules/*/models.py` | 领域类型：`User`、`PatientFact`、`CareDecision`、`ActionCard` |
| `modules/*/schemas.py` | 请求/响应契约：Pydantic 模型 |
| `modules/chat/utils/safety_rules.py` | 规则本身（含版本与来源），不是数据类型 |

## 旧数据

`llm_configs`、`reports`、`report_jobs`、`agent_traces`、`screening_*` 等表随旧功能下线，本版本不再读写，也不在新建库里创建。存量数据的盘点与清理见 [部署指南](DEPLOY.md#存量数据) 与 [`tools/legacy_cleanup.py`](../tools/legacy_cleanup.py)。
