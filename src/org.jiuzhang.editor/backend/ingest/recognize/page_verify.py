"""原页视觉复核（参考 MathBank「独立核对、改后重核」口径）。

回填完成的题卡对照原卷第 N 页整页图做一次独立视觉复核：
1. 第一次核对：原页图 + 当前题卡字段 → verdict=pass / mismatch / uncertain；
   mismatch 必须给出具体字段问题与建议修正（仅 stem / options / solution）；
2. 需要修正时：在副本上应用 → 再独立复核一次（改后重核），第二次 pass 才采纳；
3. 通过写回执 verified_by="vision" + verified_output_sha256；不确定/未通过
   只记 vision_review 提示，不冒充已核；人工再改题由 source_evidence 指纹作废回执。
"""

from __future__ import annotations

import asyncio
import base64
import copy
import datetime
import json
import re
from typing import Any, Callable

from ...ai.platform import center as ai_center
from ...ai.platform.client import OpenAICompatibleProvider
from ...pending import assets
from ..intake import source_evidence

MAX_PAGE_BYTES = 8 * 1024 * 1024
REQUEST_TIMEOUT = 240
CONCURRENCY = 3
ALLOWED_FIELDS = ("stem", "options", "solution")

VERIFY_PROMPT = r"""你是数学试卷原页核对员。给你一张原卷整页图（第 N 页）和这道题的结构化结果，请逐项对照原页。
只输出一个 JSON 对象，不要解释、不要代码块：
{"verdict":"pass|mismatch|uncertain","issues":[{"field":"stem|options|answer|solution","problem":"具体差异","corrected":"按原页逐字给出的修正内容"}],"reason":"一句话依据"}
规则：
1. 只在原页能明确证明不一致时才判 mismatch；看不清或有歧义判 uncertain，绝不凭题意猜测。
2. stem / solution 的 corrected 必须是修正后的**完整字段内容**（含 LaTeX 与 $ 定界符），
   绝不能只给有差异的片段或一行公式；solution 要保留整段解析，只改与原页不一致的字句，
   不改写、不润色。
3. options 的 corrected 仅在选项文字/标号与原页不符时给出完整 JSON 数组字符串，如 [{"key":"A","content":"..."}]。
4. answer 有差异只写 issue 不要求 corrected；不自行解题。
5. 全部一致判 pass，issues 留空数组。"""

CONFIRM_PROMPT = r"""你是数学试卷原页校对复核员。下面给出按原页修正后的题目结果，请再次独立对照原卷整页图，确认修正是否正确、是否与原文一致。
只输出一个 JSON 对象：{"verdict":"pass|mismatch|uncertain","reason":"一句话依据"}。
只有修正内容确与原页一致才判 pass；仍不一致或看不清判 mismatch/uncertain。"""


def _page_data_url(page_images: list[dict[str, Any]], page_no: int) -> str:
    for entry in page_images or []:
        if not isinstance(entry, dict):
            continue
        try:
            if int(entry.get("page") or 0) != int(page_no):
                continue
        except (TypeError, ValueError):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        try:
            raw = assets.asset_path(name).read_bytes()
        except Exception:  # noqa: BLE001 - 页图不在就不出网
            continue
        if not raw or len(raw) > MAX_PAGE_BYTES:
            continue
        suffix = ("." + name.rsplit(".", 1)[-1].lower()) if "." in name else ""
        mime = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(
            suffix, "image/png")
        return "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii"))
    return ""


def _answer_text(document: dict[str, Any]) -> str:
    answer = document.get("answer")
    if isinstance(answer, dict):
        return str(answer.get("final") or answer.get("content")
                   or answer.get("answer_content") or "").strip()
    return str(answer or "").strip()


def _fields_of(document: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": document.get("type") or "",
        "stem": str(document.get("stem") or ""),
        "options": [{"key": str(row.get("key") or ""), "content": str(row.get("content") or "")}
                    for row in (document.get("options") or []) if isinstance(row, dict)],
        "answer": _answer_text(document),
        "solution": str(document.get("solution") or ""),
    }


def _parse_json(content: Any) -> dict[str, Any]:
    text = str(content or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except Exception:  # noqa: BLE001 - 坏 JSON 按不确定处理
        return {}
    return data if isinstance(data, dict) else {}


def _apply_corrections(document: dict[str, Any], issues: list[dict[str, Any]]) -> list[str]:
    changed: list[str] = []
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        field = str(issue.get("field") or "")
        corrected = issue.get("corrected")
        if field not in ALLOWED_FIELDS or corrected is None:
            continue
        if field in ("stem", "solution") and isinstance(corrected, str) and corrected.strip():
            original = str(document.get(field) or "").strip()
            fixed = corrected.strip()
            # 模型有时把「有差异的那一句」当成整段 corrected 交回来；整段替换会把
            # 完整题干/解析截成一小截（如长解析只剩一行公式）。长度骤减一律不采纳。
            if original and len(original) >= 40 and len(fixed) < int(len(original) * 0.5):
                continue
            if field == "stem":
                document["stem"] = fixed
                changed.append("stem")
            else:
                solutions = document.get("solutions")
                if isinstance(solutions, list) and solutions and isinstance(solutions[0], dict):
                    solutions[0]["content"] = fixed
                document["solution"] = fixed
                changed.append("solution")
        elif field == "options":
            rows = corrected
            if isinstance(corrected, str):
                try:
                    rows = json.loads(corrected)
                except Exception:  # noqa: BLE001 - 修正格式不对不采纳
                    continue
            if (isinstance(rows, list) and 2 <= len(rows) <= 8
                    and all(isinstance(row, dict) and str(row.get("key") or "").strip()
                            and str(row.get("content") or "").strip() for row in rows)):
                document["options"] = [{"key": str(row["key"]).strip().upper(),
                                        "content": str(row["content"]).strip()}
                                       for row in rows]
                changed.append("options")
    return changed


def _review_record(document: dict[str, Any], payload: dict[str, Any]) -> None:
    editor = source_evidence._editor(document)
    if editor is None:
        return
    evidence = editor.get(source_evidence.EVIDENCE_KEY)
    if not isinstance(evidence, dict):
        evidence = {}
        editor[source_evidence.EVIDENCE_KEY] = evidence
    evidence["vision_review"] = {
        "verdict": str(payload.get("verdict") or "uncertain"),
        "issues": payload.get("issues") if isinstance(payload.get("issues"), list) else [],
        "reason": str(payload.get("reason") or "")[:400],
    }


async def _ask(client: OpenAICompatibleProvider, system: str, user: str,
               images: list[str] | str, spot: str) -> dict[str, Any]:
    image_list = [images] if isinstance(images, str) else list(images)
    result = await client.chat_completion(
        system_prompt=system, user_message=user, temperature=0.0,
        max_tokens=2000, images=image_list, task="ocr", spot=spot)
    return _parse_json(result.get("content"))


def _page_images_for_verify(page_images: list[dict[str, Any]], page_nos: list[int]
                            ) -> list[str]:
    images: list[str] = []
    for page_no in page_nos:
        url = _page_data_url(page_images, page_no)
        if url:
            images.append(url)
    return images


async def verify_document(document: dict[str, Any], page_images: list[dict[str, Any]],
                          page_no: int, binding: Any, number: int,
                          semaphore: asyncio.Semaphore | None = None, *,
                          pages: list[int] | None = None) -> dict[str, Any]:
    """复核单题；原地更新 document 的 source_evidence；返回 {status, corrected}。

    跨页题（``pages`` 给了多页）把所有涉及页图一起送复核，避免只看首页把后页解析
    误判成「多出来的内容」再改写回半截。
    """
    page_nos = [int(value) for value in (pages or []) if int(value or 0) > 0]
    if len(page_nos) > 1:
        images = _page_images_for_verify(page_images, page_nos)
        if not images:
            return {"status": "skipped", "reason": "原页图不可用"}
        page_label = "、".join(str(value) for value in page_nos)
        page_ref = "第 %s 页" % page_label
    else:
        page_ref_no = page_nos[0] if page_nos else page_no
        image = _page_data_url(page_images, page_ref_no)
        if not image:
            return {"status": "skipped", "reason": "原页图不可用"}
        images = [image]
        page_ref = "第 %d 页" % page_ref_no
    client = OpenAICompatibleProvider(
        api_key=binding.api_key, base_url=binding.base_url,
        default_model=binding.model, timeout=REQUEST_TIMEOUT, label=binding.name)
    spot = "第 %d 题原页复核" % number
    user = "原卷页码：%s。\n题目结构化结果：\n%s" % (
        page_ref, json.dumps(_fields_of(document), ensure_ascii=False))
    semaphore = semaphore or asyncio.Semaphore(CONCURRENCY)
    async def run() -> dict[str, Any]:
        try:
            first = await _ask(client, VERIFY_PROMPT, user, images, spot)
        except Exception as exc:  # noqa: BLE001 - 复核失败不影响已回填题卡
            return {"status": "error", "reason": str(exc)[:200]}
        verdict = str(first.get("verdict") or "").strip().lower()
        if verdict == "pass":
            _review_record(document, {"verdict": "pass", "reason": first.get("reason")})
            source_evidence.mark_verified(document, by="vision")
            return {"status": "pass", "corrected": []}
        if verdict != "mismatch":
            _review_record(document, {"verdict": "uncertain", "reason": first.get("reason"),
                                      "issues": first.get("issues")})
            return {"status": "uncertain", "corrected": []}
        candidate = copy.deepcopy(document)
        changed = _apply_corrections(candidate, first.get("issues") or [])
        if not changed:
            _review_record(document, {"verdict": "mismatch", "reason": first.get("reason"),
                                      "issues": first.get("issues")})
            return {"status": "mismatch", "corrected": []}
        confirm_user = "原卷页码：%s。\n修正后题目结构化结果：\n%s\n修正字段：%s" % (
            page_ref, json.dumps(_fields_of(candidate), ensure_ascii=False), "、".join(changed))
        try:
            second = await _ask(client, CONFIRM_PROMPT, confirm_user, images,
                                spot + "·复核")
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "reason": str(exc)[:200]}
        if str(second.get("verdict") or "").strip().lower() != "pass":
            _review_record(document, {"verdict": "uncertain",
                                      "reason": "修正未通过二次复核：" + str(second.get("reason") or ""),
                                      "issues": first.get("issues")})
            return {"status": "not_confirmed", "corrected": []}
        for field in changed:
            if field == "stem":
                document["stem"] = candidate["stem"]
            elif field == "options":
                document["options"] = candidate["options"]
            elif field == "solution":
                document["solution"] = candidate["solution"]
                if isinstance(candidate.get("solutions"), list):
                    document["solutions"] = candidate["solutions"]
        _review_record(document, {"verdict": "pass",
                                  "reason": "修正经二次独立复核通过：" + str(second.get("reason") or ""),
                                  "issues": first.get("issues")})
        source_evidence.mark_verified(document, by="vision")
        return {"status": "corrected", "corrected": changed}
    async with semaphore:
        return await run()


async def verify_many(prepared: list[tuple[int, dict[str, Any], int]],
                      page_images: list[dict[str, Any]], binding: Any,
                      on_progress: Callable[[str], None] | None = None
                      ) -> dict[str, int]:
    """批量复核 [(题号, 文档, 页码[, 页列表])]；返回各状态计数。"""
    semaphore = asyncio.Semaphore(CONCURRENCY)
    if not getattr(binding, "is_configured", False):
        return {"pass": 0, "corrected": 0, "uncertain": 0, "mismatch": 0,
                "skipped": len(prepared), "error": 0, "not_confirmed": 0}
    tasks = []
    for row in prepared:
        number, doc, page_no = row[0], row[1], row[2]
        pages = list(row[3]) if len(row) > 3 and row[3] else None
        tasks.append(asyncio.create_task(verify_document(
            doc, page_images, page_no, binding, number, semaphore, pages=pages)))
    counts = {"pass": 0, "corrected": 0, "uncertain": 0, "mismatch": 0,
              "skipped": 0, "error": 0, "not_confirmed": 0}
    done = 0
    for task in asyncio.as_completed(tasks):
        outcome = await task
        done += 1
        status = str(outcome.get("status") or "error")
        counts[status] = counts.get(status, 0) + 1
        if on_progress is not None:
            try:
                on_progress("原页视觉复核中：%d/%d 题" % (done, len(tasks)))
            except Exception:  # noqa: BLE001
                pass
    return counts


__all__ = ["verify_document", "verify_many"]
