"""项目内关键路径。基于本文件位置解析，避免依赖进程的工作目录。

领域数据的路径不放这里：语料与向量快照在 `modules/knowledge/paths.py`，
库文件在 `core/db.py` 的 `DB_PATH`。这里只留"整个后端"层面的定位。
"""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]  # <仓库根>/backend
