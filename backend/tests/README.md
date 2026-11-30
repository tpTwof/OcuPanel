# 后端回归测试

全部离线运行：不加载向量模型、不调用真实模型、不读写仓库里的 `ocupanel.db`。`support.py` 提供临时数据库、外部服务隔离与账号夹具。

```powershell
# 仓库根目录
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests

# 只跑患者端
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_chat_*.py"
```

## 患者端

| 文件 | 覆盖内容 |
| --- | --- |
| `test_chat_signals.py` | 症状识别：否定作用域、既往时间与就诊对象、眼别与冲突、急症选项、结构化回答优先级 |
| `test_chat_triage.py` | 分级：8 条急症、15 条加急、自护门槛、咨询类下限、眼别冲突护栏、规则目录完整性 |
| `test_chat_flow.py` | 服务流程：匿名会话与密钥、登录会话与历史、追问与复评、资料核对、提醒、摘要、导出、删除、降级 |
| `test_chat_dialogue.py` | 流式对话与摘要、显式建议、急症普通消息、模型补问选择、幂等重试、版本与来源、纠正与跨窗引用 |
| `test_chat_routes.py` | HTTP 契约：匿名入口、问询重命名和删除、跨账号与匿名密钥 404、旧接口 410、账号面收敛 |
| `test_platform_llm.py` | 通过模拟 HTTP 响应验证 LangChain 文本与结构化动作自检，以及真实流式片段触发进度。覆盖脱敏、超时和退出码 |
| `test_account_settings.py` | 昵称和头像管理、账号隔离、旧库迁移、改密与其他令牌失效 |
| `test_eye_records.py` | 儿童成长册：医疗资料收集开关、监护人同意、跨账号和跨孩子访问、重试及删除后的打印校验 |
| `test_eye_health_archive.py` | 眼健康档案的本人同意、成员隔离、时间线与对照、历史修订、并发幂等、删除及存量成长册兼容 |
| `test_visit_prep.py` | 就诊准备单：账号隔离、分页、授权、并发版本、创建重试、删除与收集开关 |

几个刻意钉死的安全性质：

- **急症不降级**：`test_denials_cannot_cancel_reported_red_flag` 固定"报告过的症状不会被同句的否认抵消"；`test_old_report_cannot_lower_emergency` 固定旧报告不参与定级。
- **急症不依赖外部服务**：`test_emergency_never_calls_the_model` 用会计数的假模型证明急症卡不走模型；`StaticGuideTests` 证明静态清单在没有任何配置时仍可用。
- **自护必须逐项否认**：`test_self_care_requires_all_denials` 与 `test_unknown_answer_is_not_a_denial` 固定"不清楚"不算否认。
- **人群与对象不套用成人自护**：`test_child_never_gets_adult_self_care`、`ocu-ur-011/012/013/014` 用例。
- **访问控制**：错误的 `X-Patient-Key`、缺失密钥、跨账号一律 404，不区分"不存在"和"不是你的"。
- **旧接口真的没了**：`RetiredEndpointTests` 断言 `/api/chat/*`、`/api/report-jobs`、`/api/screening/*`、`/api/account/llm*` 返回 410——留着一条旁路就绕过了患者安全规则。

## 知识与语料

| 文件 | 覆盖内容 |
| --- | --- |
| `test_corpus_metadata.py` | 条款元数据：缺失字段不自动变成"已审核"，患者教育材料不能支撑诊疗主题，条款级病种优先，`clause_fit` 只把明确矛盾判为不可用 |
| `test_graphrag.py` | 图检索与文本检索：图谱构建、概念路径召回、向量缓存与语言配额 |

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s backend/tests -p test_corpus_metadata.py
.\.venv\Scripts\python.exe backend\tools\corpus_coverage.py --write docs\语料覆盖矩阵.md
```

## 在线自检

离线回归之外，还有两件事只能在运行中的服务上验证：

- `python tools/check_isolation.py`：真实 HTTP 的账号隔离与匿名密钥检查（含旧接口 410）；
- 人工走查：断网时首屏仍显示急症清单、未登录能出急症卡、旧版非急症解释不可用时有 `degraded` 提示且行动保持一致。

这些回归检查的是**软件契约**与固定输入下的状态，不代表真实病例或模型的临床验证。临床解释质量与建议适用性仍需专业复核。
