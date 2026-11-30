# 数据对象

患者问询现在的数据对象只有四类，全部在 `backend/modules/chat/`：

## Session（会话）

`care_sessions`：账号、标题、状态、置顶与归档时间、创建与更新时间。一个会话就是一次眼部问询。

## Message（消息）

`care_messages`：角色（user / assistant）、`kind`、正文、`client_message_id`（幂等键）、
`reply_to`（助手消息指回它回答的那条）、引用与更正目标、`meta`。

- `kind=input`：患者输入。
- `kind=conversation`：普通回复或追问；追问带 `meta.advice_pending=true`。
- `kind=advice`：五段建议，`meta` 里记 `template=advice_v1`。

`meta` 同时记录 `disclosure`（AI 生成声明）与请求摘要。

## Attachment（附件）

`files` 模块的附件表：文件名、页数、是否可读、所属账号与会话。附件内容通过 `read` 工具读取。

## Reminder / Summary（提醒与摘要）

`care_reminders` 存提醒（时间、来源类型、原文）。`care_summaries` 存摘要快照，payload 含
`advice_text`（建议全文）、标题与生成时间。

## 存储表

| 表 | 用途 |
| --- | --- |
| `care_sessions` | 会话与状态 |
| `care_messages` | 消息、幂等键与 `meta` |
| `care_turns` | 本轮生成状态（生成中 / 完成 / 取消） |
| `care_reminders` | 提醒 |
| `care_summaries` | 摘要快照 |
| `care_session_tags` | 会话标签 |
| `care_cards` | 历史表，只为 `care_messages.card_id` 的外键保留定义 |

收藏与反馈不是独立表，而是 `care_messages` 上的 `bookmarked` 与 `feedback_category` 列。

`care_facts`、`care_decisions`、`care_events`、`care_materials` 属于规则表时代：新库不再创建，
旧库里仍有数据，但代码不再读写。

## 领域类型的归属

会话与消息在 `modules/chat/models.py` 与 `repository.py`；历史会话转录在
`modules/conversation/models.py`；提醒与摘要在 `modules/chat/utils/`。跨模块使用直接导入
拥有方的定义，不复制。
