# 对话与问询

平台业务使用账号登录。会话中每轮回复由 LangChain Agent 在线生成，模型失败时返回请求错误。已登录账号访问其他账号的记录或其他会话的附件返回 404。

- `chat/` 顶层的 `router.py`、`service.py`、`repository.py` 处理消息、会话、取消和保存。`agent.py` 提供提示词、五段模板与段名判定，`tools.py` 注册附件读取、科普检索与读数比较，`streaming.py` 输出 NDJSON。
- `utils/` 处理提醒、摘要和个人记录。摘要就是那条建议的全文快照。

科普检索默认使用预热的混合检索，向量通道不可用或超时时自动回退到 BM25。配置与条款范围见[知识检索](../knowledge/README.md)。

`search_education` 绑定本轮用户原话，模型的 `query` 只作为可选补召回。工具返回通过原问题验收的 `evidence`、可浏览的 `topics` 与检索状态。已找到足够证据时直接使用原问题结果，资料源失败复用只读工具的重试与降级规则。[检索验收规范](../../../docs/患者科普检索证据验收开发规范.md)

发送 `/suggest` 时带上 `want_advice=true`。模型判断信息足够就按五段模板写，信息不足时一次只问一个最关键的问题。单发命令按「给我一份建议」发送并保存。患者在追问后直接回复即可续接建议。

上下文按 token 预算（`CHAT_HISTORY_TOKENS` 等，见 `core/config.py`）：历史默认 48k token，最近 8 轮保留全文、更早轮次压缩成摘录；单条输入 16k 字符；输出 4k token。工具输出按单次 10k、整轮 12k token 截断，`read` 返回 `total_chars`/`truncated`/`next_offset`，用同一 `attachment_id` 加 `next_offset` 续读；`ocr` 用 `next_page` 续页。每轮记录模型 usage（prompt/completion/缓存命中 token），不写患者原文。

工具参数先经过 `tool_guard.py`：修代码围栏、尾逗号、单引号、全角标点，归一单位/眼别/日期/页码，按本轮附件白名单预检；修不好把字段、期望格式和一个示例回给模型重出参数。只读工具的超时/5xx/429 退避重试一次，同一工具连续失败两次熔断；降级回复写 `meta.degraded`。参数不是合法 JSON 时（LangChain 放进 `invalid_tool_calls`）在流结束处重问一次。生成中超过 `CHAT_TURN_STALE_SECONDS`（默认 90 秒）没有推进，同一消息 ID 重发会接管重跑。

建议流程会建一条 `care_runs`：工具调用按 `tool:<name>:<参数摘要>` 记进 `care_run_steps`，完成出建议落 `done`，只问到关键问题落 `waiting_user` 并在状态里留 `pending_question`。会话详情里的 `pending` 列出仍在生成的 run（带 `stale` 标记）；带 `resume=true` 重发同一消息 ID 时，恢复请求会从 run 快照补回原话与附件，并把已完成步骤、待回答问题和"不要重复"的步骤注入本轮上下文。OCR/眼底也建 run：按附件（OCR 按页）缓存视觉结果，重试与恢复不重复付费；OCR 抄录文本作为步骤缓存保存在 run 里，与消息同属患者数据，随会话级联删除与导出。run 的状态块只存结构化事实与请求快照，不复制附件正文。

停止与续跑：每一轮都建 run。`cancellation.py` 里的 `TurnSignal` 是运行线程的进程内停止信号，`POST …/cancel` 置位后，线程在检查点（`_ChatProgress.text` 每段正文前、`ToolGuardMiddleware` 每次工具调用前、技能步骤与眼底等待之间）抛 `TurnCancelled`，`llm.py` 在 `finally` 里关闭模型流。被停止的轮落 `cancelled`，已写正文存入 run 的 `partial_text`（不写入消息）。续跑带 `resume=true`：复用已完成步骤，先原样重发 `partial_text`，再用 `agent.CONTINUE` 要求模型接着写。本进程没有运行线程时（崩溃遗留），取消接口直接把轮收尾为 `cancelled`。

普通对话与建议轮可以用 `read(attachment_id, offset=0, page=None)` 读取文档和表格。可读范围包括本轮选中的附件，以及当前账号在同一会话中已随历史消息发送的附件。工具每次执行时复核归属，未发送且未选中的草稿不可读。文件内容作为资料处理。

`read_image(attachment_id, page=1, focus="")` 把图片首帧或 PDF 指定页交给在线视觉模型进行资料提取。每轮最多调用四次，相同附件、页码和关注点命中当轮或续跑缓存。工具步骤摘要和续跑上下文只包含元数据。已完成的视觉结果单独作为会话步骤保存，以供续跑复用。

发送 `/ocr` 时，服务抄录聊天支持的图片首帧或 PDF 指定页，由 Agent 按 OCR 契约输出。眼底技能从同一任务目录解析所需视野，通用入口与眼底血管专项均检查糖网任务所需的黄斑和视盘。聊天默认只向有兼容 worker 心跳的队列登记第二层任务。

眼底分析入口包括兼容技能 `/fundus` 与各专项技能，前端通过 `GET /api/patient/fundus-skills` 读取当前开放入口与处理告知。第一层确认照片类型与画质，并绑定 `vision_model`；拦截时由 Agent 说明原因。配置 `FUNDUS_RESEARCH_ASSETS` 后，服务在校验 worker 心跳兼容（启用 `FUNDUS_WORKER_STALE_SECONDS` 时）后只登记所选技能内满足视野要求的任务，等待 worker，再在一条回复中展示结果。每个成功评分的项目显示原始分数、复核状态及评分说明。Agent 逐字输出核准的 Markdown 文案。处理期间，服务按已确认的检查阶段发送 `progress_delta`。检查单或报告截图会收到明确的换图说明。兼容入口的后台评分未完成时，Agent 按核准文案告知可以重试。聊天历史在保存最终回复时，将本轮已确认的检查进展同步写入助手消息的 `meta.analysis_progress`。历史与导出都读取这份记录。[聊天技能菜单](../../../docs/聊天输入框与技能菜单.md) · [专项技能和第二层结果接口](../../../docs/眼底分析/第二层模型检查.md#接口与结果)

模型调用在写事务外完成，保存前复核生成状态。同一会话与 `client_message_id` 的成功重试复用已保存结果，并回放一次正文。NDJSON 使用 `start`、可选的 `progress_delta`、`delta`、`done`，失败时以 `error` 结束且不发 `done`；未预期异常返回通用 500 `error` 事件，日志仅记录脱敏错误类型，不吞取消信号。

普通问答、建议和 OCR 会在正文前发送固定的公开处理进展，例如开始生成、检索科普、识别资料或资料不可用。每轮去重、最多发送八条，在首个可见正文分片到达后停止。成功时仅实际资料处理阶段随 `meta.analysis_progress` 保存，生成和续接提示只在当轮显示。模型正文增量逐段转发，进展不包含模型内部推理、工具参数或患者原文。

`delta` 按顺序拼接就是保存的正文，`done` 不再覆盖文字。建议与追问的区分只看五段段名是否按顺序出现（`agent.is_advice`），不比对内容。

使用[聊天质量对照评测](../../tools/README.md#聊天质量对照评测)在合成用例上跟踪模型、检索或代码变更。评测使用本地临时库，按用例采集 NDJSON 首正文、模型用量与工具证据。

生成失败后仍保留同 ID 恢复所需的请求快照。停止请求被接受后遇到上游超时仍会保存已写正文并返回 `cancelled`。显式续跑失败时保留上一个已确认断点，并在 `pending` 保留继续入口。重启后取消遗留轮次会同时更新轮次和 run。部署使用单个应用进程，进程内正在执行的轮次不会被当作崩溃遗留任务接管。请求快照使用消息字段上限，独立于其他运行状态的 8 KB 限额。

[项目接口](../../../docs/API.md) · [回归测试](../../tests/README.md)
