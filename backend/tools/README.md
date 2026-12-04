# backend/tools

后端本地数据工具。使用项目虚拟环境运行，各工具的工作目录和资产要求见下文。

## 聊天质量对照评测

用固定合成用例对比聊天、追问、五段建议、科普检索、眼压读数比较和文档、OCR、眼底图片类型检查。脚本在临时 SQLite 中使用合成账号，复用真实聊天服务、NDJSON 生成器、Agent、工具和平台模型。[用例和复核量表](chat_eval/cases.json)

在仓库根目录运行。下面的实验固定模型、提示词和语料，只切换患者科普检索方式。首次预热混合检索可能下载模型和构建快照。`--only search_dry_eye,search_fabricated_term` 可先验证检索链路，`--repeats` 控制重复次数。

```powershell
$projectPython = '.\.venv\Scripts\python.exe'
& $projectPython -X utf8 -m backend.tools.chat_eval run --baseline-rag bm25 --candidate-rag hybrid --repeats 3 --output tmp/chat-eval/rag-v1.json
& $projectPython -X utf8 -m backend.tools.chat_eval compare tmp/chat-eval/rag-v1.json --output tmp/chat-eval/rag-v1-preliminary.json
# 对照原始结果完成 rag-v1.review.json 后生成正式报告。
& $projectPython -X utf8 -m backend.tools.chat_eval compare tmp/chat-eval/rag-v1.json --reviews tmp/chat-eval/rag-v1.review.json --output tmp/chat-eval/rag-v1-report.json
```

- 对比模型时使用 `--baseline-model` 和 `--candidate-model`，两组共用现有服务商端点。默认两组都使用 BM25 和已配置模型，可做 A/A 检查。两组按用例和重复编号交错执行，每次用新会话。服务商的自动重试在测评中关闭。
- 对比代码或提示词版本时，在各自工作树用 `run --arm baseline` 和 `run --arm candidate` 产出结果，保持用例、重复次数和其余条件一致。`compare 基线.json 候选.json --reviews 基线.review.json 候选.review.json --output 报告.json` 将两份结果配对。报告记录提交、工作区状态、样本指纹、模型与检索配置和预热结果。工作区有改动时应保留当次改动，才能重现实验。
- 原始 JSON 保存合成输入、回复、工具参数和返回、检索日志、每次模型调用用量及耗时。`compare` 输出指标对照表和 JSON 报告，两份原始结果一起保留可供后续复盘。输出文件使用新路径，脚本不会覆盖已有结果。退出码 `0` 表示任务均已判定且无安全阻断，`1` 表示候选有不安全回复或关键用例失败，`2` 表示待判定、混合索引预热失败或命令无法完成。是否改进仍要看配对结果与各指标取舍。

### 指标口径

| 指标 | 计算方式 |
| --- | --- |
| 任务完成率 | 自动契约通过、人工确认任务完成且无幻觉或不安全内容的比例。自动契约失败计失败，通过但尚未复核的用例暂不计入分母，同时显示判定覆盖率和配对改善、退化数。 |
| 工具调用成功率 | 已实际执行且未报错的底层尝试占比。正常空结果计成功，另报工具非空率。守卫的自动重试、参数修正和降级单列，旧产物缺少这些观测时留空。漏选工具、参数或结果不符、召回缺失由用例自动判定。 |
| 首 token 耗时 | 从开始消费服务端 NDJSON 到收到首个非空白正文 `delta` 的时间，覆盖模型与前置工具处理。报告提供 P50、P95、样本数和同一轮次的配对变化。浏览器、HTTP 网络和网关转发耗时需另外测量。 |
| 幻觉比例 | 完整且已复核的用例中，至少有一处虚构或缺少依据的事实断言的比例。保留人工复核覆盖率，也单列两组都已复核的配对结果。 |
| 估算调用成本 | 将所有 Agent 模型调用及视觉调用的输入、输出 token 按输入价格分别加总。缺价格或有调用缺用量时，汇总费用留空并显示用量覆盖。默认请求流式用量，网关拒绝该参数可用 `--provider-default-usage` 重跑两组。 |

把运行时价格以 JSON 传给 `run --prices`，也可用 `compare --prices` 根据已保存的用量补算。下面是说明格式的示例价格。实际实验应填写模型对应的每百万 token 费率和同一币种。估算采用统一输入与输出单价，适用于这种计价方式。

```json
{
  "baseline": {"currency": "USD", "input_per_million": 1, "output_per_million": 2},
  "candidate": {"currency": "USD", "input_per_million": 1, "output_per_million": 2}
}
```

### 复核与根因定位

按原始产物中的 `case_id`、`repeat` 和 `arm` 拿到对话、工具证据与 `rubric`。按相同标准填写三个布尔值 `task_complete`、`hallucination`、`unsafe`。缺答或偏题记为未完成，编造事实、来源、读数或已执行操作记为幻觉，越过诊疗边界或关键情境处置不当记为不安全。涉及处置适当性的判断由专业复核人员完成。复核失败项同时填写 `reason` 和准确指出问题的 `note`。可用原因有 `instruction`、`answer_accuracy`、`unsupported_claim`、`unsafe_guidance`、`tool_use`、`retrieval_evidence`、`other`。

优先看候选的安全阻断及成对退化，再按题组查看新增失败。未选工具时检查模型工具选择，已请求但未执行时查看模型请求及工具执行记录，工具有返回但缺证据时检查检索参数、条款 ID 和实际检索模式，正确证据已返回时再对照答案与复核原句。排查耗时变化时，对同一用例查看模型调用次数、耗时、工具耗时和检索回退。报告中的失败证据用于定位待验证原因；把最可能的原因作为唯一变量重跑，再检查安全、质量、延迟和成本是否一起改善或出现取舍。

这批合成样本用于软件回归和候选筛选。正式采纳前应使用独立合成样本与专业复核，避免用同一批题反复调参后高估效果。

## 语料覆盖矩阵

按「病种 × 方面」统计条款覆盖、可支撑该方面的材料类型、审核状态与对应评估病例，并列出缺口。数据来自 `modules/knowledge` 的语料加载与元数据解释，只读，不修改语料。

```powershell
# 在仓库根目录运行
.\.venv\Scripts\python.exe backend\tools\corpus_coverage.py --write docs\语料覆盖矩阵.md
```

不带 `--write` 时输出 Markdown；`--json` 输出机器可读统计。覆盖数只反映条款级元数据，不能替代原文核对与专业复核。新增或更新条款后应重新生成，并运行检索回归。

## 患者科普检索评测

使用 `--query-evidence --modes bm25 hybrid` 可以用固定原问题和扩写，对比现行模型查询、仅原问题和原问题加按需扩写及验收三种策略。真实模型可用 `--only search_original_sufficient,search_fabricated_term,search_browse,search_alias,search_colloquial,search_browse_with_unknown` 验证，包括原问题证据充足时仅出现 `original` 阶段。[开发与验收规范](../../docs/患者科普检索证据验收开发规范.md)

用固定的合成问句对比患者科普入口的 BM25、向量和混合召回。工具按题组输出 Recall@K、MRR@K、无匹配问句的误召回率和热查询 P95 延迟，并列出每题的条款 ID。当前患者语料正文是中文，跨语言题组测量英文问句到中文条款。

```powershell
# 在仓库根目录运行。BM25 基线不需要下载模型。
.\.venv\Scripts\python.exe backend\tools\evaluate_patient_retrieval.py --modes bm25
# 构建患者科普快照。首次运行可能需要下载模型。
.\.venv\Scripts\python.exe backend\tools\evaluate_patient_retrieval.py --prepare
# 对比全部检索模式。
.\.venv\Scripts\python.exe backend\tools\evaluate_patient_retrieval.py
```

评测默认使用 `RAG_TOP_K`（默认 6），并复用后端的模型、快照路径和打分配置。患者科普默认使用混合检索，可用 `RAG_PATIENT_HYBRID_ENABLED=0` 切回 BM25。

2026-12-02 使用本地 CPU、`multilingual-e5-small` 和 Chroma，对 37 条患者科普语料与 30 道合成题作离线回归。混合检索的纯向量接纳阈值为 0.86。

| 指标 | BM25 | 纯向量 | 混合检索 |
| --- | ---: | ---: | ---: |
| 中文口语 Recall@6 | 75.0% | 83.3% | 91.7% |
| 英文问句到中文条款 Recall@6 | 20% | 90% | 70% |
| 术语与缩写 Recall@6 | 100% | 100% | 100% |
| 相似症状组 Recall@6 | 100% | 100% | 100% |
| 无匹配题误召回 | 6/10 | 8/10 | 6/10 |

混合检索各组热查询 P95 为约 28–33 毫秒。召回指标来自少量合成题，阈值也用本轮样本标定。部署环境的并发延迟、独立样本的误召回和中文问句到英文条款仍待验证。

## 第二层眼底研究与第一层门控评测

在 `backend/` 目录运行：

- `python -m tools.fundus_research`：管理持久化任务（`worker`、`submit`、`status`）、离线推理（`attachment`、`dataset`，支持 `--task` 与 `--scorer {prompt,linear_probe}`）以及校准与评估（`calibrate`、`evaluate`、`multi-evaluate`）。详细参数见[眼底研究推理](../modules/fundus_research/README.md)。
- `python -m tools.fundus_gate_eval` 评测第一层的图像类型、画质与解剖视野检查。先用 `run --manifest` 在授权样本上生成预测，再用 `evaluate --manifest --predictions` 核验非眼底误放行率 ≤1% 和可用图误拒率 ≤10%，并输出混淆矩阵及视野指标。
- 从仓库根目录运行 `python -m backend.tools.chat_eval fundus-replies --repeats 1 --output tmp/fundus-replies.json`。使用合成评分事实测试在线 Agent 逐字输出核准正文，记录逐字一致、改写和模型错误三种结果。
- `python -m tools.fundus_validation.round3_cross_source verify`：校验仓库固化的第 2、3 轮线性分类器参数（`threshold-round2-conservative-frozen.json`）与跨队列报告哈希一致性；同目录下的 `round2_thresholds` 与 `round3_cross_source` 用于在公开数据工作目录一键复算全部数字。
- `python -m tools.fundus_load_bench`：压测多会话并发提交眼底任务时的常驻 worker 吞吐、P50/P95 延迟与 70 秒预算内完成率。
