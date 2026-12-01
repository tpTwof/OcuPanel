# 后端约定

后端模块职责和 API 见 [README.md](README.md)，代码边界见 [架构说明](../docs/ARCHITECTURE.md)，建议模板见 `chat/agent.py`。

- HTTP 绑定与响应放在各模块 `router.py`，业务与资源生命周期放在 `service.py`，领域类型放在所属模块 `models.py`，请求/响应契约放在 `schemas.py`；跨模块复用拥有方的定义。
- 在 `main.py` 为平台业务路由注册登录依赖。维护已有账号隔离和接口契约。预期错误使用 `ApplicationError`，已下线的 `/api/*` 路径由兜底路由返回 410。
- `chat/agent.py` 只有提示词与五段模板判定，`chat/tools.py` 绑定会话并调用工具，`chat/llm.py` 只做模型接入（客户端构造、调用参数、错误翻译）。领域提示词留在 `agent.py` 与 `tools.py`，不写进模型客户端；视觉调用只提供 `vision(instructions, data_url)` 原语。回复全部逐段流式返回，代码不解析内容。模型调用失败时返回生成错误。
- 建议正文由模型按模板生成，紧急程度、时限、去向和自护措施都是模型输出；改模板要同步 `docs/API.md` 与回归用例。
- 数据库迁移只加列、不重建被外键引用的表；旧表（`llm_configs`、`reports`、`report_jobs`、`screening_*`）不再读写。
- 日志只写结构化信息，不写患者原文、资料内容或模型请求原文；模型故障详情经 `llm.redact` 打码后记录，患者端只看到通用错误。
- 用相关离线测试验证改动；完整回归命令见 [tests/README.md](tests/README.md)。真实 LLM 或模型下载只在任务需要时运行。
