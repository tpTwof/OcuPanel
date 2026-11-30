# conversation

历史会话的管理面：跨会话的列表、检索、整理与导出。

- `router.py`：挂在 `/api/patient/*` 下的历史接口（列表、搜索、详情、改名、删除、置顶、归档、标签、收藏、反馈、消息分页、导出）。路径属于已发布契约，不随模块搬迁变化。
- `schemas.py` 定义搜索、标签、收藏、反馈、改名、置顶和归档的请求结构。
- `service.py`：
  - 历史管理（本轮迁入）：`history` / `search` / `detail` / `rename` / `remove` / `set_pin` / `set_archive` / `set_tags` / `message_list` / `bookmarks` / `set_bookmark` / `set_feedback` / `export_all` / `export_one`；
  - 旧会话转录：`create_patient_conversation` / `append_message` / `transcript` / `delete` / `stats`。
- `repository.py`：`conversations` / `messages` 两张旧会话表的读写，不含业务判断。

历史管理通过 `modules.chat.service` 复用 `chat/services/access.py` 的归属与可写校验，并通过 `modules.chat.repository` 读写获准访问的 `care_sessions` 和 `care_messages`。兼容问询通过 conversation 的业务入口写入旧会话转录。

分工边界：

- **conversation**：跨会话的列表、检索、整理、导出、消息分页；
- **chat**：单个会话内的对话回合、分级、行动卡、追问、资料、提醒、摘要。

[后端说明](../../README.md) · [离线测试](../../tests/README.md)
