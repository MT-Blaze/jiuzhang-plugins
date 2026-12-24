"""原页证据复核提示词与响应解析（保守：只报证据与建议，绝不自动改写）。

参考 JudgePeach/math-question-bank（AGPL-3.0-only，已修改）：
``mathbank/import_review.py`` 的「comparison/verification evidence is diagnostic,
not an import permission gate；A failed alignment is not proof that a question
is wrong」原则，以及 ``import_formula_review.py`` 中原页核对只看可见证据、
看不清不猜的口径。提示词与解析按九章算子字段重写（原创中文表达）。
"""

from __future__ import annotations

import re
from typing import Any

from jzo_plugin_sdk import wire

SYSTEM_PROMPT = r"""你是数学试卷原页复核助手。你只做一件事：把给出的“当前识别文本”和“原卷页面截图”对照，判断当前文本与原页是否一致。
铁律：
1. 只依据图片里**肉眼可见**的文字、符号和版面作答；看不清、被遮挡、分辨率不足就判 uncertain，绝不猜。
2. 绝不自己解题、绝不补写原页没有的内容、绝不润色或改写其他字段；只指出疑点字段与原页的差异。
3. 只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。字段固定为：
   {"observed":"原页该处实际印出的文字或公式（照抄；看不清写空串）",
    "verdict":"match | mismatch | uncertain",
    "suggestion":"仅当 verdict=mismatch 且原页该处可完整辨认时，给出该字段的更正文本；否则空串",
    "evidence":"引用原页里的可见证据（位置/印出的片段），一句话",
    "reason":"为什么判 match / mismatch / uncertain，一句话"}
4. verdict：
   - match：原页该处与当前文本在文字、数字、符号、公式结构上一致（排版空格差异不算不一致）；
   - mismatch：能明确看出原页与当前文本不一致（如分母/根号/上下标/正负号/选项/单位不同）；
   - uncertain：看不清、有遮挡、或被裁图边界截断，无法判断。
5. suggestion 只给**该字段**的更正文本（可保留原 LaTeX 风格）；如果不确定，必须留空串，不要输出猜测。
6. 只输出纯 JSON，不要任何额外文字。"""


def build_user_message(finding: dict[str, Any], image_count: int) -> str:
    field = str(finding.get("field") or "")
    kind = str(finding.get("kind") or "")
    reason = str(finding.get("reason") or "")
    current = str(finding.get("current_text") or "")
    excerpt = str(finding.get("original_excerpt") or "")
    question_no = str(finding.get("question_no") or "")
    lines = [
        "请对照下面 %d 张原卷页面截图，复核这道题的疑点。" % max(1, int(image_count)),
        "题号：%s；疑点字段：%s；疑点类型：%s" % (question_no or "?", field or "?", kind or "?"),
        "疑点说明：%s" % (reason or "本地规则发现可能存在问题"),
        "疑似原片段：%s" % (excerpt or "（无）"),
        "当前识别文本（该字段全文，过长已截断）：",
        current or "（空）",
        "",
        "只按可见证据回答；不确定写 uncertain 且 suggestion 留空；只输出 JSON。",
    ]
    return "\n".join(lines)


def _unwrap(content: Any) -> str:
    text = str(content or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start >= 0 and end > start else text


def parse_response(content: Any) -> dict[str, Any] | None:
    """模型输出 → 规范化结论；JSON 不合法/ verdict 不认识返回 None（不猜）。"""
    text = _unwrap(content)
    if not text:
        return None
    try:
        data = wire.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    verdict = str(data.get("verdict") or "").strip().lower()
    if verdict not in ("match", "mismatch", "uncertain"):
        return None
    observed = str(data.get("observed") or "").strip()
    suggestion = str(data.get("suggestion") or "").strip()
    evidence = str(data.get("evidence") or "").strip()
    reason = str(data.get("reason") or "").strip()
    if verdict != "mismatch":
        suggestion = ""
    return {
        "observed": observed[:4000],
        "verdict": verdict,
        "suggestion": suggestion[:4000],
        "evidence": evidence[:1000],
        "reason": reason[:1000],
    }
