# 后端约定

后端模块职责和 API 见 [README.md](README.md)，代码边界见 [架构说明](../docs/ARCHITECTURE.md)，分级规则见 [患者行动卡规则](../docs/患者行动卡规则.md)。

- HTTP 绑定与响应放在各模块 `router.py`，业务与资源生命周期放在 `service.py`，领域类型放在所属模块 `models.py`，请求/响应契约放在 `schemas.py`；跨模块复用拥有方的定义。
- 在 `main.py` 为平台业务路由注册登录依赖。维护已有账号隔离和接口契约。预期错误使用 `ApplicationError`，已下线的 `/api/*` 路径由兜底路由返回 410。
- `chat/agent.py` 负责在线回复和建议模板，`chat/tools.py` 绑定会话并调用工具，`chat/chat_rules/` 提供评估。紧急情况使用同一在线流程。模型调用失败时返回生成错误。
- 评估结果决定建议的等级、时限、去向和自护措施。新增信号时补 `SIGNAL_LABELS`，调整已发布规则时同步改 `RULE_VERSION`、规则文档和回归用例。
- 数据库迁移只加列、不重建被外键引用的表；旧表（`llm_configs`、`reports`、`report_jobs`、`screening_*`）不再读写。
- 日志只写结构化信息，不写患者原文、资料内容或模型请求原文。
- 用相关离线测试验证改动；完整回归命令见 [tests/README.md](tests/README.md)。真实 LLM 或模型下载只在任务需要时运行。
