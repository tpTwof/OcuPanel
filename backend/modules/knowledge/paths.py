"""知识数据的路径。

语料是数据而不是代码，放在 `backend/data/knowledge/`，与检索代码
（`backend/modules/knowledge/`）分开：改语料不需要动模块目录，审阅时也不会
和 .py 混在一起。

- `corpus/`：可审阅的 Markdown 与指南 JSON；
- `.cache/chroma/`：可重建的向量快照，患者科普使用独立子目录。
"""

from __future__ import annotations

from pathlib import Path

# <仓库根>/backend/data/knowledge
DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "knowledge"
CORPUS_DIR = DATA_DIR / "corpus"
VECTOR_STORE_DIR = DATA_DIR / ".cache" / "chroma"
