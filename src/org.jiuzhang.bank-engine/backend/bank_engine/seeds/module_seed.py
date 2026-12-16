"""高中数学模块种子：v18 引入，v21 按高考题型板块定稿，共 10 条。

模块是学科维度的平级字典，一个模块下挂多个题干（stems.module_id 外键）；
行元组顺序为 id / code / name / sort_order / subject_id，不塞任何嵌套结构。
v21 起旧 18 条教材式模块整体作废，这 10 条与 migrate_v21.MODULE_ROWS 逐字一致。
"""

from __future__ import annotations

SUBJECT_MATH_ID = 2

# id / code / name / sort_order / subject_id
MODULE_ROWS: tuple[tuple[int, str, str, int, int], ...] = (
    (1, "set_logic", "集合与常用逻辑用语", 1, SUBJECT_MATH_ID),
    (2, "function_derivative", "函数与导数", 2, SUBJECT_MATH_ID),
    (3, "trigonometry", "三角函数与解三角形", 3, SUBJECT_MATH_ID),
    (4, "plane_vector", "平面向量", 4, SUBJECT_MATH_ID),
    (5, "sequence", "数列", 5, SUBJECT_MATH_ID),
    (6, "inequality", "等式与不等式", 6, SUBJECT_MATH_ID),
    (7, "solid_geometry", "立体几何", 7, SUBJECT_MATH_ID),
    (8, "analytic_geometry", "解析几何", 8, SUBJECT_MATH_ID),
    (9, "probability_stats", "计数原理与概率统计", 9, SUBJECT_MATH_ID),
    (10, "complex_number", "复数", 10, SUBJECT_MATH_ID),
)
