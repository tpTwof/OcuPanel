# 后端约定

后端模块职责和 API 见 [README.md](README.md)，代码边界见 [架构说明](../docs/ARCHITECTURE.md)，分级规则见 [患者行动卡规则](../docs/患者行动卡规则.md)。

- HTTP 绑定与响应放在各模块 `router.py`，业务与资源生命周期放在 `service.py`，领域类型放在所属模块 `models.py`，请求/响应契约放在 `schemas.py`；跨模块复用拥有方的定义。
- 保持现有认证、账号隔离、请求字段和响应字段兼容。预期业务错误使用 `ApplicationError`，由 `main.py` 统一映射；已下线的 `/api/*` 路径由 `main.py` 的兜底路由返回 410。
- 分级与放行条件只能在 `modules/chat` 里改：`signals` 只读、`triage` 只定级、`narrative` 只解释。不要给模型或检索留出降低级别的入口，也不要让模型新增数字、时限、去向或自护措施。
- 急症路径必须保持"不依赖模型、检索与登录"；改动 `_evaluate` 时要保证 `emergency` 分支既不调用模型也不检索。
- 新增信号要同时补 `SIGNAL_LABELS`；新增或修改规则要同时改 `RULE_VERSION`、规则文档、前端 `safetyFallback.js`（涉及急症清单时）与回归用例。
- 数据库迁移只加列、不重建被外键引用的表；旧表（`llm_configs`、`reports`、`report_jobs`、`screening_*`）不再读写。
- 日志只写结构化信息，不写患者原文、资料内容或模型请求原文。
- 用相关离线测试验证改动；完整回归命令见 [tests/README.md](tests/README.md)。真实 LLM 或模型下载只在任务需要时运行。
