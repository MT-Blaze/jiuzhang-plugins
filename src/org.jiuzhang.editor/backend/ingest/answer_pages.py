"""答案页整页识别：先按现有数据判页角色，再把整页交云端，按题号 join 回填。

判页只用已有数据（不先上 AI）：页文本里的「参考答案 / 答案与解析 / 试题解析」
标题、密集的「题号＋选项字母」速查表、切题时被题号链门禁跳过的页、以及有 OCR
行却没有题块的页。识别阶段按页角色分批（速查表页 / 解析页），绝不把题干页混进
同一批；云端只回「题号 → 答案」纯 JSON，图里没有就不返回，绝不编造。

回填与校验在 answer_join：题目清单是唯一锚点，对不上就丢、缺答案就留空并记
体检问题；已有合法答案不覆盖。
"""

from __future__ import annotations

import base64
import re
import time
from typing import Any

from jzo_plugin_sdk import wire

from ..ai.platform import center as ai_center
from ..ai.platform.client import OpenAICompatibleProvider
from ..pending import assets, service
from . import answer_join
from .intake import math_format

__all__ = ["backfill", "detect_answer_pages", "recognize_page_batch"]

MAX_PAGES_PER_CALL = 4
MAX_IMAGE_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = 180
# 答案页现在同时返回 answer + solution，单页长解析比旧版更容易撞到上限；
# 调高的是输出上限，模型按原页内容实际输出，不会平白多烧 token。
MAX_TOKENS = 8000
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".webp": "image/webp"}

_TITLE_WORDS = ("参考答案", "答案与解析", "答案及解析", "参考答案与试题解析",
                "试题解析", "答案详解", "数学答案")
_SKIP_WORDS = ("疑似答案", "疑似解析", "题号链没命中")
_PAIR_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[.．、:：]?\s*([A-H])(?![A-Za-z])")
_SINGLE_NO_RE = re.compile(r"\d{1,2}")
_SINGLE_LETTER_RE = re.compile(r"[A-H]")
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.I)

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
- 填空题的 answer 写原页印出的答案文本；解答题把原页的解答正文放进 solution。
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


def _page_no(entry: dict[str, Any]) -> int:
    try:
        return int(entry.get("page") or 0)
    except (TypeError, ValueError):
        return 0


def _region_text(entry: dict[str, Any]) -> str:
    parts: list[str] = []
    for region in entry.get("regions") or []:
        if not isinstance(region, dict):
            continue
        text = str(region.get("text") or "").strip()
        if text:
            parts.append(text)
    return "\n".join(parts)


def _line_texts(value: Any) -> list[str]:
    lines = value if isinstance(value, list) else []
    texts: list[str] = []
    for line in lines:
        if isinstance(line, dict):
            text = str(line.get("text") or "").strip()
        else:
            text = str(line or "").strip()
        if text:
            texts.append(text)
    return texts


def _page_text(entry: dict[str, Any],
               lines_by_page: dict[Any, Any] | None) -> str:
    parts = [_region_text(entry)]
    if lines_by_page:
        page_no = _page_no(entry)
        lines = (lines_by_page.get(page_no)
                 or lines_by_page.get(str(page_no)) or [])
        parts.extend(_line_texts(lines))
    return "\n".join(part for part in parts if part)


def _has_title(text: str) -> bool:
    for line in text.splitlines():
        raw = line.strip(" \t#*")
        if not raw or len(raw) > 40:
            continue
        if any(word in raw for word in _TITLE_WORDS):
            return True
        if raw in ("答案", "答案：", "答案:") or raw.startswith("答案："):
            return True
    return False


def _table_score(text: str) -> int:
    """密集答案表的机械分：成对题号+字母，或大量单行题号/单行字母。"""
    pairs = len(_PAIR_RE.findall(text))
    singles = 0
    for line in text.splitlines():
        raw = line.strip()
        if _SINGLE_NO_RE.fullmatch(raw) or _SINGLE_LETTER_RE.fullmatch(raw):
            singles += 1
    return max(pairs, singles // 2)


def _density(text: str, entry: dict[str, Any]) -> float:
    try:
        width = float(entry.get("width") or 0)
        height = float(entry.get("height") or 0)
    except (TypeError, ValueError):
        return 0.0
    if width <= 0 or height <= 0:
        return 0.0
    chars = len(re.sub(r"\s+", "", text))
    return chars / (width * height) * 1_000_000.0


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _skipped_pages(route: dict[str, Any] | None) -> dict[int, str]:
    pages: dict[int, str] = {}
    for failure in (route or {}).get("failures") or []:
        if not isinstance(failure, dict):
            continue
        try:
            page_no = int(failure.get("page_no") or 0)
        except (TypeError, ValueError):
            continue
        if page_no <= 0:
            continue
        reason = str(failure.get("reason") or failure.get("detail") or "")
        if not any(word in reason for word in _SKIP_WORDS):
            continue
        # 「最小题号向前跳」多半是真漏切的题干页（中间缺页），不是答案页；
        # 答案页的特征是题号回跳或解析续页，别把跳号页当答案。
        if "跳到" in reason and "回跳" not in reason:
            continue
        pages.setdefault(page_no, reason)
    return pages


def detect_answer_pages(page_images: list[dict[str, Any]],
                        items: list[dict[str, Any]],
                        lines_by_page: dict[Any, Any] | None = None,
                        route: dict[str, Any] | None = None
                        ) -> list[dict[str, Any]]:
    """现有数据判答案页：逐页打分，返回 {page, name, role, score, reasons}。

    题干页承载着题块，哪怕页脚印着「参考答案」也不算答案页——绝不把题干页
    混进答案批。没有文本也没有切题跳过记录的页一律不选，宁缺毋滥。
    """
    item_pages: set[int] = set()
    for item in items or []:
        try:
            item_pages.add(int(item.get("page_no") or 0))
        except (TypeError, ValueError):
            continue
    skipped = _skipped_pages(route)
    texts: dict[int, str] = {}
    for entry in page_images or []:
        page_no = _page_no(entry)
        if page_no > 0:
            texts[page_no] = _page_text(entry, lines_by_page)
    baseline = _median([
        _density(texts[page_no], entry)
        for entry in page_images or []
        for page_no in [_page_no(entry)]
        if page_no > 0 and page_no in item_pages and texts.get(page_no)
    ])
    pages: list[dict[str, Any]] = []
    for entry in sorted(page_images or [], key=_page_no):
        page_no = _page_no(entry)
        if page_no <= 0:
            continue
        text = texts.get(page_no) or ""
        reasons: list[str] = []
        if page_no in item_pages:
            continue
        title = _has_title(text)
        table = _table_score(text)
        skipped_reason = skipped.get(page_no, "")
        text_without_regions = (not _region_text(entry).strip()
                                and len(re.sub(r"\s+", "", text)) >= 40)
        dense = (baseline > 0 and text
                 and _density(text, entry) > baseline * 1.6)
        score = 0
        if title:
            score += 3
            reasons.append("页标题")
        if table >= 3:
            score += 3
            reasons.append("答案速查表(%d)" % table)
        if skipped_reason:
            score += 2
            reasons.append("切题跳过")
        if text_without_regions:
            score += 2
            reasons.append("有行无题块")
        if dense:
            score += 1
            reasons.append("文字密度高")
        # 只有「有行无题块」或「密度高」这类弱信号时宁可不动：答案页必须至少
        # 有一条强证据（标题 / 速查表 / 切题时被判为答案页），绝不靠猜。
        strong = bool(title) or table >= 3 or bool(skipped_reason)
        if not strong or score < 2 or (not text.strip() and not skipped_reason):
            continue
        pages.append({
            "page": page_no,
            "name": str(entry.get("name") or ""),
            "role": "table" if table >= 3 else "solution",
            "score": score,
            "reasons": reasons,
        })
    return pages


def _client(binding: Any) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=REQUEST_TIMEOUT,
        label=binding.name)


_SHRINK_EDGE = 2200


def _shrink(raw: bytes, mime: str) -> tuple[bytes, str]:
    """页图超长边就缩到 2200 再发：原图动辄 3000x5000，四张一起送会撑爆请求。

    Pillow 不在时原样发（不因缩图失败丢页）；缩图只改分辨率，不改内容。
    """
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
    except Exception:  # noqa: BLE001 - 缩图失败就发原图，绝不因此丢页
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
    """模型输出 → [{no, answer, solution}]；解析不出就空，绝不猜。

    answer 与 solution 都按原页逐字接收，只去掉模型包在外面的空白；两个字段
    都为空才丢弃。解析字段允许为空（速查表通常只有答案），不拿答案去补解析。
    """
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
    numbers = [str(page.get("page")) for page in chunk]
    return "、".join(numbers)


MALFORMED_MATH_NOTE = (
    "\n注意：上次输出的数学公式格式不合规。所有数学公式必须用标准 LaTeX"
    "（\\frac、\\sqrt、\\cup、\\complement 等），不要用 a/b、√(...)、≥、≤、∪、∁；"
    "每个 $...$ 必须成对并包住一条完整公式，花括号与 \\left/\\right 必须配对，"
    "不得在集合花括号或「或」字两侧拆开 $。请重新输出完整 JSON。"
)


async def _ask_chunk(client: Any, chunk: list[dict[str, Any]],
                     stats: dict[str, Any], notes: list[str],
                     depth: int = 0, retry: int = 0) -> list[dict[str, Any]]:
    """一次多图请求；输出被截断就一分为二重发，单页仍截断则整页弃用。

    返回的公式若定界/花括号/\\left\\right 不配对或仍是纯文本写法，同一批图重试一次；
    重试后仍不合规的交给 answer_join 的门禁拒收，绝不让坏公式落库。
    """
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
            # 答案页整页识别是独立角色：task 与逐题识别分开，定位写页号。
            temperature=0.0, max_tokens=MAX_TOKENS, images=images,
            task="answer_page", spot="第 %s 页" % _page_label(used))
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
        first = await _ask_chunk(client, used[:middle], stats, notes, depth + 1, retry)
        second = await _ask_chunk(client, used[middle:], stats, notes, depth + 1, retry)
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
        again = await _ask_chunk(client, used, stats, notes, depth, 1)
        if again:
            answers = again
    for answer in answers:
        answer["page"] = used[0].get("page")
    return answers


async def recognize_page_batch(pages: list[dict[str, Any]], *,
                               client: Any = None,
                               binding: Any = None) -> dict[str, Any]:
    """只送答案页（角色已在判页时筛过），按页序分批；返回答案、调用数与 token。"""
    started = time.monotonic()
    if client is None:
        client = _client(binding)
    ordered = sorted([page for page in (pages or []) if isinstance(page, dict)],
                     key=lambda page: int(page.get("page") or 0))
    stats: dict[str, Any] = {"calls": 0, "prompt_tokens": 0,
                             "completion_tokens": 0}
    notes: list[str] = []
    answers: list[dict[str, Any]] = []
    for start in range(0, len(ordered), MAX_PAGES_PER_CALL):
        chunk = ordered[start:start + MAX_PAGES_PER_CALL]
        answers.extend(await _ask_chunk(client, chunk, stats, notes))
    return {
        "ok": bool(answers),
        "answers": answers,
        "calls": int(stats["calls"]),
        "prompt_tokens": int(stats["prompt_tokens"]),
        "completion_tokens": int(stats["completion_tokens"]),
        "elapsed_ms": int((time.monotonic() - started) * 1000),
        "notes": notes,
    }


def _warn(route: dict[str, Any], reason: str, severity: str = "warn") -> None:
    route.setdefault("failures", []).append({
        "file": "", "page_no": 0, "step": "答案页识别",
        "reason": str(reason)[:400], "detail": "", "retryable": True,
        "severity": severity})


def _numbers(values: list[int], limit: int = 20) -> str:
    shown = "、".join(str(value) for value in values[:limit])
    if len(values) > limit:
        shown += " 等 %d 个" % len(values)
    return shown or "无"


async def backfill(batch_id: str, layout: dict[str, Any] | None,
                   route: dict[str, Any]) -> dict[str, Any]:
    """整页识别答案页并按题号回填；任何异常都不许拖垮本批识别。"""
    try:
        return await _run_backfill(batch_id, layout, route)
    except Exception as exc:  # noqa: BLE001 - 答案页只是增强，失败留空
        _warn(route, "答案页识别异常（%s），未回填" % str(exc)[:200])
        return {"handled": False}


async def _run_backfill(batch_id: str, layout: dict[str, Any] | None,
                        route: dict[str, Any]) -> dict[str, Any]:
    """backfill 的实体：读页图 → 判页 → 云端整页识别 → join 回填。"""
    try:
        snapshot = service.list_batch_questions(batch_id)
    except Exception:  # noqa: BLE001 - 读不到就当没有答案页，不让整批失败
        return {"handled": False}
    items = snapshot.get("items") or []
    page_images = snapshot.get("page_images") or []
    if not items or not page_images:
        return {"handled": False}
    stored_route = snapshot.get("route") if isinstance(snapshot.get("route"), dict) else {}
    pages = detect_answer_pages(page_images, items,
                                (layout or {}).get("lines_by_page"), stored_route)
    if not pages:
        return {"handled": False}
    binding = ai_center.resolve_task("ocr")
    if not binding.is_configured:
        _warn(route, "答案页 %d 页未识别：未指派【视觉识别(OCR)】可用模型，未回填"
              % len(pages))
        return {"handled": False, "pages": pages}
    outcome = await recognize_page_batch(pages, binding=binding)
    cost = {
        "pages": [page["page"] for page in pages],
        "roles": {page["page"]: page["role"] for page in pages},
        "calls": outcome["calls"],
        "prompt_tokens": outcome["prompt_tokens"],
        "completion_tokens": outcome["completion_tokens"],
        "elapsed_ms": outcome["elapsed_ms"],
        "answered": len(outcome["answers"]),
    }
    if not outcome["ok"]:
        for note in outcome["notes"]:
            _warn(route, note)
        route["answer_pages"] = cost
        return {"handled": False, "pages": pages, "cost": cost}
    try:
        fresh = service.list_batch_questions(batch_id).get("items") or items
    except Exception:  # noqa: BLE001 - 刷新失败就用手上的这一份
        fresh = items
    warnings: list[str] = []
    # 先修错位解析：answer 里的长解析移进 solution 并清空，再按题号补答案，
    # 避免新答案覆盖掉那段解析正文。
    repaired = answer_join.repair_misplaced_solutions(fresh, warnings)
    plan_data = answer_join.plan(fresh, outcome["answers"], warnings)
    applied = answer_join.apply(fresh, plan_data, warnings)
    unique: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in list(applied) + list(repaired):
        marker = id(item)
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(item)
    repaired_numbers = [answer_join.document_no((item.get("question") or {}))
                        for item in repaired]
    applied_numbers = [answer_join.document_no((item.get("question") or {}))
                       for item in applied]
    filled_numbers = sorted(number for number in applied_numbers if number is not None)
    cost.update({
        "filled": len(filled_numbers),
        "filled_numbers": filled_numbers,
        "missing": plan_data["missing_answer_numbers"],
        "dropped": plan_data["dropped"],
        "rejected": plan_data["rejected"],
        "skipped": plan_data["skipped"],
        "repaired": [number for number in repaired_numbers if number is not None],
        "notes": outcome["notes"],
    })
    route["answer_pages"] = cost
    if unique:
        origin = str(unique[0].get("origin") or "ingest.ai_ocr")
        try:
            service.save_draft(
                [{"question": item.get("question"), "pending_id": item.get("id"),
                  "page_no": item.get("page_no")} for item in unique],
                batch_id=batch_id, origin=origin)
        except Exception as exc:  # noqa: BLE001 - 写不回去要显性报错
            _warn(route, "答案页回填写回失败（%s），补好的 %d 题未落库"
                  % (exc, len(unique)), severity="error")
            return {"handled": True, "pages": pages, "cost": cost}
    summary = ("答案页整页识别：%d 页、%d 次调用、补 %d 题（第 %s 题）"
               % (len(pages), outcome["calls"], len(filled_numbers),
                  _numbers(filled_numbers)))
    if plan_data["missing_answer_numbers"]:
        summary += "；答案页没覆盖第 %s 题" % _numbers(plan_data["missing_answer_numbers"])
    if plan_data["dropped"]:
        summary += "；对不上题号丢弃 %d 条" % len(plan_data["dropped"])
    if plan_data["rejected"]:
        summary += "；校验拒绝 %d 条" % len(plan_data["rejected"])
    if repaired_numbers:
        summary += "；解析错位修复 %d 题" % len(repaired_numbers)
    _warn(route, summary)
    for message in warnings:
        _warn(route, message)
    return {"handled": True, "pages": pages, "cost": cost,
            "filled": len(filled_numbers)}
