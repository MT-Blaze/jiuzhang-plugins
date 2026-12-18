"""答案页整页视觉识别：只服务没有 MinerU 整卷原文的批次（如云端 AI OCR / 本地 VLM）。

按页把答案页图片交【视觉识别(OCR)】模型逐字转录成 {no, answer, solution}，
再由 ``answer_pages`` 走同一套 answer_join 校验与回填。模型只照抄原页，
不自己解题、不推公式；公式格式不合规会重试一次，仍不合规交给 join 门禁拒收。
"""

from __future__ import annotations

import base64
import re
import time
from typing import Any

from jzo_plugin_sdk import wire

from ..ai.platform.client import OpenAICompatibleProvider
from ..pending import assets
from .intake import math_format

__all__ = ["ANSWER_PROMPT", "recognize_page_batch"]

MAX_PAGES_PER_CALL = 4
MAX_IMAGE_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = 180
# 答案页同时返回 answer + solution，单页长解析容易撞到输出上限；按原页实际输出。
MAX_TOKENS = 8000
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp"}
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)
_SHRINK_EDGE = 2200

ANSWER_PROMPT = r"""你是试卷答案页转录助手。下面给你同一份试卷的答案页图片，按原卷页序排列。
只做逐字转录：原页印了什么就照抄什么，不改写、不修正、不补全、不润色、不自己解题。
只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。格式：
{"answers":[{"no":1,"answer":"A","solution":""},{"no":6,"answer":"(1) 2","solution":"解：..."}]}
规则：
- no 是原卷题号（整数），必须与答案页上印的题号一致。
- answer 只照抄答案页上该题印出的答案或结论；解析里没有单列答案就留空字符串 ""。
- solution 只照抄答案页上该题印出的解析/解答正文；原页没有解析就留空字符串 ""。
- 某题只印了【答案】、下面没有紧接着的【详解】/【解析】时，solution 必须留空 ""；
  严禁把下一题或别题的解析挪给本题，也不许自己推导补写。
- 选择题的 answer 只写选项字母（如 "A" 或 "AB"），不要写选项内容；不要用选项内容反推字母。
- 填空题的 answer 写原页印出的答案文本。
- 解答/证明题：原页印出的最终结论（含各小问结论，如「(1)… (2)…」）写进 answer；
  原页还印有完整推导/解答过程时，把过程照抄进 solution；原页只有结论、没有过程时
  solution 留空字符串。
- answer 和 solution 都必须是原页文字，保持公式、符号、顺序原样；看不清就不输出那一条。
- 所有数学公式必须转录成标准 LaTeX，不要用纯文本数学或 Unicode 符号凑合：
  分式写 \frac{...}{...} 或 \dfrac{...}{...}（不要写 a/b）；根号写 \sqrt{...}
  （不要写 √(...)）；不等号写 \geqslant / \leqslant / \gt / \lt（不要写 ≥、≤）；
  集合运算写 \cup / \cap / \complement_{U}A（不要写 ∪、∁）；上下标写 ^{...} / _{...}。
  公式表达方式按 LaTeX 规范，文字、符号含义与顺序仍照原页。
- 每个 $...$ 必须成对并包住一条完整公式，花括号与 \left / \right 必须配对：
  不得在 \{...\} 集合花括号中间、尤其「或」字两侧把一条公式拆成两个 $...$；
  「或」可写在公式外，或写成 \text{或} 放在完整花括号内，但整条集合式只能有一个 $...$。
- 答案页可能是「题号 1 2 3…」加「答案 A B C…」的速查表，也可能是逐题「17. 解：…」，
  两种都要读；速查表通常只有 answer，solution 留空。
- 图里没有的题不要输出；绝不编造、绝不自己解题、绝不按顺序补题号、绝不补写原页没有的解析。
- 同一题在多张图重复出现时，保留第一次出现的完整内容；两段内容不同就保留第一次。
- 如果某张图不是答案页（只有题干和选项、没有印答案），不要为它返回任何条目。
- 只输出纯 JSON，不要任何别的内容。"""

MALFORMED_MATH_NOTE = (
    "\n注意：上次输出的数学公式格式不合规。所有数学公式必须用标准 LaTeX"
    "（\\frac、\\sqrt、\\cup、\\complement 等），不要用 a/b、√(...)、≥、≤、∪、∁；"
    "每个 $...$ 必须成对并包住一条完整公式，花括号与 \\left/\\right 必须配对，"
    "不得在集合花括号或「或」字两侧拆开 $。请重新输出完整 JSON。"
)


def _client(binding: Any) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=REQUEST_TIMEOUT,
        label=binding.name)


def _shrink(raw: bytes, mime: str) -> tuple[bytes, str]:
    """页图超长边缩到 2200 再发：原图 3000×5000，四张一起送会撑爆请求。"""
    try:
        import io

        from PIL import Image

        with Image.open(io.BytesIO(raw)) as image:
            if max(image.size) <= _SHRINK_EDGE:
                return raw, mime
            image = image.convert("RGB")
            image.thumbnail((_SHRINK_EDGE, _SHRINK_EDGE))
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=88)
            return buffer.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001 - 缩图失败就发原图
        return raw, mime


def _image_data_url(name: str) -> str:
    text = str(name or "").strip()
    if not text:
        return ""
    try:
        raw = assets.asset_path(text).read_bytes()
    except Exception:  # noqa: BLE001 - 页图不在就不出网
        return ""
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        return ""
    suffix = ("." + text.rsplit(".", 1)[-1].lower()) if "." in text else ""
    mime = _MIME.get(suffix, "image/png")
    raw, mime = _shrink(raw, mime)
    return "data:" + mime + ";base64," + base64.b64encode(raw).decode("ascii")


def _unwrap(content: str) -> str:
    text = str(content or "").strip()
    fence = _FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start >= 0 and end > start else text


def _parse_answers(content: str) -> list[dict[str, Any]]:
    """模型输出 → [{no, answer, solution}]；解析不出就空，绝不猜。"""
    text = _unwrap(content)
    if not text:
        return []
    try:
        document = wire.loads(text)
    except (TypeError, ValueError):
        return []
    raw = document.get("answers") if isinstance(document, dict) else document
    if not isinstance(raw, list):
        return []
    answers: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        try:
            number = int(entry.get("no"))
        except (TypeError, ValueError):
            continue
        answer = str(entry.get("answer") or "").strip()
        solution = str(entry.get("solution") or "").strip()
        if number <= 0 or (not answer and not solution):
            continue
        answers.append({"no": number, "answer": answer, "solution": solution})
    return answers


def _page_label(chunk: list[dict[str, Any]]) -> str:
    return "、".join(str(page.get("page")) for page in chunk)


async def _ask_chunk(client: Any, chunk: list[dict[str, Any]],
                     stats: dict[str, Any], notes: list[str],
                     depth: int = 0, retry: int = 0,
                     reasoning_effort: str = "") -> list[dict[str, Any]]:
    """一次多图请求；输出被截断就一分为二重发，公式不合规同一批重试一次。"""
    images: list[str] = []
    used: list[dict[str, Any]] = []
    for page in chunk:
        data_url = _image_data_url(str(page.get("name") or ""))
        if not data_url:
            notes.append("第 %s 页图读不到，未送云端" % page.get("page"))
            continue
        images.append(data_url)
        used.append(page)
    if not images:
        return []
    stats["calls"] += 1
    user_message = "共 %d 张答案页图片，请逐字转录每题的答案与解析，只输出 JSON。" % len(images)
    if retry:
        user_message += MALFORMED_MATH_NOTE
    try:
        result = await client.chat_completion(
            system_prompt=ANSWER_PROMPT,
            user_message=user_message,
            temperature=0.0, max_tokens=MAX_TOKENS, images=images,
            task="answer_page", spot="第 %s 页" % _page_label(used),
            reasoning_effort=reasoning_effort)
    except Exception as exc:  # noqa: BLE001 - 单批失败只影响这批
        notes.append("答案页（第 %s 页）识别失败：%s" % (_page_label(used), str(exc)[:200]))
        return []
    usage = result.get("usage") if isinstance(result, dict) else None
    if isinstance(usage, dict):
        stats["prompt_tokens"] += int(usage.get("prompt_tokens") or 0)
        stats["completion_tokens"] += int(usage.get("completion_tokens") or 0)
    finish = str((result or {}).get("finish_reason") or "").strip().lower()
    content = str((result or {}).get("content") or "")
    if finish in ("length", "max_tokens") and len(used) > 1 and depth < 2:
        middle = len(used) // 2
        first = await _ask_chunk(client, used[:middle], stats, notes, depth + 1,
                                 retry, reasoning_effort)
        second = await _ask_chunk(client, used[middle:], stats, notes, depth + 1,
                                  retry, reasoning_effort)
        return first + second
    if finish in ("length", "max_tokens"):
        notes.append("答案页（第 %s 页）输出被截断，未采用" % _page_label(used))
        return []
    answers = _parse_answers(content)
    if not answers:
        notes.append("答案页（第 %s 页）没返回可解析的答案 JSON" % _page_label(used))
    malformed = any(
        math_format.math_format_reasons(answer.get("answer"))
        or math_format.math_format_reasons(answer.get("solution"))
        for answer in answers
    )
    if malformed and retry == 0:
        notes.append("答案页（第 %s 页）公式格式不合规，重试一次" % _page_label(used))
        again = await _ask_chunk(client, used, stats, notes, depth, 1, reasoning_effort)
        if again:
            answers = again
    for answer in answers:
        answer["page"] = used[0].get("page")
    return answers


async def recognize_page_batch(pages: list[dict[str, Any]], *,
                               client: Any = None,
                               binding: Any = None) -> dict[str, Any]:
    """只送答案页，按页序分批；返回答案、调用数与 token。"""
    started = time.monotonic()
    if client is None:
        client = _client(binding)
    ordered = sorted([page for page in (pages or []) if isinstance(page, dict)],
                     key=lambda page: int(page.get("page") or 0))
    stats: dict[str, Any] = {"calls": 0, "prompt_tokens": 0,
                             "completion_tokens": 0}
    notes: list[str] = []
    answers: list[dict[str, Any]] = []
    effort = str(getattr(binding, "reasoning_effort", "") or "") if binding is not None else ""
    for start in range(0, len(ordered), MAX_PAGES_PER_CALL):
        chunk = ordered[start:start + MAX_PAGES_PER_CALL]
        answers.extend(await _ask_chunk(client, chunk, stats, notes,
                                        reasoning_effort=effort))
    return {
        "ok": bool(answers),
        "answers": answers,
        "calls": int(stats["calls"]),
        "prompt_tokens": int(stats["prompt_tokens"]),
        "completion_tokens": int(stats["completion_tokens"]),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "notes": notes,
    }
