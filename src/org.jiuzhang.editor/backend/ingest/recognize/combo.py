"""文字卷组合路：正文原文直取，只把缺字/位图公式裁图补回原位。

自动档才走这里。公式座失败、分数簇定位不唯一、行内回填缺锚点都进
``unresolved_indexes``，由调用方整题退识别；补不动的题不落半成品。
"""

from __future__ import annotations

from typing import Any, Callable

from . import (
    formula as recognize_formula, inline_backfill, missing_math_images,
    shared as recognize_shared,
)

EDITOR_NS = recognize_formula.EDITOR_NS


def _editor_ext(item: dict[str, Any]) -> dict[str, Any]:
    document = item.get("question") if isinstance(item.get("question"), dict) else {}
    extensions = document.get("extensions")
    if not isinstance(extensions, dict):
        return {}
    editor = extensions.get(EDITOR_NS)
    return editor if isinstance(editor, dict) else {}


def _surface(route: dict[str, Any], step: str, reason: str, detail: str) -> None:
    failures = route.setdefault("failures", [])
    for entry in failures:
        if entry.get("step") == step:
            return
    failures.append({"file": "", "page_no": 0, "step": step,
                     "reason": reason[:400], "detail": detail[:4000],
                     "retryable": True})


def _seat_state(seat_id: str) -> tuple[dict[str, Any] | None, bool, str]:
    from .. import registry

    entry = registry.entry_state(seat_id) if seat_id else None
    if entry is None:
        return None, False, ("自动分流默认公式座「%s」不在模型目录里，"
                             "请到【模型配置】改选就绪座。" % (seat_id or "空"))
    ready = bool(entry.get("state") == "ready" and entry.get("enabled", True))
    if ready:
        return entry, True, ""
    return entry, False, "公式座「%s」未就绪（%s）。" % (
        entry.get("name") or seat_id, entry.get("detail") or "不可用")


def _inline_pairs(stem: str, options: list[dict[str, Any]],
                  spans: list[dict[str, Any]], item: dict[str, Any],
                  page_images: list[dict[str, Any]], pdf_bytes: bytes
                  ) -> tuple[str, list[dict[str, Any]], int]:
    pairs = [(span, str(span.get("_latex") or "")) for span in spans]
    return inline_backfill.apply(stem, options, pairs, item, page_images, pdf_bytes)


async def run_combo(batch_id: str, items: list[dict[str, Any]], indexes: list[int],
                    seat_id: str, route: dict[str, Any],
                    on_progress: Callable[[dict[str, Any]], None] | None,
                    page_images: list[dict[str, Any]],
                    pdf_bytes: bytes) -> dict[str, Any]:
    """只补缺字/行内位图公式；无公式题保持原文直取，不送模型。"""
    entry, seat_ready, seat_reason = _seat_state(seat_id)
    filled_indexes: list[int] = []
    unresolved_indexes: list[int] = []
    pending_marks = 0
    attempted = 0
    backfilled_total = 0
    inline_pending_questions = 0

    for position, index in enumerate(indexes, start=1):
        item = items[index]
        spans = recognize_formula.discover_missing_spans(item, page_images, pdf_bytes)
        if not spans:
            continue
        attempted += 1
        route["note"] = "原文直取第 %d/%d 题：裁出 %d 个缺字/位图公式块，交「%s」转写…" % (
            position, len(indexes), len(spans),
            (entry or {}).get("name") or seat_id or "无")
        route["recognize_progress"] = {"phase": "combo", "done": position,
                                       "total": len(indexes)}
        if on_progress:
            try:
                on_progress(route)
            except Exception:  # noqa: BLE001 - 进度写不进去不影响识别
                pass
        if not seat_ready:
            if recognize_formula.mark_pending(item, batch_id, "ingest.combo_formula"):
                pending_marks += 1
            _surface(route, "识别·公式裁图", seat_reason,
                     "公式座未就绪，公式标待核，正文保留原文直取。")
            continue

        document = dict(item.get("question") or {})
        stem = str(document.get("stem") or "")
        options = list(document.get("options") or [])
        png = recognize_shared.item_image_bytes(item)
        if not png:
            unresolved_indexes.append(index)
            _surface(route, "识别·公式裁图", "题图读不出来，改走整题识别兜底。",
                     "item_image_bytes 为空，缺字公式无图可裁。")
            continue

        inline_spans: list[dict[str, Any]] = []
        changed = False
        failed = ""
        for span in spans:
            origin = str(span.get("origin") or "")
            crop = recognize_formula.crop_png(png, span["bbox"])
            outcome = await recognize_formula.dispatch_piece(entry, crop, origin, item)
            latex = str(outcome.get("latex") or "").strip() if outcome.get("ok") else ""
            if not latex:
                failed = str(outcome.get("detail") or "公式转写为空")
                break
            if origin == "missing_math" and span.get("fraction_lines"):
                replaced = missing_math_images.replace_fraction(stem, span, latex)
                if replaced is None:
                    failed = "分数簇原位回填位置不唯一"
                    break
                stem = replaced
                changed = True
                backfilled_total += 1
                continue
            inline_spans.append({**span, "_latex": latex})

        if failed:
            unresolved_indexes.append(index)
            _surface(route, "识别·公式裁图",
                     "公式没补成功（%s），改走整题识别兜底。" % failed, failed)
            continue

        if inline_spans:
            stem, options, backfilled = _inline_pairs(
                stem, options, inline_spans, item, page_images, pdf_bytes)
            if backfilled < len(inline_spans):
                unresolved_indexes.append(index)
                _surface(route, "识别·行内回填",
                         "行内公式有 %d 处没找到锚点，改走整题识别兜底。"
                         % (len(inline_spans) - backfilled),
                         "已回填 %d 处，余下缺锚点。" % backfilled)
                continue
            changed = changed or backfilled > 0
            backfilled_total += backfilled

        if not changed:
            unresolved_indexes.append(index)
            _surface(route, "识别·公式裁图", "公式块认出来了但没写回正文，改走整题识别兜底。",
                     "replace 结果为空。")
            continue

        document["stem"] = stem
        if options:
            document["options"] = options
        editor = dict(_editor_ext(item))
        editor.pop("formula_pending", None)
        extensions = dict(document.get("extensions") or {})
        extensions[EDITOR_NS] = editor
        document["extensions"] = extensions
        if recognize_shared.save_back(item, document, batch_id, "ingest.combo_formula"):
            filled_indexes.append(index)
        else:
            unresolved_indexes.append(index)
            _surface(route, "识别·公式回填", "回填写不进待审池，改走整题识别兜底。",
                     "save_back 返回 False。")

    return {
        "ok": not unresolved_indexes and not pending_marks,
        "attempted": attempted,
        "filled": len(filled_indexes),
        "filled_indexes": filled_indexes,
        "unresolved_indexes": unresolved_indexes,
        "pending_marks": pending_marks,
        "backfilled": backfilled_total,
        "inline_pending": inline_pending_questions,
        "seat_ready": seat_ready,
        "seat_reason": seat_reason,
        "detail": ("%d 道题公式待核" % pending_marks) if pending_marks else "",
    }
