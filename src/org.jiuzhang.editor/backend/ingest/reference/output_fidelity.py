"""AI 拆题输出的可数不变量守恒校验。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。参考文件：mathbank/output_fidelity.py（整文件移植）。改动范围：依赖的 latex_normalize 判据与 latex_preflight.math_region_flags 改为九章共享 jzo_plugin_sdk.content 模块；对账/自洽规则本身未改。

`lock_visible_math` 已经保证**公式原文**不会在拆题时丢失或串题，但它管不到另外几类
同样致命、却完全静默的改写：

- 选项被合并或丢掉（四选一变成三选一，卷面看着正常，答案必错）；
- 表格整张消失（实测 OCR/模型常写漏分隔行那一格）；
- `\\fillin` 下划线被吞（填空题退化成没有空可填）；
- `[插图待补: 图N]` 占位符凭空多出或对不上（说明模型在编造图形位置）。

这些都不会触发锁异常，只能靠**数量对账**发现。判据刻意只用「两边都用同一种朴素语法
书写」的量——选择题环境、`\\fillin`、`tabular`、占位符字面量都由我们的提示词强制要求
（见 `prompts.COMMON_OCR_PROMPT` 第 3/5/6 条），所以不存在「源侧本来就不写」的系统性误报。

除对账之外，本模块还做一组**不依赖源文**的题面自洽检查（识别残缺的保底口径）：

- `\\left` / `\\right` 数量不等：原生提取丢右半边定界符的形态在 47 卷真实产物里出现
  **0 次**，而用 `.*?` 跨块补 `\\right` 实测会吞并相邻结构（19 处 `^{prime}` 被并进
  cases），所以这类只能报警、绝不猜着修。
- 数学区内括号不配对：`$) < x < 3 ,$` 这种凭空开始的右括号是 OCR 把区间端点连同不等式
  一起认丢的形态，语法上 KaTeX 不报错、数量上与源文一致，只有这条自洽判据抓得到。
- `\\vec{}` 空壳与未闭合：向量符号在 OCR 里掉了一半。
- U+FFFD 与非法比较宏（`\\lesseqqgtr`）：解码失败与 MathType 私有符号，入库链会替换成
  同向合法符，但**语义仍需人工核对**，所以替换与报警同时做。
- 带角标的正体算子（`\\scriptscriptstyle \\mathrm{cos}^2 x`）：入库链故意不归一
  （字号是原卷版式的一部分），这里负责把它说给用户听。

⚠️ 只报告，不阻断：这类比对是启发式的，宁可让用户核对一道正常题，也不能因为一次
误判把整卷白花的解析钱废掉。标记 `_fidelity_review` 与既有的 `_image_review` 同一口径。
"""

from __future__ import annotations

import re
from typing import Any

from jzo_plugin_sdk.content.latex_rules import (
    ILLEGAL_MATH_MACROS,
    find_illegal_math_macros,
    find_superscript_function_names,
)
from jzo_plugin_sdk.content.latex_preflight import math_region_flags


# 我们自己的录入链统一用 choices 环境（prompts 第 3 条），不接受其它写法。
# ⚠️ 不能用 `^\s*\\item` + MULTILINE：切片与题面都是**去掉空白**后的文本，行首锚点
#    永远匹配不上，实测会让 items 恒为 0、丢选项检测整体失效。`\item` 本身以反斜杠
#    起头即边界，后面只允许空白再接非字母（排除 `\itemize`）。
_ITEM_RE = re.compile(r"\\item(?![A-Za-z])")
_CHOICES_BEGIN_RE = re.compile(r"\\begin\{choices\}")
_FILLIN_RE = re.compile(r"\\fillin\b")
_TABULAR_BEGIN_RE = re.compile(
    r"\\begin\{(?:tabular|tabularx|longtable|tblr|longtblr|talltblr)\b"
)
# 占位符两种形态都要认：带图号 `[插图待补: 图12]` 与无图号 `[插图待补]`。
_FIGURE_PLACEHOLDER_RE = re.compile(r"\[插图待补(?::\s*(?:图)?(\d+))?\]")
# 定界符配对：`\left` / `\right` 必须成对。原生提取缺 `\right` 的形态在 47 卷真实产物里
# 出现 0 次，而用 `.*?` 跨块补 `\right` 实测会吞并相邻结构（19 处 `^{prime}` 被并进 cases），
# 所以**只报警、不猜着修**——把不配对如实说给用户，比自动改坏更负责。
# 后面的 `(?![A-Za-z])` 不能少：`\leftroot` 一类命令不是定界符。
_LEFT_RE = re.compile(r"\\left(?![A-Za-z])")
_RIGHT_RE = re.compile(r"\\right(?![A-Za-z])")
# 数学区内的圆/方括号配对（识别残缺的第一道判据）。实测 2026-10-21 哈一二二中学月考
# 第 2 题：MinerU 把区间左端点连同不等式一起认丢，题干只剩 ``$) < x < 3 ,$``——卷面印出
# 一个凭空开始的右括号，题照样入库、答案照样算。这类残式**语法上完全合法**
# （KaTeX 不报错）、**数量上也无法对账**（源文同样只有一个括号时差异为 0），
# 只能靠「片段内右括号多于左括号」这条自洽判据抓出来。
# ⚠️ 只在数学区内数：题干末尾的作答括号 ``（   ）``、选项里的中文括号全都活在正文，
#    一起数会让每道选择题亮红。带反斜杠的 ``\(`` ``\)`` 是定界符而非算式括号，跳过。
_PAREN_OPENERS = {"(", "[", "（", "［"}
_PAREN_CLOSERS = {")", "]", "）", "］"}
# 向量算子丢参：源头是 MathType/MinerU 把 ``\vec{}`` 打成空壳或直接把参数丢掉，
# 卷面表现为「AB 两点」这种没有箭头的线段——第 7 题的向量符号就是这么没的。
_VECTOR_OP_RE = re.compile(r"\\(?:vec|overrightarrow)(?![A-Za-z])")
# 解码失败的字符：OCR/原生层拿不到的字形最终以 U+FFFD 落盘，肉眼看着是一个方框，
# 组卷印出去就是题面残字。实测同卷第 19 题出现 1 处。
_REPLACEMENT_CHAR = "\ufffd"

_FIELD_KEYS = ("content", "answer_markdown")
_FIELD_LABELS = {"content": "题干", "answer_markdown": "解析"}
_WHITESPACE_RE = re.compile(r"\s+")
# 锚点上限：够区分同卷题目，又不至于被一处改写就整体匹配不上。
_ANCHOR_LIMIT = 24
# 题干前缀短于这个长度就不拿来定位——必然错位。
_MIN_ANCHOR_CHARS = 8


def _strip_space(value: str) -> str:
    """压掉所有空白但**保留反斜杠**：定位与计数共用这一份文本。

    ⚠️ 定位用的归一化与计数用的文本必须由同一个函数产出，否则切片下标会错位到别的题目
    上。更早的版本一侧剥掉 `\\begin` 的反斜杠、另一侧保留，两侧永远匹配不上，每道题都
    定位失败、自检静默空转——这类失效不报错，只会让功能悄悄消失。这里只去空白，因此
    `\\begin{choices}` 原样保留，切片可以直接送去 `_count_features`。
    """

    return _WHITESPACE_RE.sub("", str(value or ""))


def _anchor_of(stem: str) -> str:
    r"""取题干锚点前缀：只去空白，保留 LaTeX 命令名与中文。

    ⚠️ 严禁删掉整条命令。曾用 `re.sub(r"\\[A-Za-z]+\\s*", "")` 连命令名一起删，
    `\\begin` 里的 `\\b` 遂被当成退格符，源侧变成退格 + `egin{choices}`，而输出侧是正常的
    `\\begin{choices}`，于是每道题都定位失败。
    """

    return _strip_space(stem)[:_ANCHOR_LIMIT]


def _count_features(text: str) -> dict[str, Any]:
    """统计一段文本里的可数不变量。"""

    source = text if isinstance(text, str) else ""
    return {
        "choices": len(_CHOICES_BEGIN_RE.findall(source)),
        "items": len(_ITEM_RE.findall(source)),
        "fillins": len(_FILLIN_RE.findall(source)),
        "tables": len(_TABULAR_BEGIN_RE.findall(source)),
        "figures": {
            # 无图号的占位符折叠成空串，避免把「编号方式不同」误判成「内容不同」
            (match.group(1) or "")
            for match in _FIGURE_PLACEHOLDER_RE.finditer(source)
        },
    }


def _question_text(question: dict[str, Any]) -> str:
    return "\n".join(
        str(question.get(key) or "")
        for key in _FIELD_KEYS
        if isinstance(question.get(key), str)
    )


def _common_prefix(a: str, b: str, limit: int = _ANCHOR_LIMIT) -> str:
    out: list[str] = []
    for index in range(min(len(a), len(b), limit)):
        if a[index] != b[index]:
            break
        out.append(a[index])
    return "".join(out)


def _split_source_by_questions(
    source_text: str, questions: list[dict[str, Any]]
) -> list[str]:
    r"""按题干前缀在源文里定位每道题的切片，避免整卷汇总导致「一题丢、全卷报」。

    ⚠️ 锚点只用于**找起点**，绝不能拿它当右边界：模型常把题干改写得更短（去掉选项环境、
    合并小问），此时最长公共前缀会在选项中间停下，切出来的源文片段缺尾，数量对账必然
    漏判（实测四选一被切成三项，正好抵消了「丢一项」这个缺陷）。右边界一律取源文里
    **下一道题的起点**——题目顺序与分组怎么变都不影响这一点。
    找不到锚点的题返回空切片：该题不参与对账，也绝不拿别人的数字误报。
    返回值与 ``questions`` 等长、按下标对齐。
    """

    source = _strip_space(source_text)
    total = len(questions or [])
    if not source:
        return [""] * total
    starts: list[int] = []
    cursor = 0
    for question in questions:
        stem = _strip_space(
            str(question.get("content") or "") if isinstance(question, dict) else ""
        )
        probe = stem[:_MIN_ANCHOR_CHARS]
        if len(probe) < _MIN_ANCHOR_CHARS:
            starts.append(-1)
            continue
        position = source.find(probe, cursor)
        if position < 0:
            # 允许回退到全文重找：模型偶尔调整题目顺序或把题号挪进正文。
            position = source.find(probe)
        if position < 0:
            starts.append(-1)
            continue
        anchor = _common_prefix(stem, source[position:])
        if len(anchor) < _MIN_ANCHOR_CHARS:
            starts.append(-1)
            continue
        starts.append(position)
        cursor = position + len(anchor)
    located = sorted(p for p in starts if p >= 0)
    slices: list[str] = []
    for start in starts:
        if start < 0:
            slices.append("")
            continue
        nxt = min((p for p in located if p > start), default=len(source))
        slices.append(source[start:nxt])
    return slices


def _diff_reasons(
    expected: dict[str, Any], actual: dict[str, Any]
) -> list[str]:
    reasons: list[str] = []

    missing = expected["figures"] - actual["figures"]
    extra = actual["figures"] - expected["figures"]
    if missing:
        label = "、".join(sorted(("图" + n) if n else "未编号" for n in missing))
        reasons.append(f"插图占位符丢失（{label}）")
    elif extra:
        label = "、".join(sorted(("图" + n) if n else "未编号" for n in extra))
        reasons.append(f"插图占位符凭空多出（{label}）")

    if expected["choices"] and not actual["choices"]:
        reasons.append("选择题 choices 环境丢失")
    elif expected["items"] and actual["items"] < expected["items"]:
        # `\item` 减少与 choices 环境丢失互斥上报：模型把选项改写成 A. B. C. 纯文本时
        # 两项同时归零，各报一条会把同一个问题拆成两个假问题。
        reasons.append(
            f"选项变少（源 {expected['items']} 项 → 输出 {actual['items']} 项）"
        )
    if expected["tables"] and actual["tables"] < expected["tables"]:
        reasons.append(f"表格数量减少（源 {expected['tables']} → 输出 {actual['tables']}）")
    if expected["fillins"] and actual["fillins"] < expected["fillins"]:
        reasons.append(
            f"填空下划线减少（源 {expected['fillins']} → 输出 {actual['fillins']}）"
        )
    return reasons


def _paren_imbalance(text: str) -> tuple[int, int]:
    r"""数数学区内的孤立括号：返回 ``(孤立右括号数, 未闭合左括号数)``，两者互斥。

    逐**字符**扫一遍、按数学区标记过滤，而不是切片段再正则——``$`` 落单的脏题面里
    ``\$[^$]*\$`` 会一路吃到文末，把整段正文当公式数，误报比漏报更难解释。
    配对只在**连续的数学区段内部**做：让后一个公式的 ``(`` 抵掉前一个公式落单的 ``)``
    等于把缺陷藏起来，两个公式之间本来就隔着正文。

    ⚠️ 只数**总数**、不做同类栈匹配。区间写法 ``$[50,60)$``、``$(-\infty,-2]\cup[1,+\infty)$``
    是「方括号配圆括号」的合法混排，用栈按类型配对会把它们全判成缺陷（实测 456 道存量题
    误报 120 处）。缺陷的信号是**数量不等**，不是种类错位。

    ⚠️ 还要「**整字段总数也不平**」这一条同时成立才报。存量实测的唯一误报是 #332 的
    ``$(a>0$, $b>0)$``——它把一个括号对按逗号拆成了两条公式，两段各自残缺、整体却正好平衡，
    印到卷面上是完好的 ``(a>0, b>0)``。真缺端点（#206 的 ``$\complement_U A\cup B)$``、
    #231 的 ``$-3t+88(1-t,15$``）必然让整字段少掉一枚括号，两个条件一起才既抓得准又不吵。
    """
    if not text:
        return 0, 0
    flags = math_region_flags(text)
    run_close = run_open = 0
    total_open = total_close = 0
    opens = closes = 0
    index = 0
    length = len(text)
    while index < length:
        if not flags[index]:
            if opens or closes:  # 离开数学区：这一段的账先结掉
                run_close += max(0, closes - opens)
                run_open += max(0, opens - closes)
                total_open += opens
                total_close += closes
                opens = closes = 0
            index += 1
            continue
        char = text[index]
        if char == "\\":  # \( \) \[ \] 与转义括号是定界符，不参与算式括号计数
            index += 2
            continue
        if char in _PAREN_OPENERS:
            opens += 1
        elif char in _PAREN_CLOSERS:
            closes += 1
        index += 1
    run_close += max(0, closes - opens)
    run_open += max(0, opens - closes)
    total_open += opens
    total_close += closes
    if total_close > total_open:
        return run_close, 0
    if total_open > total_close:
        return 0, run_open
    return 0, 0


def _vector_arg_faults(text: str) -> list[str]:
    r"""抓 ``\vec`` / ``\overrightarrow`` 的参数残缺：空壳 ``\vec{}``、没跟上内容、花括号未闭合。

    只认这三类**确定的**残骸，绝不判「该有向量却没有」——第 7 题那种整个符号被 OCR 吃掉
    的形态在源文里就是普通的 ``AB``，任何判据都无从知道它原来是向量；猜出来只会把每道
    立体几何题都标成待核对。
    """
    faults: list[str] = []
    for match in _VECTOR_OP_RE.finditer(text or ""):
        head = match.group(0)
        index = match.end()
        while index < len(text) and text[index] in " \t\r\n":
            index += 1
        if index >= len(text):
            faults.append(f"{head} 后面没有内容")
            continue
        if text[index] != "{":
            # ``\vec x`` 与 ``\vec{AB}`` 同义，不是残缺；但后面紧跟另一条命令时参数必然丢了。
            if text[index] == "\\":
                faults.append(f"{head} 后面紧跟命令、参数缺失")
            continue
        cursor = index
        depth = 0
        closed = False
        while cursor < len(text):
            char = text[cursor]
            if char == "\\":  # \{ \} 是被排版的字面括号，不参与分组配对
                cursor += 2
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    if not text[index + 1 : cursor].strip():
                        faults.append(f"{head}{{}} 是空壳")
                    closed = True
                    break
            cursor += 1
        if not closed:
            faults.append(f"{head} 的花括号未闭合")
    return faults


def _structure_reasons(question: dict[str, Any]) -> list[str]:
    r"""题面自洽性检查：不依赖源文，只看这一题自己的定界符、括号、算子与非法符号。

    - `\left` 与 `\right` 数量不等 → 定界符断在一半，卷面会缺大括号/半边括号。
      逐字段统计（题干与解析各自闭合），跨字段配对在这里不存在。
    - 数学区内括号不配对 → 识别残缺（`$) < x < 3 ,$` 这类凭空开始的右括号）。
    - `\vec{}` 一类空壳/未闭合 → 向量符号在 OCR 里掉了。
    - U+FFFD 与非法比较宏 → 解码失败与 MathType 私有符号，入库链会替换但语义仍需人核。
    - `\mathrm { c o s } ^ 2 x` 一类**带角标的正体算子**：入库链按保守边界故意不改
      （`mathbank.latex_normalize.normalize_function_names`），这里负责把它说出来。
    """

    reasons: list[str] = []
    for key in _FIELD_KEYS:
        raw = question.get(key)
        if not isinstance(raw, str) or not raw:
            continue
        label = _FIELD_LABELS.get(key, key)
        left = len(_LEFT_RE.findall(raw))
        right = len(_RIGHT_RE.findall(raw))
        if left != right:
            reasons.append(
                f"{label} 定界符不配对（\\left {left} 个 / \\right {right} 个）"
            )
        orphan_close, unclosed_open = _paren_imbalance(raw)
        if orphan_close:
            reasons.append(f"{label} 数学式里有孤立右括号（{orphan_close} 处），疑似端点识别残缺")
        if unclosed_open:
            reasons.append(f"{label} 数学式里有括号未闭合（{unclosed_open} 处）")
        vector_faults = _vector_arg_faults(raw)
        if vector_faults:
            reasons.append(f"{label} 向量算子残缺（{'；'.join(vector_faults[:3])}）")
        replacement = raw.count(_REPLACEMENT_CHAR)
        if replacement:
            reasons.append(f"{label} 含无法识别字符（共 {replacement} 处）")
        illegal = find_illegal_math_macros(raw)
        if illegal:
            listed = "、".join(f"\\{name}→\\{ILLEGAL_MATH_MACROS[name]}" for name in illegal)
            reasons.append(f"{label} 含非法符号宏（{listed}），已按同向合法符替换，语义请核对")
        superscripts = sorted(set(find_superscript_function_names(raw)))
        if superscripts:
            listed = "、".join("\\" + word for word in superscripts)
            reasons.append(f"{label} 算子带角标未归一（{listed}）")
    return reasons


def check_split_output_fidelity(
    questions: list[dict[str, Any]],
    source_text: str = "",
) -> dict[str, Any]:
    """给每题打 `_fidelity_review` 标记，并返回一份汇总供日志/diagnostics 使用。

    ``source_text`` 是喂给拆题模型的整卷源文（加锁后的 model_source，与卡片所见同口径）。
    没有源文时直接跳过——宁可不报，也不拿整卷总量冒充单题。
    定界符配对与算子角标是**题面自洽**检查，定位失败的题同样会报，但 `checked`
    只统计真正做了数量对账的题，两者口径不得混用。
    """

    report: dict[str, Any] = {
        "review_count": 0,
        "checked": 0,
        "structure_count": 0,
        "mode": "skipped",
    }

    if not isinstance(questions, list) or not questions:
        return report
    if not source_text:
        return report

    per_question_sources = _split_source_by_questions(source_text, questions)
    notes: list[str] = []
    checked = 0
    review_count = 0
    structure_count = 0
    for index, question in enumerate(questions):
        if not isinstance(question, dict):
            continue
        # 自洽性检查不依赖源文，定位失败的题一样要报——定界符断了跟源文没关系。
        structure_notes = _structure_reasons(question)
        source_slice = (
            per_question_sources[index]
            if index < len(per_question_sources)
            else ""
        )
        reasons = list(structure_notes)
        if source_slice:
            expected = _count_features(source_slice)
            actual = _count_features(_question_text(question))
            reasons += _diff_reasons(expected, actual)
            checked += 1
        if reasons:
            merged = sorted(set(question.get("_fidelity_review") or []) | set(reasons))
            question["_fidelity_review"] = merged
            review_count += 1
            if structure_notes:
                structure_count += 1
            notes.append(f"第 {index + 1} 题（{'；'.join(reasons)}）")
        elif question.get("_fidelity_review"):
            question["_fidelity_review"] = sorted(question["_fidelity_review"])

    report["mode"] = "per_question"
    report["checked"] = checked
    report["review_count"] = review_count
    report["structure_count"] = structure_count
    report["unmatched"] = len(questions) - checked
    report["notes"] = notes
    return report


def format_fidelity_log(report: dict[str, Any]) -> str:
    """把结果压成一行日志，风格对齐既有的 `[配图自检]`。"""

    if not isinstance(report, dict) or report.get("mode") != "per_question":
        return "[内容自检] 未取得源文，本次跳过选项/表格/填空/插图占位符对账。"
    checked = report.get("checked") or 0
    unmatched = report.get("unmatched") or 0
    scope = f"已对账 {checked} 题"
    if unmatched:
        # 定位失败必须说出来：否则「全部正常」会被误读成覆盖了一整卷。
        scope += f"（{unmatched} 题定位失败已跳过）"
    notes = report.get("notes") or []
    if not notes:
        return (
            f"[内容自检] {scope}，选项/表格/填空/插图占位符与定界符配对均未发现异常。"
        )
    structure_count = report.get("structure_count") or 0
    tail = f"；其中 {structure_count} 题是定界符/算子自洽性问题" if structure_count else ""
    return (
        f"[内容自检] {scope}；以下题目的内容与原卷数量不一致，或题面自身结构不闭合{tail}，"
        "建议人工核对：" + "；".join(notes[:12]) + ("…" if len(notes) > 12 else "")
    )


__all__ = [
    "check_split_output_fidelity",
    "format_fidelity_log",
]
