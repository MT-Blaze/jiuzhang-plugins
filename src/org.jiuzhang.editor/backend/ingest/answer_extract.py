"""答案 / 解析归位：只在 `answer` 空着、`solution` 有字的时候动，绝不给答案编内容。

口径（2026-12-08 主公裁，三条按序生效）：

1. **原文本有答案** —— 直接用，本模块一个字都不碰；
2. **只有解析** —— 按题型从解析里找**明确的答案标识**抽出来：
   选择题认「故选 / 应选 / 答案为」后面的字母，填空题认「故填 / 答案为 / 所求为」
   后面的内容；抽出来之后挂一条来源标记
   `extensions["org.jiuzhang.editor"].answer_from = "solution"`，`answer` 本身照常写，
   不许把标记文字掺进答案正文；
3. **抽不出来** —— 留空。解析首行不是答案，长短不是判据，绝不猜。

解答 / 证明题**一条都不抽**：这两类的「答案」就是解析本身，`answer` 就该空着。
2026-12-16 起保存与入库都允许答案、解析为空（原卷/识别结果可能没印答案），
保存闸门只校验已经填写的答案字母与选项、题型是否相符。

来源标记只有三档（与本模块的 :data:`ANSWER_FROM_VALUES` 同源）：`original` 原卷/
答案页直接给的、`solution` 从解析里抽的、`ai_solved` AI 自己算的；
**没有标记就是未知**，历史数据不补猜。

识别/转写与解题要分开看（2026-12-08 主公二次裁）：识别只是把图上**印着的**答案
读下来，来源仍是原卷 → `original`；解题是模型自己推导 → `ai_solved`。分流规则住
:func:`source_for_task`，认不出的任务类型一律按 `ai_solved` 保守处理。

另外两个纯函数供存量数据收口：

- :func:`split_answer_markers` —— `answer` 里混进 `【解析】` 这类标记时，
  从标记处整体搬到 `solution` 开头（不丢字），`answer` 只留标记前的干净值；
- :func:`save_gate_problems` —— 与插件前端 `validateForSave` 同一把尺子的 Python 侧，
  给测试与存量复审用：答案与解析都允许为空，只校验已填答案字母与选项是否相符。

本模块只用标准库与 ``jzo_plugin_sdk.content`` 门面（作答位口径与底座同一份）：
不 import ``app``、不连库、不联网，纯函数好断言。
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from jzo_plugin_sdk.content import question_text

__all__ = [
    "ANSWER_FROM_AI",
    "ANSWER_FROM_ORIGINAL",
    "ANSWER_FROM_SOLUTION",
    "ANSWER_FROM_VALUES",
    "ANSWER_MARKERS",
    "DEFAULT_EXTENSION_KEY",
    "SOURCE_MARKER",
    "answer_is_empty",
    "answer_source",
    "apply",
    "choice_key_problem",
    "enforce_choice_answer",
    "extract",
    "mark_answer_source",
    "save_gate_problems",
    "solution_text",
    "source_for_task",
    "split_answer_markers",
]

# 题目里「这里是解析」的分节标记。存量数据把整段解析塞进 answer 时，标记就是切口。
ANSWER_MARKERS: tuple[str, ...] = (
    "【解析】",
    "【详解】",
    "【分析】",
    "【解答】",
    "【点睛】",
    "【点评】",
    "【思路】",
    "【小问",
    "【答案】",
)

# 来源标记落在插件自己的反向域名键下（AGENTS §3：插件私有数据只写 extensions）。
DEFAULT_EXTENSION_KEY = "org.jiuzhang.editor"

# 答案来源三档（2026-12-08）：原卷/答案页直接给的、从解析文字里抽的、AI 自己算的。
# **无标记 = 未知**：历史数据不补猜，判不出就让它空着。取值只许落这三个。
ANSWER_FROM_ORIGINAL = "original"
ANSWER_FROM_SOLUTION = "solution"
ANSWER_FROM_AI = "ai_solved"
ANSWER_FROM_VALUES: tuple[str, ...] = (
    ANSWER_FROM_ORIGINAL, ANSWER_FROM_SOLUTION, ANSWER_FROM_AI)

# 识别/转写类任务：答案是从图上「读」下来的，来源仍是原卷，不是模型算的。
OCR_TASKS: tuple[str, ...] = ("ocr", "recognize", "transcribe", "vlm")

SOURCE_MARKER = ANSWER_FROM_SOLUTION

# 解答 / 证明题：答案就是解析，不抽。
SOLUTION_TYPES = ("solution", "proof")
# 选择题：答案只认选项字母。
CHOICE_TYPES = ("single_choice", "multiple_choice")
# 多选答案上限与契约一致：2–8 个字母。
MAX_CHOICE_KEYS = 8

# 抽出来的答案上限：超过这个字数就不是「填空答案」，是按解析首行凑，一律不认。
FILL_ANSWER_MAX = 200

# 字母后面紧跟字母、汉字或数字，说明它不是答案标号（「选 A 方案」里的 A 不是答案）。
_LETTER_TAIL = r"(?![A-Za-z\u4e00-\u9fff0-9])"

# 题干/解析经 math_wrap 后，`故选：B` 会变成 `故选：$B$`，答案也可能被
# `\mathrm{B}` / `\text{B}` 包住。匹配前只对**副本**做归一：去掉 $ 与包裹命令，
# 原文一个字不改，三道保险（多处一致、字母在选项里、单选 1/多选 2–8）照旧。
_MATH_WRAP_RE = re.compile(r"\\(?:mathrm|text)\s*\{\s*([A-Ha-h]{1,8})\s*\}")
_DOLLAR_RE = re.compile(r"\$+")


def _match_copy(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or ""))
    value = _MATH_WRAP_RE.sub(r"\1", value)
    return _DOLLAR_RE.sub("", value)

_CHOICE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"故\s*选\s*[:：]?\s*([A-H]{1,8})" + _LETTER_TAIL),
    re.compile(r"应\s*选\s*[:：]?\s*([A-H]{1,8})" + _LETTER_TAIL),
    re.compile(r"答案\s*(?:为|是)?\s*[:：]\s*([A-H]{1,8})" + _LETTER_TAIL),
    re.compile(r"答\s*案\s*(?:为|是)\s*([A-H]{1,8})" + _LETTER_TAIL),
    re.compile(r"选\s*[择项]?\s*[:：]\s*([A-H]{1,8})" + _LETTER_TAIL),
)

# 填空题的答案标识只认三个词（2026-12-08 口径）：故填 / 答案为 / 所求为。
# 「答案是…」这类口语说法一个都不认——「答案是显然的」抽出来就是胡说，宁可留空。
# 捕获到行尾或句号为止，长度由 _clean_fill 的 FILL_ANSWER_MAX 兜底。
_FILL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"故\s*填\s*[:：]?\s*([^\n。；;]+)"),
    re.compile(r"故?\s*答案为\s*[:：]?\s*([^\n。；;]+)"),
    re.compile(r"所求\s*为\s*[:：]?\s*([^\n。；;]+)"),
)

_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")
# 候选值两头的空白与句读：搬完之后不能把「，」「。」一起当答案。
_TRIM_CHARS = " \t\r\n\u3000:：,，、;；.。!！?？"


def _text_of(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("content", "final"):
            text = value.get(key)
            if isinstance(text, str) and text.strip():
                return text
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    return ""


def solution_text(document: dict[str, Any]) -> str:
    """题目的主解析正文（多解取主解）；没有就回空串。"""
    if not isinstance(document, dict):
        return ""
    solutions = document.get("solutions")
    if isinstance(solutions, list):
        items = [item for item in solutions if isinstance(item, dict)]
        if items:
            primary = next(
                (item for item in items if item.get("is_primary") is True), items[0])
            text = _text_of(primary.get("content")).strip()
            if text:
                return text
    return _text_of(document.get("solution")).strip()


def answer_is_empty(document: dict[str, Any]) -> bool:
    """答案是不是空的。选择题按 `choice_keys` 判，其余按 `content` / `final` 判。"""
    if not isinstance(document, dict):
        return True
    answer = document.get("answer")
    if isinstance(answer, dict):
        keys = answer.get("choice_keys")
        if isinstance(keys, list) and [key for key in keys if str(key).strip()]:
            return False
        return not (_text_of(answer).strip())
    return not _text_of(answer).strip()


def _own_extensions(document: dict[str, Any]) -> dict[str, Any]:
    """插件自己的扩展键（没有就建好）；别的插件的键一个字都不碰。"""
    extensions = document.get("extensions")
    if not isinstance(extensions, dict):
        extensions = {}
        document["extensions"] = extensions
    own = extensions.get(DEFAULT_EXTENSION_KEY)
    if not isinstance(own, dict):
        own = {}
        extensions[DEFAULT_EXTENSION_KEY] = own
    return own


def answer_source(document: dict[str, Any]) -> str:
    """题目挂的答案来源；无标记或认不出的取值一律回空串（＝未知）。"""
    if not isinstance(document, dict):
        return ""
    extensions = document.get("extensions")
    if not isinstance(extensions, dict):
        return ""
    own = extensions.get(DEFAULT_EXTENSION_KEY)
    if not isinstance(own, dict):
        return ""
    value = str(own.get("answer_from") or "").strip()
    return value if value in ANSWER_FROM_VALUES else ""


def source_for_task(task: str) -> str:
    """任务类型 → 来源档：识别/转写 = `original`，其余（解题等）= `ai_solved`。

    认不出的任务类型不猜「原卷」——一律按 `ai_solved` 保守处理，宁可多提示一次，
    也不把模型算出来的答案冒充原卷印的（2026-12-08 主公裁）。
    """
    value = str(task or "").strip().lower()
    return ANSWER_FROM_ORIGINAL if value in OCR_TASKS else ANSWER_FROM_AI


def mark_answer_source(document: dict[str, Any], source: str) -> str:
    """把来源标记写进插件扩展键，回写进去的值；非法取值不写、回空串。

    只写这一个键：`answer` 正文、别的扩展键都不动，绝不让标记文字掺进答案。
    """
    value = str(source or "").strip()
    if not isinstance(document, dict) or value not in ANSWER_FROM_VALUES:
        return ""
    _own_extensions(document)["answer_from"] = value
    return value


def _option_keys(document: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for option in document.get("options") or []:
        if not isinstance(option, dict):
            continue
        key = str(option.get("key") or "").strip().upper()
        if key and key not in keys:
            keys.append(key)
    return keys


def _clear_answer_source(document: dict[str, Any]) -> None:
    own = _own_extensions(document)
    own.pop("answer_from", None)


def enforce_choice_answer(document: dict[str, Any]) -> list[str]:
    """落库前收口：选择题答案字母数/选项归属不合规就拒绝这次写入。

    违反规则时只**摘掉答案**并挂 ``extensions[...].answer_guard`` 警告，题干、
    题型、选项原样保留；绝不把单选静默改成多选、也不把缺选项的答案硬塞进去。
    合法时清掉旧警告，返回空列表。非选择题若残留 choice 答案同样拒绝。
    """
    if not isinstance(document, dict):
        return []
    kind = str(document.get("type") or "")
    answer = document.get("answer")
    problems: list[str] = []
    if kind not in CHOICE_TYPES:
        if isinstance(answer, dict) and str(answer.get("kind") or "") == "choice":
            document.pop("answer", None)
            _clear_answer_source(document)
            problems.append("题型「%s」不接受选择题答案，已拒绝写入" % (kind or "未知"))
    elif answer is not None:
        if not isinstance(answer, dict) or str(answer.get("kind") or "") != "choice":
            document.pop("answer", None)
            _clear_answer_source(document)
            problems.append("选择题答案必须是 choice 结构，已拒绝写入")
        else:
            keys = [str(key).strip().upper()
                    for key in answer.get("choice_keys") or [] if str(key).strip()]
            problem = choice_key_problem(kind, keys)
            if problem:
                document.pop("answer", None)
                _clear_answer_source(document)
                problems.append(problem + "，已拒绝写入")
            else:
                options = set(_option_keys(document))
                missing = [key for key in keys if key not in options]
                if missing:
                    document.pop("answer", None)
                    _clear_answer_source(document)
                    problems.append("答案字母 %s 不在选项里，已拒绝写入"
                                    % "".join(missing))
    own = _own_extensions(document)
    if problems:
        own["answer_guard"] = problems
    elif answer is not None:
        own.pop("answer_guard", None)
    return problems


def _clean_fill(text: str) -> str:
    """填空候选值收边：去空白、去句读、去图注；带 LaTeX 没定界符就补上行内公式。"""
    value = str(text or "").strip()
    value = value.strip(_TRIM_CHARS)
    # 「点睛：…」「【详解】…」这些是解析正文的尾巴，不是答案。
    for marker in ANSWER_MARKERS:
        if marker in value:
            value = value.split(marker, 1)[0].strip(_TRIM_CHARS)
    if not value or "![" in value:
        return ""
    if len(value) > FILL_ANSWER_MAX:
        return ""
    if "$" not in value and _LATEX_CMD_RE.search(value):
        value = "$" + value + "$"
    return value


def choice_key_problem(kind: str, keys: Any) -> str:
    """选择题答案字母数硬校验；合法回空串，不合法回人话原因。

    单选必须恰好 1 个；多选必须 2–8 个（与契约、type_guard 同一口径）。
    只数非空字母，重复字母由调用方先去重；这里不做猜测性修补。
    """
    values = [str(key).strip().upper() for key in keys or [] if str(key).strip()]
    kind = str(kind or "")
    if kind == "single_choice" and len(values) != 1:
        return "单选题答案必须恰好 1 个选项字母（收到 %d 个）" % len(values)
    if kind == "multiple_choice" and not 2 <= len(values) <= MAX_CHOICE_KEYS:
        return ("多选题答案必须是 2–%d 个选项字母（收到 %d 个）"
                % (MAX_CHOICE_KEYS, len(values)))
    return ""


def _choice_candidate(document: dict[str, Any], solution: str,
                      kind: str, problems: list[str] | None = None) -> list[str] | None:
    """选择题：解析里那些明确的答案标号必须**互相一致**，不一致就当没抽到。

    ``problems`` 只给落库收口用：解析里确实有答案标号、但字母数/选项归属
    不合规时，把拒绝原因带出去挂 warning，避免「静默没抽到」。
    """
    found: list[str] = []
    match_text = _match_copy(solution)
    for pattern in _CHOICE_PATTERNS:
        for match in pattern.finditer(match_text):
            letters = [ch for ch in match.group(1).upper()]
            if letters:
                found.append("".join(letters))
    if not found:
        return None
    unique = {value for value in found}
    if len(unique) != 1:
        # 同一份解析里冒出两套标号（多半是多小问混排），抽谁都是猜。
        return None
    deduped: list[str] = []
    for key in unique.pop():
        if key not in deduped:
            deduped.append(key)
    options = _option_keys(document)
    if not options:
        return None
    missing = [key for key in deduped if key not in options]
    if missing:
        if problems is not None:
            problems.append("答案字母 %s 不在选项里，已拒绝写入"
                            % "".join(missing))
        return None
    problem = choice_key_problem(kind, deduped)
    if problem:
        if problems is not None:
            problems.append(problem + "，已拒绝写入")
        return None
    return deduped


def _fill_candidate(solution: str) -> str:
    """填空题：抽出明确标识后面的内容；两处说法不一致就留空。"""
    found: list[str] = []
    for pattern in _FILL_PATTERNS:
        for match in pattern.finditer(solution):
            cleaned = _clean_fill(match.group(1))
            if cleaned:
                found.append(cleaned)
    if not found:
        return ""
    unique = {value for value in found}
    if len(unique) != 1:
        return ""
    return unique.pop()


def extract(document: dict[str, Any]) -> dict[str, Any] | None:
    """只看不写：解析里能认出的答案对象；认不出回 `None`。

    调用方自己决定要不要落盘；落盘请走 :func:`apply`，它顺带把来源标记挂好。
    """
    return _extract(document)


def _extract(document: dict[str, Any],
             problems: list[str] | None = None) -> dict[str, Any] | None:
    """``extract`` 的本体；``problems`` 仅供 :func:`apply` 收集拒绝原因。"""
    if not isinstance(document, dict):
        return None
    if not answer_is_empty(document):
        return None
    solution = solution_text(document)
    if not solution:
        return None
    kind = str(document.get("type") or "")
    if kind in SOLUTION_TYPES:
        return None
    if kind in CHOICE_TYPES:
        keys = _choice_candidate(document, solution, kind, problems)
        if not keys:
            return None
        return {"kind": "choice", "choice_keys": keys, "final": "".join(keys)}
    if kind == "fill_blank":
        value = _fill_candidate(solution)
        if not value:
            return None
        return {"kind": "expression", "content": value, "final": value}
    return None


def apply(document: dict[str, Any]) -> dict[str, Any] | None:
    """抽出答案与来源标记并原地写进文档；没抽到答案回 None。

    唯一的例外是落库收口：题干末尾重复的作答位每次都会收敛，与抽没抽到答案无关。
    """
    # 落库收口（2026-12-08 回归）：``pending.service._prepare_document`` 对每一条
    # 待写文档都调本函数，所以整卷回填 / 单题 AI 识别 / 重切 / 手工保存四条入口
    # 共用这一道「题干末尾作答位只留一个」。前端套 exam-zh 源码时会把 ``\paren``
    # 补在手绘空括号后面（``(\quad)\paren``），不在这里收掉就会落进 doc_json，
    # 再渲染成「( ) ( )」。幂等：已收敛的文档一个字都不变。
    question_text.finalize_answer_slots(document)
    solution = str(document.get("solution") or "").strip()
    if solution:
        # 解析本身过不了质量门禁（分数碎片/上下标丢失/串题）时，从它抽出的
        # 「故答案为」同样不可信：不抽，空着等重识别，绝不硬填。
        from .intake import answer_quality  # 延迟导入，避开包初始化顺序
        if not answer_quality.check_solution(solution, document).ok:
            return None
    candidate = _extract(document, problems := [])
    if problems:
        _own_extensions(document)["answer_guard"] = problems
    if candidate is None:
        return None
    document["answer"] = candidate
    mark_answer_source(document, ANSWER_FROM_SOLUTION)
    return {
        "answer_from": SOURCE_MARKER,
        "type": str(document.get("type") or ""),
        "answer": candidate,
    }


def split_answer_markers(document: dict[str, Any]) -> dict[str, Any] | None:
    """`answer` 里混进分节标记时：标记往后的整体搬到 `solution` 开头。

    `answer` 只留标记之前的干净值；标记前是空的就把 `answer` 整个摘掉。
    搬动不丢字：原有解析已经包含搬过去的那一段时不重复拼。
    """
    if not isinstance(document, dict):
        return None
    answer = document.get("answer")
    if not isinstance(answer, dict):
        return None
    text = _text_of(answer)
    if not text:
        return None
    cut = -1
    for marker in ANSWER_MARKERS:
        position = text.find(marker)
        if position >= 0 and (cut < 0 or position < cut):
            cut = position
    if cut < 0:
        return None
    head = text[:cut].strip(_TRIM_CHARS)
    tail = text[cut:]
    existing = solution_text(document)
    if not head:
        document.pop("answer", None)
    else:
        answer["content"] = head
        answer["final"] = head
        document["answer"] = answer
    if existing and tail in existing:
        merged = existing
    elif existing and existing in tail:
        merged = tail
    elif existing:
        merged = tail.strip() + "\n\n" + existing
    else:
        merged = tail.strip()
    document["solution"] = merged
    return {"answer": head, "moved_chars": len(tail), "solution_chars": len(merged)}


def save_gate_problems(document: dict[str, Any]) -> list[str]:
    """保存闸门（Python 侧）：答案与解析都允许为空（2026-12-16 口径），
    只校验已填答案字母与选项、题型是否相符。"""
    if not isinstance(document, dict):
        return ["题目文档必须是对象"]
    problems: list[str] = []
    kind = str(document.get("type") or "")
    if _option_keys(document) or kind in CHOICE_TYPES:
        answer = document.get("answer")
        keys = answer.get("choice_keys") if isinstance(answer, dict) else []
        keys = [str(key).strip().upper() for key in keys or [] if str(key).strip()]
        options = _option_keys(document)
        if keys:
            missing = [key for key in keys if key not in options]
            if missing:
                problems.append("答案 " + "".join(missing) + " 没有对应选项")
            if kind == "single_choice" and len(keys) != 1:
                problems.append("单选题答案只能有一个字母")
            if kind == "multiple_choice" and len(keys) < 2:
                problems.append("多选题答案至少两个字母")
    return problems
