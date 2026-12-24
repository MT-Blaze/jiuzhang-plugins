"""A3 横版答题卡（ctexart）生成。

改编自 JudgePeach/math-question-bank 的 mathbank/paper_helper.py
``build_answer_sheet_latex``（AGPL-3.0-only，已修改）：保留 A3 横版、粉色圆角框、
黑色定位块、考生号 10×10 填涂格、注意事项与三栏解答题框；把参考里写死的
19 题坐标改为按题型/题量动态排布，并支持多页续框与自定义标题/字段。
"""

from __future__ import annotations

import math
from typing import Any

from .normalize import EXAM_19_STARTS, TYPE_LABELS

PINK = r"\definecolor{mycolor}{RGB}{255,50,165}"


def _escape(value: Any) -> str:
    replacements = {
        "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}",
        "&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_",
        "$": r"\textdollar{}", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}",
    }
    return "".join(replacements.get(char, char) for char in str(value or ""))


def _numbered(questions: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    sections = config["components"]["sections"]
    paper_type = config["paper_type"]
    number = 1
    grouped: dict[str, list[dict[str, Any]]] = {}
    if sections["enabled"]:
        for item in questions:
            q_type = str((item.get("question") or {}).get("type") or "solution")
            if q_type == "proof":
                q_type = "solution"
            grouped.setdefault(q_type, []).append(item)
        order = [q for q in sections["order"] if q in grouped]
        order += [q for q in grouped if q not in order]
    else:
        order = ["all"]
        grouped["all"] = list(questions)
    result = {"choice": [], "fill": [], "written": []}
    for q_type in order:
        group = grouped.get(q_type, [])
        if q_type != "all" and paper_type == "exam_19" \
                and sections["number_mode"] == "gaokao19" and q_type in EXAM_19_STARTS:
            number = EXAM_19_STARTS[q_type]
        for item in group:
            question = item.get("question") or {}
            entry = {"number": number, "score": int(item.get("score") or 0)}
            actual = str(question.get("type") or q_type)
            if actual in ("single_choice", "multiple_choice"):
                result["choice"].append(entry)
            elif actual == "fill_blank":
                result["fill"].append(entry)
            else:
                result["written"].append(entry)
            number += 1
    return result


def _corner_blocks() -> str:
    return r"""
\AddToShipoutPictureFG{%
  \begin{tikzpicture}[remember picture, overlay]
    \fill[black] ([xshift=0.7cm, yshift=0.6cm] current page.south west) rectangle ++(10mm, 6mm);
    \fill[black] ([xshift=13.9cm, yshift=0.6cm] current page.south west) rectangle ++(10mm, 6mm);
    \fill[black] ([xshift=27.1cm, yshift=0.6cm] current page.south west) rectangle ++(10mm, 6mm);
    \fill[black] ([xshift=-0.7cm, yshift=0.6cm] current page.south east) rectangle ++(-10mm, 6mm);
    \fill[black] ([xshift=-0.7cm, yshift=-0.6cm] current page.north east) rectangle ++(-10mm, -6mm);
    \fill[black] ([xshift=0.7cm, yshift=-0.6cm] current page.north west) rectangle ++(10mm, -6mm);
    \fill[black] ([xshift=13.9cm, yshift=-0.6cm] current page.north west) rectangle ++(10mm, -6mm);
    \fill[black] ([xshift=27.1cm, yshift=-0.6cm] current page.north west) rectangle ++(10mm, -6mm);
    \node at ([yshift=0.55cm]current page.south) [anchor=south] {\color{mycolor}\small\textbf{数学答题卡第\thepage 面（共\pageref{LastPage} 面）}};
  \end{tikzpicture}%
}
"""


def _candidate_grid(y_top: float) -> str:
    x0 = 0.9
    cellw = 0.55
    cellh = 0.42
    cols = 10
    rows = 10
    head_h = 0.55
    grid_w = cellw * cols
    grid_h = head_h + cellh * rows + 0.25
    y_bottom = y_top - grid_h
    parts = [
        f"\\draw[mycolor] ({x0:.2f},{y_top:.2f}) rectangle ({x0 + grid_w:.2f},{y_bottom:.2f});",
        f"\\draw[mycolor] ({x0:.2f},{y_top - head_h:.2f}) -- ({x0 + grid_w:.2f},{y_top - head_h:.2f});",
        f"\\node at ({x0 + grid_w / 2:.2f},{y_top - head_h / 2:.2f}) "
        "{\\footnotesize\\textbf{考\\hspace{0.6em}生\\hspace{0.6em}号}};",
        f"\\draw[mycolor] ({x0:.2f},{y_top - head_h - cellw:.2f}) -- ({x0 + grid_w:.2f},{y_top - head_h - cellw:.2f});",
    ]
    for col in range(1, cols):
        x = x0 + col * cellw
        parts.append(f"\\draw[mycolor] ({x:.2f},{y_top:.2f}) -- ({x:.2f},{y_bottom:.2f});")
    for col in range(cols):
        cx = x0 + (col + 0.5) * cellw
        parts.append(f"\\node at ({cx:.2f},{y_top - head_h - 0.2:.2f}) "
                     f"{{\\scriptsize\\textcolor{{mycolor}}{{{col}}}}};")
    for row in range(rows):
        cy = y_top - head_h - cellw - (row + 0.5) * cellh
        for col in range(cols):
            cx = x0 + (col + 0.5) * cellw
            parts.append(f"\\node at ({cx:.2f},{cy:.2f}) "
                         f"{{\\scriptsize\\textcolor{{mycolor}}{{{row}}}}};")
            bx = cx - 0.15
            parts.append(
                f"\\draw[mycolor] ({bx:.2f},{cy + 0.09:.2f}) -- ({bx - 0.16:.2f},{cy + 0.09:.2f}) "
                f"-- ({bx - 0.16:.2f},{cy - 0.11:.2f}) -- ({bx:.2f},{cy - 0.11:.2f});"
            )
            parts.append(
                f"\\draw[mycolor] ({bx + 0.30:.2f},{cy + 0.09:.2f}) -- ({bx + 0.46:.2f},{cy + 0.09:.2f}) "
                f"-- ({bx + 0.46:.2f},{cy - 0.11:.2f}) -- ({bx + 0.30:.2f},{cy - 0.11:.2f});"
            )
    return "\n".join(parts) + "\n"


def _notice_box(x: float, y: float, width: float, height: float, items: list[str]) -> str:
    body = "\\\\".join(
        f"{index + 1}．{_escape(item)}" for index, item in enumerate(items[:6])
    ) or "1．请按答题卡要求作答。"
    return (
        f"\\draw[mycolor, rounded corners=6pt] ({x:.2f},{y:.2f}) rectangle ++({width:.2f},{-height:.2f});\n"
        f"\\node[anchor=north west, text width={width - 0.4:.2f}cm, align=left, "
        f"font=\\fontsize{{7.5pt}}{{9pt}}\\selectfont] at ({x + 0.15:.2f},{y - 0.12:.2f}) "
        f"{{\\textbf{{注意事项：}}\\\\{body}}};\n"
    )


def _choice_box(x: float, y: float, width: float, numbers: list[int]) -> float:
    rows = max(1, math.ceil(len(numbers) / 12))
    groups = min(3, max(1, math.ceil(len(numbers) / 4)))
    row_gap = min(0.62, max(0.38, 2.1 / rows))
    height = 1.0 + rows * row_gap + 0.35
    items = []
    group_width = (width - 0.5) / max(groups, 1)
    for index, number in enumerate(numbers):
        row = index % rows
        group_index = index // (rows * 4)
        col = (index // rows) % 4
        gx = x + 0.35 + group_index * group_width
        yy = y - 0.95 - row * row_gap
        xx = gx + col * (group_width / 4.2)
        opt_nodes = []
        for opt_index, opt_label in enumerate(("A", "B", "C", "D")):
            ox = xx + 0.42 + opt_index * 0.55
            opt_nodes.append(
                f"\\node at ({ox:.2f},{yy:.2f}) "
                f"{{\\scriptsize\\textcolor{{mycolor}}{{{opt_label}}}}};"
            )
            bx = xx + 0.2 + opt_index * 0.55
            opt_nodes.append(
                f"\\draw[mycolor] ({bx:.2f},{yy + 0.14:.2f}) -- ++(-0.12,0) -- ++(0,-0.18) -- ++(0.12,0);"
                f"\\draw[mycolor] ({bx + 0.14:.2f},{yy + 0.14:.2f}) -- ++(0.12,0) -- ++(0,-0.18) -- ++(-0.12,0);"
            )
        items.append(
            f"\\node at ({xx:.2f},{yy:.2f}) {{\\small {number}}};" + "".join(opt_nodes)
        )
    return (
        f"\\draw[black] ({x:.2f},{y:.2f}) rectangle ++({width:.2f},{-height:.2f});\n"
        f"\\node[anchor=north west] at ({x + 0.15:.2f},{y - 0.12:.2f}) "
        f"{{\\small\\textbf{{一、选择题（共 {len(numbers)} 题）}}}};\n"
        + "\n".join(items) + "\n"
    ), height


def _fill_box(x: float, y: float, width: float, numbers: list[int]) -> float:
    height = 0.95 + len(numbers) * 0.55 + 0.25
    items = []
    for index, number in enumerate(numbers):
        yy = y - 1.0 - index * 0.55
        items.append(
            f"\\node[anchor=west] at ({x + 0.25:.2f},{yy:.2f}) {{\\small {number}.}};"
            f"\\draw[mycolor] ({x + 0.9:.2f},{yy - 0.05:.2f}) -- ++({width - 1.2:.2f},0);"
        )
    return (
        f"\\draw[black] ({x:.2f},{y:.2f}) rectangle ++({width:.2f},{-height:.2f});\n"
        f"\\node[anchor=north west] at ({x + 0.15:.2f},{y - 0.12:.2f}) "
        f"{{\\small\\textbf{{二、填空题（共 {len(numbers)} 题）}}}};\n"
        + "\n".join(items) + "\n"
    ), height


def _solution_box(x: float, y: float, width: float, height: float,
                  number: int | None, score: int | None, continuation: bool = False) -> str:
    label = ""
    if number is not None:
        label = f"{number}.（{score} 分）"
    elif continuation:
        label = "（续）"
    return (
        f"\\draw[mycolor, rounded corners=8pt] ({x:.2f},{y:.2f}) rectangle ++({width:.2f},{-height:.2f});\n"
        f"\\draw[black] ({x + 0.16:.2f},{y - 0.16:.2f}) rectangle ++({width - 0.32:.2f},{-height + 0.32:.2f});\n"
        f"\\node[anchor=north west] at ({x + 0.32:.2f},{y - 0.28:.2f}) {{\\small\\textbf{{{label}}}}};\n"
        f"\\node[text=mycolor, anchor=south] at ({x + width / 2:.2f},{y - height + 0.18:.2f}) "
        f"{{\\scriptsize 请在各题目的答题区域内作答，超出黑色矩形边框限定区域的答案无效}};\n"
    )


def _solution_pages(written: list[dict[str, Any]], per_page: int = 6) -> list[list[dict[str, Any]]]:
    pages = []
    for index in range(0, len(written), per_page):
        pages.append(written[index:index + per_page])
    return pages or [[]]


def build_answer_sheet(payload: dict[str, Any], *, collector: Any = None) -> str:
    config = payload["config"]
    sheet = config["components"]["answer_sheet"]
    questions = payload["questions"]
    title = payload["title"]
    exam_title = sheet.get("exam_title") or title or "普通高等学校招生全国统一考试"
    groups = _numbered(questions, config)
    choice_numbers = [entry["number"] for entry in groups["choice"]]
    fill_numbers = [entry["number"] for entry in groups["fill"]]
    written = groups["written"]
    fields = sheet.get("fields") or ["考场号", "座位号", "姓名", "班级"]
    field_tex = "\\hspace{0.5em}".join(
        f"{_escape(name)}：\\textcolor{{mycolor}}{{\\underline{{\\hspace{{1.6cm}}}}}}"
        for name in fields[:6]
    )
    lines = [
        r"\tracinglostchars=3\relax",
        r"\documentclass[UTF8,fontset=fandol,11pt,oneside]{ctexart}",
        r"\usepackage{amsmath,amssymb,graphicx}",
        r"\usepackage[export]{adjustbox}",
        r"\usepackage[a3paper,landscape,left=0.7cm,right=0.7cm,top=0.6cm,bottom=0.6cm]{geometry}",
        r"\usepackage{tikz,lastpage,eso-pic}",
        PINK,
        r"\pagestyle{empty}",
        _corner_blocks(),
        r"\begin{document}",
        r"\begin{tikzpicture}",
        r"\useasboundingbox (0,0) rectangle (39.2,28.25);",
        f"\\node[anchor=north] at (19.6,27.7) {{\\fontsize{{15pt}}{{15pt}}\\selectfont \\color{{mycolor}}\\textbf{{{_escape(exam_title)}}}}};",
        f"\\node[anchor=north] at (19.6,26.7) {{\\fontsize{{21pt}}{{21pt}}\\selectfont \\textbf{{{_escape(sheet['title'])}}}}};",
        f"\\node[anchor=north] at (19.6,25.85) {{{field_tex}}};",
        _candidate_grid(25.2),
        _notice_box(9.8, 25.2, 11.0, 5.0, sheet.get("notice_items") or []),
    ]
    # 题型框：左栏；解答题框：整页下方三栏。
    left_x, left_w = 0.8, 11.9
    cursor_y = 19.9
    if choice_numbers:
        box, height = _choice_box(left_x, cursor_y, left_w, choice_numbers)
        lines.append(box)
        cursor_y -= height + 0.35
    if fill_numbers:
        box, height = _fill_box(left_x, cursor_y, left_w, fill_numbers)
        lines.append(box)
        cursor_y -= height + 0.35
    if not choice_numbers and not fill_numbers:
        cursor_y = 14.0
    solution_top = min(10.6, max(5.0, cursor_y - 0.3))
    solution_height = (solution_top - 1.2 - 0.35) / 2.0
    pages = _solution_pages(written)
    first_page = pages[0]
    boxes_per_page = 6
    for index in range(boxes_per_page):
        col = index % 3
        row = index // 3
        bx = 0.8 + col * 12.65
        by = solution_top - row * (solution_height + 0.35)
        entry = first_page[index] if index < len(first_page) else None
        lines.append(_solution_box(
            bx, by, 12.35, solution_height,
            entry["number"] if entry else None,
            entry["score"] if entry else None,
            continuation=False,
        ))
    lines.append(r"\end{tikzpicture}")
    for page in pages[1:]:
        lines.append(r"\newpage")
        lines.append(r"\begin{tikzpicture}")
        lines.append(r"\useasboundingbox (0,0) rectangle (39.2,28.25);")
        lines.append(
            f"\\node[anchor=north] at (19.6,27.6) {{\\small\\textbf{{{_escape(sheet['title'])}（续）}}}};"
        )
        cell_h = (26.5 - 1.3 - 0.35) / 2.0
        for index in range(boxes_per_page):
            col = index % 3
            row = index // 3
            bx = 0.8 + col * 12.65
            by = 26.8 - row * (cell_h + 0.35)
            entry = page[index] if index < len(page) else None
            lines.append(_solution_box(
                bx, by, 12.35, cell_h,
                entry["number"] if entry else None,
                entry["score"] if entry else None,
                continuation=False,
            ))
        lines.append(r"\end{tikzpicture}")
    lines.append(r"\end{document}")
    return "\n".join(lines)


__all__ = ["build_answer_sheet"]
