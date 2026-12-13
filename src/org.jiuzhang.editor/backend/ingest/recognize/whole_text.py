"""整卷文本（云端 MinerU Markdown）暂存与按题号取块：云端清单是真相，裁图只挂图。

整卷结果到手的时机和本地切题是两条线：更常见的是云端先回、本地题块还没切出来
（密度闸拒切、重切、页图缺失）。旧口径把「本地没有占位」当成「云端结果没人要」，
一转身就丢——云端认出的题目清单跟着没了，老师重新切完再点识别时，题干只能由
**裁图**逐题重认，而裁图边界是按上一题的框定的：第 15 题的（2）问落在第 16 题的
图里，认出来就少一问（B-003 实测：题干只剩（1））。

本模块只做一件事：把整卷原文留在批次 route（``whole_markdown``），谁要回填谁按
题号取块。切法复用 ``mineru_whole.split_with_tail``（与正式整卷同一条），块→契约
题目复用 ``whole_anchor.document_of``，这里不写第二套解析，也不补写任何内容。

题号对不上就交回 None——**绝不把相邻题的块硬配给这一题**（沿用既有口径）。
"""

from __future__ import annotations

from typing import Any

STASH_KEY = "whole_markdown"
SHA_KEY = "whole_markdown_sha"
SOURCES_KEY = "stem_sources"
SUMMARY_KEY = "whole_text"
NOTE_STEP = "整卷文本·退回裁图"
MAX_SOURCES = 200


def _digits(text: Any) -> int:
    """题号串 → 整数；认不出回 0（"第 15 题" / "15" / "15.1" 都取头一个数）。"""
    import re

    match = re.search(r"\d{1,3}", str(text or ""))
    return int(match.group()) if match else 0


def number_of(text: Any) -> int:
    """题号（"第 15 题" / "15" / ""）→ 整数；没有题号回 0。"""
    return _digits(text)


def stash(route: Any, markdown: Any, *, sha: Any = "") -> list[int]:
    """把整卷原文留在批次 route 上，返回认出的题号；空文本不覆盖已有暂存。"""
    if not isinstance(route, dict):
        return []
    text = str(markdown or "")
    if not text.strip():
        return []
    route[STASH_KEY] = text
    stamp = str(sha or "")
    if stamp:
        route[SHA_KEY] = stamp
    numbers = [number for number, _body in blocks_of(route)]
    route["markdown_questions"] = numbers
    return numbers


def stashed(route: Any) -> str:
    """取暂存原文；同一批次换了原卷（sha 对不上）就当没有，绝不拿旧卷文配新闻。"""
    if not isinstance(route, dict):
        return ""
    text = str(route.get(STASH_KEY) or "")
    if not text.strip():
        return ""
    latest = str(route.get("source_sha256") or "")
    stamped = str(route.get(SHA_KEY) or "")
    if latest and stamped and latest != stamped:
        return ""
    return text


def entries_of(route: Any) -> list[tuple[int, str, str]]:
    """暂存原文 → [(题号, 块文本, 大题题型)]；切法与正式整卷同一条。"""
    text = stashed(route)
    if not text:
        return []
    from . import mineru_whole  # 切法只有一处；整卷模块反向依赖本文件，只能就地取

    return mineru_whole.split_with_tail_kinds(text)[0]


def blocks_of(route: Any) -> list[tuple[int, str]]:
    """暂存原文 → [(题号, 块文本)]；切法与正式整卷同一条（答案区照样截断）。"""
    return [(number, text) for number, text, _kind in entries_of(route)]


def resolve_entries(route: Any, batch_id: str, expected: Any
                    ) -> tuple[dict[int, tuple[str, str]], list[str]]:
    """按本地题号取块：无号题先用页区域锚点补拆，再按题号**精确**配对。

    返回的每项是 ``(块文本, 大题题型)``；题型为空的题由 ``_document`` 退回
    按选项/作答位等结构兜底，绝不硬塞。
    """
    numbers = sorted({_digits(number) for number in (expected or [])} - {0})
    entries = entries_of(route)
    if not entries:
        return {}, []
    from . import mineru_whole
    from .whole_anchor import region_anchors

    entries, notes = mineru_whole.repair_with_kinds(
        entries, numbers, region_anchors(batch_id))
    return ({int(number): (str(text), str(kind))
             for number, text, kind in entries if int(number) > 0}, notes)


def resolve(route: Any, batch_id: str, expected: Any) -> tuple[dict[int, str], list[str]]:
    """按本地题号取块（只要文本）；题型请用 :func:`resolve_entries`。"""
    entries, notes = resolve_entries(route, batch_id, expected)
    return {number: text for number, (text, _kind) in entries.items()}, notes


def document(block: str, number: int, section: str = "") -> dict[str, Any]:
    """整卷块 → 契约题目；题号写在 source 上，正文一字不动。"""
    from .whole_anchor import document_of

    return document_of(str(block), int(number), section)


def mark(route: Any, number: Any, source: str) -> None:
    """记一条题干来源（``whole`` 整卷文本 / ``crop`` 裁图兜底），供老师复盘。"""
    value = _digits(number)
    if not isinstance(route, dict) or value <= 0:
        return
    sources = route.get(SOURCES_KEY)
    if not isinstance(sources, dict):
        sources = {}
        route[SOURCES_KEY] = sources
    if len(sources) < MAX_SOURCES or str(value) in sources:
        sources[str(value)] = str(source)


def summarize(route: Any, *, whole: list[int], fallback: list[int],
              missing: list[int]) -> dict[str, Any]:
    """把本次回填的来源分布挂上 route，并在缺块时记一条「退回裁图」的说明。"""
    summary = {"whole": len(whole), "fallback": len(fallback),
               "missing": len(missing), "used": len(whole)}
    if isinstance(route, dict):
        route[SUMMARY_KEY] = summary
        if missing:
            note = "整卷文本缺第 %s 题，已退回裁图识别（%d 道）" % (
                "、".join(str(number) for number in missing[:20]), len(missing))
            failures = route.setdefault("failures", [])
            if not any(entry.get("step") == NOTE_STEP for entry in failures):
                failures.append({"file": "", "page_no": 0, "step": NOTE_STEP,
                                 "reason": note[:400], "detail": note[:4000],
                                 "retryable": True, "severity": "warn"})
    return summary
