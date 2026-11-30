# 知识检索

知识库为患者对话提供带出处的症状与病因科普，也用于离线评估。固定术语说明有独立的出处。分级、时限、去向与自护条件由 [`modules/chat`](../chat/README.md) 的规则给出。

`retrieval.py` 为 [corpus/](../../data/knowledge/corpus/) 下的文章、主图谱中的条款和独立指南建立同一份基础语料索引。后端通过 `RAG_MODE` 选择 BM25 关键词检索、向量检索或混合检索；默认 `hybrid` 使用 Reciprocal Rank Fusion 合并排名，再应用来源上限与语言配额。

- `service.py` 的 `retrieve_patient_education()` 对有公开出处的患者教育症状与病因条款使用本地 BM25。患者聊天使用 `RAG_ENABLED`、`RAG_TOP_K` 和 `RAG_MIN_SCORE`，无需下载向量模型。`get_retriever()` 与 `retrieve_with_status()` 用于通用检索，后者返回 `found` / `empty` / `disabled` / `error`。
- `metadata.py` 解释条款级材料类型、审核状态、主题与适用条件，被检索与覆盖统计共用。
- `models.py` 定义证据相关的数据结构。
- 通过向量通道时，默认使用 `intfloat/multilingual-e5-small`，首次运行可能下载权重。配置 `RAG_MODE=bm25` 可单独调试关键词召回。
- `report_focus.py` 的文件名是历史遗留，现在只承担**来源的病种归属**（`source_diseases` / `matches_disease`）与检索主题词。患者端不按病种出报告，但没有这层归属时，糖尿病视网膜病变的条款会被塞进青光眼相关问题的解释里。

## 向量存储

chromadb 的 `PersistentClient` 在 Windows 上无法打开持久化路径，因此 `chroma_store.py` 采用「Chroma 内存索引 + 本地快照」：每条记录同时保存向量、原文与出处元数据，快照文件是 `passages.json` 与 `vectors.npy`，语料变化时按 id 增量同步，重启复用快照。`RAG_VECTOR_STORE_PATH` 指定快照目录，设为空字符串可在每次启动时在内存里重新编码。

`RAG_VECTOR_REVISION` 默认 `main`，可固定为模型提交版本；替换本地模型权重时应同时改这个值。语料更新后需重启后端，当前没有自动热更新。

## 条款元数据

语料 JSON 兼容旧文件：没有下列字段时按「未登记」处理，不自动提升为已审核。新增或更新条款时建议显式登记。

| 层级 | 字段 | 说明 |
| --- | --- | --- |
| 来源 | `material_type` | `guideline` / `consensus` / `expert_consensus` / `systematic_review` / `case_report` / `patient_education` / `reference_text` |
| 来源 | `review_status` | `verified` / `pending` / `draft`；缺失为 unknown |
| 来源或条款 | `disease` | 字符串或列表；空表示沿用来源登记 |
| 条款 | `topic` | 问题主题之一；缺失时按小节名推断，仅用于覆盖统计 |
| 条款 | `applicability` | `population` / `region` / `care_stage` / `preconditions` / `exclusions` |
| 条款 | `chinese_summary` / `context` | 可选的中文摘要与必要上下文 |

`corpus.py` 在加载时校验这些字段并计算正文 `content_hash`；非法取值会使该文件被跳过并记录日志。检索结果带 `material_type`、`review_status`、`applicability_unknown` 与 `content_hash`。

材料类型决定它能支撑哪类问题：诊疗主题要求指南、共识或综述，患者教育材料只能支撑通俗解释。只有**明确矛盾**时才排除条款（人群、阶段或地区与筛选冲突）；条款写明的前提与例外、以及无法在筛选里核实的适用条件，记为 `applicability_unknown` 随证据保留，标为「未核实（不能默认满足）」。采纳规则集中在 `metadata.clause_fit`，检索筛选与覆盖矩阵共用同一套判断。

`backend/tools/corpus_coverage.py` 按「病种 × 方面」生成[语料覆盖矩阵](../../../docs/语料覆盖矩阵.md)。

草稿语料（标题带「示例语料」的 `glaucoma-*.md`）参与检索，命中时带 `draft: true` 与 `review_status=draft`，不冒充权威原文。有正式条款替代的副本应退出索引（NEI 的 AMD 主题已由 `guidelines/nei-amd.json` 收录，故排除 `macular-degeneration-nei.md`）。

语料用于演示证据召回与引用。检索分数只表示所用通道的相关性，医学判断需另行验证。更换语料或向量模型后，应重新检查阈值与启动自检。

> 当前语料下的启动自检会提示 `RAG_LANG_GATE` 余量偏小（相关 0.967 / 无关 0.874 / gate 0.89，余量 0.016 < 容差 0.023），并建议改为 0.92。这说明标定值与现有语料已经不同步：正式上线前应重新标定后再定值，而不是直接照抄建议值。默认值保持不变。

知识库还收录了美国国家眼科研究所（NEI）的 34 个公众教育主题，覆盖视网膜与玻璃体疾病、眼表与眼睑疾病、儿童与遗传性眼病、屈光和双眼视功能等。每条中文摘要保留原文章节、页面更新日期与美国公众教育适用范围，临床专家复核状态为待复核。 [NEI 眼病原文目录](https://www.nei.nih.gov/eye-health-information/eye-conditions-and-diseases)

## 增加指南

在 [guidelines](../../data/knowledge/corpus/guidelines/) 下按来源保存 JSON 文件。`corpus.py` 校验并读取正文与出处。`concepts`、`relations` 和每条证据的 `anchors` 均可省略；增加图谱信息时，锚点引用概念 ID，概念 ID 在主图谱（[ophthalmology-graph.json](../../data/knowledge/corpus/ophthalmology-graph.json)）中已存在时不要重新定义。条款 ID 必须全库唯一且稳定。

新增来源需在 `report_focus.SOURCE_DISEASES` 登记病种归属，或在条款级写 `disease`，否则会被当作通用条款进入所有问题的解释。

```json
{
  "schema_version": 1,
  "sources": {
    "source-id": {
      "title": "指南标题",
      "version": "版本或发布日期",
      "jurisdiction": "CN",
      "url": "https://example.org/original",
      "material_type": "guideline",
      "review_status": "pending",
      "disease": ["glaucoma"]
    }
  },
  "evidence": [{
    "id": "source-id-section-1",
    "source": "source-id",
    "section": "第一章第 1 条",
    "scope": "适用地区、人群和临床情境",
    "topic": "treatment",
    "applicability": {
      "population": "已确诊开角型青光眼患者",
      "care_stage": "treatment",
      "preconditions": "已建立结构与功能基线"
    },
    "text": "经原文核对的条款摘要"
  }]
}
```

示例地址需替换为真实原文。现有文件是针对所列章节的研究用摘要，临床专家复核状态为待复核。

## 图检索

`GRAPH_RAG_ENABLED=1` 时加载内置眼科图谱，与文本检索通道融合。患者端不提供图谱开关，它只按平台配置参与解释；患者不需要（也不应该）理解这个差异。

[后端说明](../../README.md) · [患者问询模块](../chat/README.md) · [离线测试](../../tests/README.md)
