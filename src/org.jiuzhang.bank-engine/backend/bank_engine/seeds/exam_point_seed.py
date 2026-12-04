"""全学科考点种子：2026-12-04 干净发版起考点数据整体下线，种子恒为空。

考点字典（dim_exam_points）与知识点-考点桥表（knowledge_exam_map）不再随库
分发；表结构与运行时 API 保留，既有老师库由升级路径原样保留，不重灌种子。
"""

from __future__ import annotations

# id / name / code / sort_order / subject_id / chapter_id / description
EXAM_POINT_ROWS: tuple[
    tuple[int, str, str, int, int, int | None, str | None], ...
] = ()
