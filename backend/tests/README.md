# 后端回归测试

全部离线运行：不加载向量模型、不调用真实模型、不读写仓库里的 `ocupanel.db`。`support.py` 提供临时数据库、外部服务隔离与账号夹具。

```powershell
# 仓库根目录
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests

# 只跑患者端
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_chat_*.py"
```

## 患者端

| 测试文件 | 覆盖内容 |
| --- | --- |
| `test_chat_routes.py` | 平台登录、账号隔离、归档和已下线入口 |
| `test_chat_dialogue.py` | 模拟提供方驱动真实 LangChain Agent，覆盖逐字流式、五段建议、模板缺段落回追问、追问续接、工具调用、历史、PDF、图片和幂等 |
| `test_chat_eval.py` | 模拟提供方验证配对测评、守卫重试及降级、视觉和工具观测、用量缺失、复核与安全阻断 |
| `test_fundus_research.py` | 六个眼底技能入口的权限、附件和报告识别，五个专项的视野与任务隔离，进展、评分、阈值、重试、租约与数据集评估 |
| `test_fundus_improvements.py` | 网页原始评分和本地查询一致、阈值待定结果、`GET /api/patient/fundus-skills` 动态菜单、worker 心跳存活与版本校验、第一层 `vision_model` 绑定、全病种评估与三态拒识、多任务联合误报、第一层门控评测、冻结报告对账、并发吞吐及可选真实 FLAIR 黄金分数（`FUNDUS_GOLDEN_ASSETS`） |
| `test_fundus_qa_*.py` | 专项入口与视野组合、权限与任务可靠性、消息重放，以及设置 `FUNDUS_QA_ASSETS` 和 `FUNDUS_QA_IMAGES` 时的真实 FLAIR 一致性验证 |
| `test_chat_integration.py` | 通过已登录消息接口验证视觉失败终止、模型失败后同 ID 恢复复用视觉结果及消息去重 |
| `test_chat_extensions_*.py` | 搜索、标签、引用、更正、分页、账号权限、私有导出、停止与续跑、SQLite WAL 备份恢复 |
| `test_chat_flow.py` | 提醒、摘要、账号隔离和旧库增量迁移 |
| `test_chat_context_budget.py` | token 预算下的历史选择、16k 输入上限、工具输出截断与 `offset`/`next_page` 续读、输出上限与 usage 日志 |
| `test_tool_guard.py` | 工具参数修正（围栏/尾逗号/单位/眼别/日期/页码）、附件白名单、只读重试、熔断、降级标记与安全关键终止 |
| `test_chat_recovery.py` | run/step 存档、`waiting_user` 与待答问题、会话详情 `pending`（含 `stale`）、`resume=true` 状态块、随会话级联删除 |
| `test_live_context.py` | 真实模型验收（默认跳过，`RUN_LIVE_LLM=1`）：长输入尾部引用、长文档续读、输出长度、缓存命中、缺信息不编造 |
| `test_files.py` | 附件校验、原子上传、读取权限、确认、删除和保留 |
| `test_platform_llm.py` | 通过模拟 HTTP 验证平台自检、逐字流式契约、错误脱敏和超时 |

## 知识与语料

| 文件 | 覆盖内容 |
| --- | --- |
| `test_corpus_metadata.py` | 条款元数据：缺失字段不自动变成"已审核"，患者教育材料不能支撑诊疗主题，条款级病种优先，`clause_fit` 只把明确矛盾判为不可用 |
| `test_graphrag.py` | 图检索与文本检索：图谱构建、概念路径召回、向量缓存与语言配额 |
| `test_patient_retrieval.py` | 患者混合检索开关、预热、失败和超时回退、Chroma 语料与模型版本隔离 |
| `test_patient_query_evidence.py` | 原问题优先、必要时扩写、同义词核对、浏览、虚构术语剔除、重复调用和失败语义 |

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p test_corpus_metadata.py
.\.venv\Scripts\python.exe backend\tools\corpus_coverage.py --write docs\语料覆盖矩阵.md
```

## 离线质量门（前后端统一命令）

在依赖已安装的环境中（干净环境跑后端测试需同时安装 `backend/requirements.txt` 与 `backend/requirements-test.txt`），仓库根目录执行以下离线命令（不调用真实模型、不读写仓库 `ocupanel.db`），退出码均为 0：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests
.\.venv\Scripts\python.exe tools\check_isolation.py --spawn --cleanup
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
npm.cmd --prefix frontend run smoke   # 本地生产构建浏览器冒烟（需 Chrome/Chromium，暂未接入 CI）
```

对应的 GitHub Actions 轻量工作流见 [`.github/workflows/ci.yml`](../../.github/workflows/ci.yml)（PR 与合入默认分支后的手动触发，只读权限、无密钥、无部署；首次依赖安装可联网，测试阶段禁用真实模型与权重下载）。

## 在线自检

离线回归之外，还有两件事需要在运行中的服务上验证：

- `.\.venv\Scripts\python.exe tools\check_isolation.py --base http://127.0.0.1:8000 --cleanup`：针对已启动本地后端的真实 HTTP 登录门槛、跨账号读写 404 与旧接口 410 检查（日常离线复验优先用上面的 `--spawn --cleanup`）；
- 人工/浏览器走查：未登录访问业务路径重定向至 `/login?next=...`、登录后回跳、工具页切换返回 `/` 保留聊天状态、模型不可用时结束本轮并在消息框外显示错误、窄屏首屏保留主输入框与 AI 生成标识。

这些回归检查的是**软件契约**与固定输入下的状态，不代表真实病例或模型的临床验证。临床解释质量与建议适用性仍需专业复核。
