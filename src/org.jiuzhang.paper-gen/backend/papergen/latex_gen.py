"""exam-zh LaTeX 文档生成（学生版 / 解析版 / 答案原位版 / 集中答案版）。

改编自 JudgePeach/math-question-bank 的 mathbank/paper_helper.py
（AGPL-3.0-only，已修改）：保留 exam-zh 版式、绝密卷头、注意事项、19 题固定起点、
解答题留白与页脚占位；按本项目组件模板全参数（边距/字体/字号行距/答案方式/
页眉页脚）重写，并支持契约 3.2 一题多解与独立集中答案附录。
"""

from __future__ import annotations

import re
from typing import Any

from . import latex_content as content
from .normalize import (
    DEFAULT_SECTION_LABELS,
    EXAM_19_STARTS,
    SECTION_ORDER,
    SOLUTION_LINE_CM,
    TYPE_LABELS,
    TYPE_SHORT_LABELS,
)

AUTO_PACKAGES = (
    r"\usepackage{amsmath,mathtools,cancel,cases,mhchem,siunitx,extarrows}",
    r"\usepackage{array,booktabs,tabularx,longtable,multirow,makecell,diagbox,colortbl,tabularray,threeparttable}",
    r"\UseTblrLibrary{booktabs}",
    r"\usepackage{caption}",
    r"\usepackage{wrapfig}",
    r"\usepackage{graphicx}",
    r"\usepackage{lastpage}",
    r"\usepackage[export]{adjustbox}",
)


def _escape_plain(value: str) -> str:
    replacements = {
        "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}",
        "&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_",
        "$": r"\textdollar{}", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}",
    }
    return "".join(replacements.get(char, char) for char in str(value or ""))


def _font_size(typo: dict[str, Any], role: str) -> str:
    size = typo.get(f"{role}_size", 10.5)
    leading = typo.get(f"{role}_leading", 16.0)
    return rf"\fontsize{{{size:g}bp}}{{{leading:g}bp}}\selectfont"


def _foot_content(text: str) -> str:
    raw = str(text or "").replace("{page}", ";").replace("{pages}", ";")
    parts = raw.split(";")
    if len(parts) > 3:
        parts = parts[:3]
    return ";".join(parts)


def _footer_fancy_tex(text: str) -> str:
    raw = str(text or "")
    if "{page}" not in raw and "{pages}" not in raw:
        return _escape_plain(raw) or r"\thepage"
    before, _, rest = raw.partition("{page}") if "{page}" in raw else ("", "", raw)
    if "{pages}" in rest:
        middle, _, after = rest.partition("{pages}")
    else:
        middle, after = rest, ""
    return (_escape_plain(before) + r"\thepage" + _escape_plain(middle)
            + r"\pageref{LastPage}" + _escape_plain(after))


def _has_tikz(payload: dict[str, Any]) -> bool:
    for item in payload.get("questions") or []:
        question = item.get("question") or {}
        texts = [str(question.get("stem") or ""), str(question.get("solution") or "")]
        for entry in question.get("solutions") or []:
            if isinstance(entry, dict):
                texts.append(str(entry.get("content") or ""))
        for entry in question.get("images") or []:
            if isinstance(entry, dict):
                texts.append(str(entry.get("tikz_code") or ""))
        if any("tikzpicture" in text or "tkzpicture" in text for text in texts):
            return True
    return False


def _section_groups(items: list[dict[str, Any]], config: dict[str, Any]) -> list[tuple[str, list[dict[str, Any]]]]:
    sections = config["components"]["sections"]
    if not sections["enabled"]:
        return [("all", list(items))]
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        q_type = str((item.get("question") or {}).get("type") or "solution")
        if q_type == "proof":
            q_type = "solution"
        grouped.setdefault(q_type, []).append(item)
    order = [q_type for q_type in sections["order"] if q_type in grouped]
    for q_type in grouped:
        if q_type not in order:
            order.append(q_type)
    return [(q_type, grouped[q_type]) for q_type in order]


def _section_header(q_type: str, items: list[dict[str, Any]], config: dict[str, Any],
                    paper_type: str) -> str:
    sections = config["components"]["sections"]
    labels = sections["labels"]
    label = labels.get(q_type) or TYPE_LABELS.get(q_type, q_type)
    count = len(items)
    scores = [int(item.get("score") or 0) for item in items]
    total = sum(scores)
    unit = scores[0] if scores else 0
    long_style = paper_type in ("exam", "exam_19") and sections["show_description"]
    if long_style:
        if q_type == "single_choice":
            return (f"{label}：本题共 {count} 小题，每小题 {unit} 分，共 {total} 分。\n"
                    "  在每小题给出的四个选项中，只有一项是符合题目要求的。")
        if q_type == "multiple_choice":
            return (f"{label}：本题共 {count} 小题，每小题 {unit} 分，共 {total} 分。\n"
                    "  在每小题给出的四个选项中，有多项符合题目要求。\n"
                    f"  全部选对的得 {unit} 分，部分选对的得部分分，有选错的得 0 分。")
        if q_type == "fill_blank":
            return f"{label}：本题共 {count} 小题，每小题 {unit} 分，共 {total} 分。"
        return (f"{label}：本题共 {count} 小题，共 {total} 分。"
                "解答应写出文字说明、证明过程或演算步骤。")
    if label == DEFAULT_SECTION_LABELS.get(q_type):
        short = TYPE_SHORT_LABELS.get(q_type, label)
    else:
        short = label
    if sections["show_scores"]:
        return f"{short}（本题共 {count} 小题，共 {total} 分）"
    return f"{short}（共 {count} 小题）"


def _candidate_latex(config: dict[str, Any]) -> list[str]:
    candidate = config["components"]["candidate"]
    if not candidate["enabled"]:
        return []
    fields = candidate["fields"] or ["姓名", "班级", "考号"]
    blanks = [rf"{_escape_plain(name)}：\underline{{\hspace{{2.2cm}}}}" for name in fields]
    lines = [r"\begin{center}"]
    if candidate["layout"] == "block":
        for blank in blanks:
            lines.append("  " + blank + r"\par")
    else:
        lines.append("  " + r"\qquad ".join(blanks))
    lines.append(r"\end{center}")
    lines.append("")
    return lines


def _notice_latex(config: dict[str, Any]) -> list[str]:
    notice = config["components"]["notice"]
    if not notice["enabled"]:
        return []
    items = notice["items"] or []
    if not items:
        return []
    lines = [r"\begin{notice}"]
    for item in items:
        lines.append("  \\item " + _escape_plain(item))
    lines.extend([r"\end{notice}", ""])
    return lines


def _exam_info_latex(config: dict[str, Any], count: int, total_score: int,
                     paper_type: str) -> list[str]:
    cover = config["components"]["cover"]
    if paper_type not in ("exam", "exam_19") or not cover["show_exam_info"]:
        return []
    minutes = int(cover.get("minutes") or 120)
    return [
        r"\begin{center}",
        f"    本试卷共 \\pageref{{LastPage}} 页，{count} 题。全卷满分 {total_score} 分。"
        f"考试用时 {minutes} 分钟。",
        r"\end{center}",
        "",
    ]


def _preamble(config: dict[str, Any], doc_title: str, has_tikz: bool,
              show_answer_inplace: bool) -> list[str]:
    typo = config["typography"]
    page = config["page"]
    fonts = config["fonts"]
    components = config["components"]
    footer = components["page_footer"]
    header = components["page_header"]
    lines = [
        r"\let\stop\empty",
        r"\tracinglostchars=3",
        r"\PassOptionsToPackage{CJKmath=true}{xeCJK}",
        rf"\documentclass[fontset={fonts['cjk']}]{{exam-zh}}",
        *AUTO_PACKAGES,
        r'\AtBeginDocument{\Umathcode"FF08=4 0 "0028\relax\Umathcode"FF09=5 0 "0029\relax'
        r'\Udelcode"FF08=0 "0028\relax\Udelcode"FF09=0 "0029\relax}',
        r"\providecommand{\bm}[1]{\symbf{#1}}",
        r"\providecommand{\wideparen}[1]{\overparen{#1}}",
        r"\providecommand{\widearc}[1]{\overparen{#1}}",
        r"\providecommand{\degree}{\ensuremath{{}^\circ}}",
        r"\providecommand{\celsius}{\ensuremath{{}^\circ\mathrm{C}}}",
        r"\providecommand{\perthousand}{\ensuremath{\mathord{\text{\textperthousand}}}}",
        r"\providecommand{\permil}{\perthousand}",
        r"\graphicspath{{images/}{./}}",
    ]
    if has_tikz:
        lines.extend([
            r"\usepackage{tikz}",
            r"\usetikzlibrary{patterns,calc,positioning,intersections,arrows,"
            r"shapes.geometric,through,decorations.pathmorphing,arrows.meta,quotes,"
            r"mindmap,shapes.symbols,shapes.arrows,automata,angles,3d,trees,shadows,"
            r"shapes.callouts,decorations.pathreplacing,decorations.markings}",
        ])
    lines.extend([
        r"\newlength{\mathbankgap}",
        r"\newcommand{\mathbanksolutionspace}[1]{\par\begingroup\dimen0=#1\relax"
        r"\loop\ifdim\dimen0>0pt\dimen2=.25cm\relax"
        r"\ifdim\dimen0<\dimen2\dimen2=\dimen0\fi"
        r"\nointerlineskip\vbox to\dimen2{\vfil}\penalty0"
        r"\advance\dimen0 by-\dimen2\repeat\endgroup}",
        rf"\AtEndPreamble{{\geometry{{paper=a4paper,top={page['margin_top']}cm,"
        rf"bottom={page['margin_bottom']}cm,left={page['margin_left']}cm,"
        rf"right={page['margin_right']}cm}}}}",
        r"\examsetup{",
        "  page/size=a4paper,",
        rf"  title/title-format={{\rmfamily\bfseries{_font_size(typo, 'title')}}},",
        rf"  title/subject-format={{\rmfamily\mdseries{_font_size(typo, 'subject')}}},",
        r"  title/top-sep=0pt,",
        r"  title/bottom-sep=-6bp,",
        r"  paren/show-paren=true,",
        rf"  paren/show-answer={'true' if show_answer_inplace else 'false'},",
        rf"  fillin/show-answer={'true' if show_answer_inplace else 'false'},",
        r"  solution/show-solution=show-stay,",
        rf"  font      = {fonts['latin']},",
        rf"  math-font = {fonts['math']},",
        r"  fillin/width=1.5cm,",
        r"  fillin/no-answer-type=none,",
    ])
    if footer["enabled"] and footer["text"]:
        lines.append("  page/show-foot=true,")
        lines.append(rf"  page/foot-content={{{_escape_plain(_foot_content(footer['text']))}}},")
    else:
        lines.append("  page/show-foot=false,")
    if header["enabled"] and header["text"]:
        lines.append("  page/show-head=true,")
        lines.append("  page/head-content={\\small " + _escape_plain(header["text"]) + "},")
    else:
        lines.append("  page/show-head=false,")
    lines.extend([
        "}",
        # 选项排版：列间距固定 4pt、最多 4 列；列数由 exam-zh 按当前 \linewidth 自动 4→2→1。
        r"\setchoices{column-sep=4pt,max-columns=4}",
        rf"\ctexset{{section/format={{\rmfamily\bfseries{_font_size(typo, 'section')}}}}}",
        r"\everymath{\displaystyle}",
    ])
    lines.extend([
        rf"\title{{{doc_title}}}",
        r"\subject[2.3em]{" + _escape_plain(components["cover"]["subject"]) + "}",
        "",
        r"\begin{document}",
        r"\raggedbottom",
        _font_size(typo, "body"),
        "",
    ])
    if not components["cover"]["enabled"]:
        # 卷头组件关闭：不排标题区，仅保留正文（试卷名仍体现在导出文件名里）。
        lines = [line for line in lines if not line.startswith("\\title{") and not line.startswith("\\subject[")]
    return lines


def _written_space_latex(item: dict[str, Any], config: dict[str, Any]) -> str:
    area = config["components"]["answer_area"]
    if not area["enabled"] or not area["show_space"]:
        return ""
    lines = item.get("solution_space_lines")
    if lines is not None:
        cm = float(lines) * SOLUTION_LINE_CM
    else:
        value = item.get("solution_space_cm")
        if value is None:
            value = area["solution_space_cm"]
        cm = float(value or 0.0)
    if cm <= 0:
        return ""
    return rf"\mathbanksolutionspace{{{cm:.2f}cm}}"


def _question_latex(item: dict[str, Any], config: dict[str, Any],
                    collector: content.FigureCollector, *, include_answers: bool,
                    inplace: bool, show_points: bool) -> list[str]:
    question = item.get("question") or {}
    q_type = str(question.get("type") or "solution")
    images = question.get("images") if isinstance(question.get("images"), list) else []
    written = q_type in content.WRITTEN_TYPES
    override = item.get("content_override")
    stem = content.stem_with_answer_slot(
        question, images, collector, inplace=inplace,
        content_override=override if isinstance(override, str) else None,
    )
    lines: list[str] = []
    if written:
        points = f"[points = {int(item.get('score') or 0)}]" if show_points else ""
        lines.append(rf"\begin{{problem}}{points}")
        lines.append(stem)
        lines.append(r"\end{problem}")
    else:
        lines.append(r"\begin{question}")
        lines.append(stem)
        choices = content.build_choices(question, images, collector)
        if choices:
            lines.append(choices)
        lines.append(r"\end{question}")
    if include_answers:
        body = content.solution_body_latex(question, images, collector)
        lines.append(r"\begin{solution}")
        lines.append(body if body.strip() else "暂无答案与解析。")
        lines.append(r"\end{solution}")
    elif written:
        space = _written_space_latex(item, config)
        if space:
            lines.append(space)
    return lines


def _answers_section_latex(items: list[dict[str, Any]], config: dict[str, Any],
                           collector: content.FigureCollector, start_number: int = 1) -> list[str]:
    paper_type = config["paper_type"]
    number_mode = config["components"]["sections"]["number_mode"]
    lines: list[str] = []
    number = start_number
    groups = _section_groups(items, config)
    for q_type, group in groups:
        if q_type != "all":
            if (paper_type == "exam_19" and number_mode == "gaokao19"
                    and q_type in EXAM_19_STARTS):
                number = EXAM_19_STARTS[q_type]
            lines.append(r"\section{" + _section_header(q_type, group, config, paper_type) + "}")
            lines.append("")
        for item in group:
            question = item.get("question") or {}
            images = question.get("images") if isinstance(question.get("images"), list) else []
            body = content.solution_body_latex(question, images, collector)
            lines.append(rf"\noindent\textbf{{{number}.}}\enspace "
                         + (body if body.strip() else "暂无答案与解析。"))
            lines.append("")
            number += 1
    return lines


def build_document(payload: dict[str, Any], *, mode: str = "student",
                   collector: content.FigureCollector) -> str:
    """生成完整 exam-zh 源码。``mode``: student / inplace / explain / answers。"""
    config = payload["config"]
    paper_type = config["paper_type"]
    items = payload["questions"]
    title = payload["title"]
    subtitle = payload["subtitle"]
    typo = config["typography"]
    components = config["components"]
    count = len(items)
    total_score = sum(int(item.get("score") or 0) for item in items)

    include_answers = mode in ("explain", "inplace")
    inplace = mode == "inplace"
    answers_only = mode == "answers" and config["answer"]["mode"] == "answers_only"
    if mode == "answers" and config["answer"]["mode"] == "with_questions":
        include_answers = True
    append_answers = mode == "student" and config["answer"]["append_to_paper"]
    doc_title = title
    if mode == "answers":
        doc_title = title + "（参考答案与解析）"
    elif mode == "explain":
        doc_title = title + "（参考答案与解析）"
    is_exam_style = not answers_only and mode != "answers" and paper_type in ("exam", "exam_19")

    lines = _preamble(config, doc_title, _has_tikz(payload), inplace)
    cover_enabled = components["cover"]["enabled"]
    if is_exam_style and cover_enabled:
        lines.append(r"\secret" if components["cover"]["show_secret"] else r"% \secret")
        lines.append("")
    if cover_enabled:
        lines.append(r"\maketitle")
        if subtitle:
            lines.append(
                "{\\centering\\rmfamily\\mdseries" + _font_size(typo, "subtitle")
                + " " + subtitle + r"\par}"
            )
    if not answers_only:
        lines.extend(_exam_info_latex(config, count, total_score, paper_type))
        lines.extend(_notice_latex(config))
        lines.extend(_candidate_latex(config))

    if answers_only:
        lines.extend(_answers_section_latex(items, config, collector))
    else:
        groups = _section_groups(items, config)
        number = 1
        show_points = bool(components["sections"]["show_scores"])
        for q_type, group in groups:
            if q_type != "all":
                if (paper_type == "exam_19" and components["sections"]["number_mode"] == "gaokao19"
                        and q_type in EXAM_19_STARTS):
                    number = EXAM_19_STARTS[q_type]
                    lines.append(
                        rf"\ExplSyntaxOn \int_gset:Nn \g__examzh_question_index_int {{{number}}} \ExplSyntaxOff"
                    )
                lines.append(r"\section{" + _section_header(q_type, group, config, paper_type) + "}")
                lines.append("")
            for item in group:
                question = item.get("question") or {}
                q_id = str(question.get("id") or "")
                if q_id:
                    lines.append(f"% question-id: {q_id}")
                lines.append(f"% question-number: {number}")
                lines.extend(_question_latex(
                    item, config, collector,
                    include_answers=include_answers and mode != "answers",
                    inplace=inplace, show_points=show_points,
                ))
                if mode == "answers" and include_answers:
                    # 「题目＋答案」集中答案版：题目后紧跟答案与解析。
                    question = item.get("question") or {}
                    images = question.get("images") if isinstance(question.get("images"), list) else []
                    body = content.solution_body_latex(question, images, collector)
                    lines.append(r"\begin{solution}")
                    lines.append(body if body.strip() else "暂无答案与解析。")
                    lines.append(r"\end{solution}")
                number += 1
        if append_answers:
            lines.append(r"\newpage")
            lines.append(r"\section*{参考答案与解析}")
            lines.extend(_answers_section_latex(items, config, collector))

    lines.append(r"\end{document}")
    return "\n".join(lines)


__all__ = ["build_document"]
