# backend/tools

后端本地数据工具。使用项目虚拟环境运行，各工具的工作目录和资产要求见下文。

## 语料覆盖矩阵

按「病种 × 方面」统计条款覆盖、可支撑该方面的材料类型、审核状态与对应评估病例，并列出缺口。数据来自 `modules/knowledge` 的语料加载与元数据解释，只读，不修改语料。

```powershell
# 在仓库根目录运行
.\.venv\Scripts\python.exe backend\tools\corpus_coverage.py --write docs\语料覆盖矩阵.md
```

不带 `--write` 时输出 Markdown；`--json` 输出机器可读统计。覆盖数只反映条款级元数据，不能替代原文核对与专业复核。新增或更新条款后应重新生成，并运行检索回归。

## 患者科普检索评测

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

## 第二层眼底研究

在 `backend/` 运行 `python -m tools.fundus_research`。推理使用校验过的本地 FLAIR 权重。模型资产、数据清单和对照运行方式见[眼底研究推理](../modules/fundus_research/README.md)。
