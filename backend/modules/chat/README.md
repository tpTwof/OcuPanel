# 对话与问询

平台业务使用账号登录。会话中每轮回复由 LangChain Agent 在线生成，模型失败时返回请求错误。已登录账号访问其他账号的记录或其他会话的附件返回 404。

- `chat/` 顶层的 `router.py`、`service.py`、`repository.py` 处理消息、会话、取消和保存。`agent.py` 提供提示词、五段模板与段名判定，`tools.py` 注册附件读取、科普检索与读数比较，`streaming.py` 输出 NDJSON。
- `utils/` 处理提醒、摘要和个人记录。摘要就是那条建议的全文快照。

科普检索默认使用预热的混合检索，向量通道不可用或超时时自动回退到 BM25。配置与条款范围见[知识检索](../knowledge/README.md)。

发送 `/suggest` 时带上 `want_advice=true`。模型判断信息足够就按五段模板写，信息不足时一次只问一个最关键的问题。单发命令按「给我一份建议」发送并保存。患者在追问后直接回复即可续接建议。建议轮可以通过 `read(attachment_id)` 提取本轮选择的文档文字。

普通上传与发送只保存和展示附件。发送 `/ocr` 时，服务用 `ocr(attachment_id, page=1)` 抄录 JPEG、PNG 或 PDF 指定页，由 Agent 整理文字识别结果。

发送 `/fundus` 时，服务用 `inspect_image(attachment_id)` 确认是否为单眼彩色眼底照，确认后评估画质。Agent 汇报类型、画质、可见画质问题与适用性。研发环境配置 `FUNDUS_RESEARCH_ASSETS` 后，第一层放行的同一原图可进入 FLAIR，结果保存在研发数据库。[聊天技能菜单](../../../docs/聊天输入框与技能菜单.md) · [眼底分析接口](../../../docs/眼底分析/接口文档.md)

模型调用在写事务外完成，保存前复核生成状态。同一会话与 `client_message_id` 的成功重试复用已保存结果，并回放一次正文。NDJSON 使用 `start`、`delta`、`done`，失败时以 `error` 结束。

`delta` 按顺序拼接就是保存的正文，`done` 不再覆盖文字。建议与追问的区分只看五段段名是否按顺序出现（`agent.is_advice`），不比对内容。

[项目接口](../../../docs/API.md) · [回归测试](../../tests/README.md)
