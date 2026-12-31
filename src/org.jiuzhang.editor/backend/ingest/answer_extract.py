'答案 / 解析归位：只在 `answer` 空着、`solution` 有字的时候动，绝不给答案编内容。'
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
DEFAULT_EXTENSION_KEY = "org.jiuzhang.editor"
ANSWER_FROM_ORIGINAL = "original"
ANSWER_FROM_SOLUTION = "solution"
ANSWER_FROM_AI = "ai_solved"
ANSWER_FROM_VALUES: tuple[str, ...] = (
    ANSWER_FROM_ORIGINAL, ANSWER_FROM_SOLUTION, ANSWER_FROM_AI)
OCR_TASKS: tuple[str, ...] = ("ocr", "recognize", "transcribe", "vlm")
SOURCE_MARKER = ANSWER_FROM_SOLUTION
SOLUTION_TYPES = ("solution", "proof")
CHOICE_TYPES = ("single_choice", "multiple_choice")
MAX_CHOICE_KEYS = 8
FILL_ANSWER_MAX = 200
_LETTER_TAIL = r"(?![A-Za-z\u4e00-\u9fff0-9])"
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
_FILL_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"故\s*填\s*[:：]?\s*([^\n。；;]+)"),
    re.compile(r"故?\s*答案为\s*[:：]?\s*([^\n。；;]+)"),
    re.compile(r"所求\s*为\s*[:：]?\s*([^\n。；;]+)"),
)
_LATEX_CMD_RE = re.compile(r"\\[A-Za-z]+")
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
    '任务类型 → 来源档：识别/转写 = `original`，其余（解题等）= `ai_solved`。'
    value = str(task or "").strip().lower()
    return ANSWER_FROM_ORIGINAL if value in OCR_TASKS else ANSWER_FROM_AI
def mark_answer_source(document: dict[str, Any], source: str) -> str:
    '把来源标记写进插件扩展键，回写进去的值；非法取值不写、回空串。'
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
    '落库前收口：选择题答案字母数/选项归属不合规就拒绝这次写入。'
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
    '选择题答案字母数硬校验；合法回空串，不合法回人话原因。'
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
    '选择题：解析里那些明确的答案标号必须**互相一致**，不一致就当没抽到。'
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
    '只看不写：解析里能认出的答案对象；认不出回 `None`。'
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
    '抽出答案与来源标记并原地写进文档；没抽到答案回 None。'
    question_text.finalize_answer_slots(document)
    solution = str(document.get("solution") or "").strip()
    if solution:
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
    '`answer` 里混进分节标记时：标记往后的整体搬到 `solution` 开头。'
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
    '保存闸门（Python 侧）：答案与解析都允许为空（2026-12-16 口径），'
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
