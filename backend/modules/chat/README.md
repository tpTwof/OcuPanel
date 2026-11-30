# 对话与问询

平台业务使用账号登录。会话中每轮回复由 LangChain Agent 在线生成，模型失败时返回请求错误。已登录账号访问其他账号的记录或其他会话的附件返回 404。

- `chat/` 顶层的 `router.py`、`service.py`、`repository.py` 处理消息、会话、取消和保存。`agent.py` 提供普通对话和五段建议模板，`tools.py` 注册评估、附件读取、科普检索与读数比较。
- `chat_rules/` 集中规则、评估服务、评估结果及对应 SQL。`evaluate` 使用 [已发布规则](chat_rules/safety_rules.py)，保留同次发作的最高级别、自护条件、眼别和特殊人群约束。
- `utils/` 处理提醒、摘要和个人记录。摘要可关联已保存的建议。

点击「给我建议」时，使用 `finish_assessment=true` 触发五段建议，沿用普通聊天消息展示。检查资料使用上传的文件或图片。Agent 调用 `read(attachment_id)` 后直接整理内容。PDF 使用文本提取，图片使用平台模型的视觉能力。缺项、模糊字段和冲突由 Agent 说明或追问。

模型调用在写事务外完成，保存前复核输入版本和生成状态。同一会话与 `client_message_id` 的成功重试复用已保存结果。NDJSON 使用 `start`、`progress`、`delta`、`done`，已开始的流在失败时发出 `error`。

[项目接口](../../../docs/API.md) · [评估规则](../../../docs/患者行动卡规则.md) · [回归测试](../../tests/README.md)
