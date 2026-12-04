"""高中数学模块种子：v18 新增模块层，供讲义按模块选节。

模块是学科维度的平级字典，一个模块下挂多个题干（``stems.module_id``）；
行元组顺序为 id / code / name / sort_order / subject_id，不塞任何嵌套结构。
"""

from __future__ import annotations

SUBJECT_MATH_ID = 2

# id / code / name / sort_order / subject_id
MODULE_ROWS: tuple[tuple[int, str, str, int, int], ...] = (
    (1, "set_logic", "集合与常用逻辑", 1, SUBJECT_MATH_ID),
    (2, "function_concept", "函数概念与性质", 2, SUBJECT_MATH_ID),
    (3, "elementary_function", "基本初等函数", 3, SUBJECT_MATH_ID),
    (4, "function_derivative", "函数与导数", 4, SUBJECT_MATH_ID),
    (5, "trigonometry", "三角函数", 5, SUBJECT_MATH_ID),
    (6, "triangle_solution", "解三角形", 6, SUBJECT_MATH_ID),
    (7, "plane_vector", "平面向量", 7, SUBJECT_MATH_ID),
    (8, "sequence", "数列", 8, SUBJECT_MATH_ID),
    (9, "inequality", "不等式", 9, SUBJECT_MATH_ID),
    (10, "solid_geometry", "立体几何", 10, SUBJECT_MATH_ID),
    (11, "line_circle", "直线与圆", 11, SUBJECT_MATH_ID),
    (12, "conic_section", "圆锥曲线", 12, SUBJECT_MATH_ID),
    (13, "conic_comprehensive", "圆锥曲线综合", 13, SUBJECT_MATH_ID),
    (14, "counting_principle", "计数原理", 14, SUBJECT_MATH_ID),
    (15, "probability", "概率", 15, SUBJECT_MATH_ID),
    (16, "statistics", "统计", 16, SUBJECT_MATH_ID),
    (17, "complex_number", "复数", 17, SUBJECT_MATH_ID),
    (18, "new_definition", "新定义与结构不良", 18, SUBJECT_MATH_ID),
)
