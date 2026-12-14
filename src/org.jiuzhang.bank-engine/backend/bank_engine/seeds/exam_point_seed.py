"""考点种子占位：v26 已删除考点字典与知识点-考点桥表，常量恒为空。

历史数据在 2026-12-04 干净发版前已全量导出到本地 data/exports/，
不再随库分发；保留空常量只为兼容旧导入路径，运行时不写任何考点数据。
"""

from __future__ import annotations

# id / name / code / sort_order / subject_id / chapter_id / description
EXAM_POINT_ROWS: tuple[
    tuple[int, str, str, int, int, int | None, str | None], ...
] = ()
