"""题号链信任门禁：跨页题号链与整卷密度下限（台账:141 欠账，2026-11-18 实测定标）。

两条机械不变量，只判「链可不可信」，不判答案区从哪行开始（T7 仍欠）：
- 跨页题号链：本页最小题号 ≤ 上一页已切最大题号 是回跳；本页最小题号
  > 上一页已切最大题号 + 本页块数 + 1 是向前跳。两者都是答案区编号冒充题号
  （如答案页的「68.45」被当成题号 68），该页不自动切，逐页记 info。
- 密度下限：整卷切出块数 / 参与切题的页数 低于 MIN_QUESTION_DENSITY ⇒ 链基本拿不到，
  整份不自动切，只留页图＋框选。实测见 biz 记录 20261118_a2-image-ingest。

密度分母不是总页数（2026-12-08 修，B-014 事故）：一份 PDF 常把试卷和答案/解析
排在一起，答案页、答题卡、空白页、封面本来就不产题，拿它们当分母会把好卷误判成
坏卷（十校卷 18 块 / 19 页 = 0.95 被拒；扣掉 8 页答案页后 18 / 11 = 1.64 正常）。
分母只扣「已经判成不产题」的页，没有任何文字证据的页照旧留在分母里，闸只会更严。
"""

from __future__ import annotations

from typing import Any

# 块/页。2026-11-18 实测：好卷 3.4–10.0（哈九中扣答案页后 3.4、师大附中 6.67、
# 一中 6.33、庆中 10.0）；台账:141 坏卷 0.1/0.4/0.6。1.0 居中且容得下一页一题。
# 2026-12-08 分母改「参与切题的页数」后阈值不变（禁止为了放卷过闸把门槛改小）。
MIN_QUESTION_DENSITY = 1.0


def _page_no(entry: dict[str, Any]) -> int:
    try:
        return int(entry.get("page") or 0)
    except (TypeError, ValueError):
        return 0


def _numbers(regions: list[dict[str, Any]]) -> list[int]:
    out = []
    for region in regions or []:
        try:
            out.append(int(region.get("no")))
        except (TypeError, ValueError):
            continue
    return out


def _lines_of(lines_by_page: dict[Any, Any] | None, page_no: int) -> list[dict[str, Any]]:
    """版面露出的行按页号取，int/str 两种键都认。"""
    if not lines_by_page:
        return []
    return (lines_by_page.get(page_no) or lines_by_page.get(str(page_no)) or [])


def _furniture_skipped(page_images: list[dict[str, Any]],
                       lines_by_page: dict[Any, Any] | None) -> set[int]:
    """渲染期整页跳过（答题卡/目录/封面/空白）的页号。

    判据不另立：直接复用 render.furniture.skipped_pages 的同一套文字规则。
    没有文字行的页不送判（纯图卷整卷都靠页图切题），守住「无文字层永远不判空白」。
    """
    from ..render import furniture

    ordered = sorted(page_images or [], key=_page_no)
    rows = [{"width": entry.get("width") or 0,
             "height": entry.get("height") or 0,
             "lines": _lines_of(lines_by_page, _page_no(entry))}
            for entry in ordered]
    skipped: set[int] = set()
    for item in furniture.skipped_pages(rows):
        index = int(item.get("page") or 0) - 1
        if 0 <= index < len(ordered):
            page_no = _page_no(ordered[index])
            if page_no > 0:
                skipped.add(page_no)
    return skipped


def splitting_pages(page_images: list[dict[str, Any]],
                    lines_by_page: dict[Any, Any] | None = None,
                    chain_skipped: Any = ()) -> int:
    """参与切题的页数（密度分母）：总页数扣掉已经判成「不产题」的页。

    扣两类，都要求已判成不产题，不靠猜：
    1. 题号链判定的答案/解析页（回跳或向前跳，调用方已清空该页题块）；
    2. 渲染期整页跳过的答题卡/目录/封面/空白页——且这页现在确实没有题块；
       有题块的页绝不因文字像封面就从分母里消失，免得拿分母凑密度。
    没有文字行的页一律留在分母里：纯图卷的空白页认不出来，宁可判严。
    """
    excluded = set(chain_skipped or ())
    furniture_skipped = _furniture_skipped(page_images, lines_by_page)
    pages = 0
    for entry in page_images or []:
        page_no = _page_no(entry)
        if page_no in excluded:
            continue
        if page_no in furniture_skipped and not (entry.get("regions") or []):
            continue
        pages += 1
    return pages


def apply_chain_guards(page_images: list[dict[str, Any]],
                       lines_by_page: dict[int, list[dict[str, Any]]] | None = None,
                       ledger: dict[str, Any] | None = None,
                       file: str = "",
                       stats: dict[str, Any] | None = None) -> list[str]:
    """就地清掉不可信题块；返回批级如实说明。逐页失败走显性化账本。

    stats 传一个 dict 就回填这一卷的密度账（blocks / pages / content_pages /
    excluded_pages），给重切日志与回归断言用，不改判定。
    """
    from ..route import ledger_failure  # 延迟导入：route 反过来引用本模块
    notes: list[str] = []
    lines_by_page = lines_by_page or {}
    previous_max = 0
    past_skip = False
    skipped_pages: set[int] = set()
    for entry in sorted(page_images or [], key=_page_no):
        page_no = _page_no(entry)
        if page_no <= 0:
            continue
        numbers = _numbers(entry.get("regions") or [])
        if not numbers:
            lines = _lines_of(lines_by_page, page_no)
            if lines and ledger is not None:
                if past_skip:
                    reason = ("本页 OCR 认出 %d 行但题号链没命中，疑似解析页续页，"
                              "已跳过自动切题" % len(lines))
                else:
                    reason = ("OCR 认出 %d 行但题号链没命中，本页未自动切题，可在左栏框选切题"
                              % len(lines))
                ledger_failure(ledger, file=file, page_no=page_no,
                               step=f"自动切题·P{page_no}", reason=reason, detail=reason,
                               severity="info" if past_skip else "error")
            continue
        if previous_max and min(numbers) <= previous_max:
            reason = ("本页题号从 %d 回跳（上一页已切到 %d），疑似答案/解析页，"
                      "已跳过自动切题" % (min(numbers), previous_max))
            entry["regions"] = []
            past_skip = True
            skipped_pages.add(page_no)
            if ledger is not None:
                ledger_failure(ledger, file=file, page_no=page_no,
                               step=f"自动切题·P{page_no}", reason=reason, detail=reason,
                               severity="info")
            continue
        # 答案页的「68.45」被 OCR 读成题号 68 时是向前跳，回跳门禁拦不住。
        # 续页的第一个题号最远只到「上一页最大题号 + 本页块数 + 1」（中间允许漏号）；
        # 第一个就超线的页只能是答案/解析页：整页跳过，previous_max 不被它带高。
        ceiling = previous_max + len(numbers) + 1
        if previous_max and min(numbers) > ceiling:
            reason = ("本页最小题号跳到 %d，超出续页上限 %d（上一页已切到 %d、本页 %d 块），"
                      "疑似答案/解析页，已跳过自动切题"
                      % (min(numbers), ceiling, previous_max, len(numbers)))
            entry["regions"] = []
            past_skip = True
            skipped_pages.add(page_no)
            if ledger is not None:
                ledger_failure(ledger, file=file, page_no=page_no,
                               step=f"自动切题·P{page_no}", reason=reason, detail=reason,
                               severity="info")
            continue
        previous_max = max(previous_max, max(numbers))
    total = sum(len(entry.get("regions") or []) for entry in page_images or [])
    pages = splitting_pages(page_images, lines_by_page, skipped_pages)
    if stats is not None:
        stats.update({
            "blocks": total,
            "pages": len(page_images or []),
            "content_pages": pages,
            "excluded_pages": sorted(int(page) for page in skipped_pages),
        })
    if pages and total and total / pages < MIN_QUESTION_DENSITY:
        for entry in page_images:
            entry["regions"] = []
        notes.append("题号密度 %d 块 / %d 题干页 = %.2f 低于下限 %.1f"
                     "（全卷 %d 页，已排除 %d 页答案/解析/空白/封面页），题号链不可信，"
                     "未自动切题，可在左栏框选切题"
                     % (total, pages, total / pages, MIN_QUESTION_DENSITY,
                        len(page_images or []), len(page_images or []) - pages))
    _report_missing(ledger, file, page_images)
    return notes


def _report_missing(ledger: dict[str, Any] | None, file: str,
                    page_images: list[dict[str, Any]]) -> None:
    """存活题块缺号提醒：只报 1..最大题号内的小缺口，整卷没切出时不打扰。"""
    if ledger is None:
        return
    alive = _numbers([r for entry in page_images or []
                      for r in (entry.get("regions") or [])])
    if not alive:
        return
    top = max(alive)
    if top > 30:
        return
    have = set(alive)
    missing = [n for n in range(1, top + 1) if n not in have]
    if not missing or len(missing) > 3:
        return
    from ..route import ledger_failure

    reason = "题号链缺第 %s 题，可能漏切，可在左栏框选补切" % "、".join(
        str(n) for n in missing)
    ledger_failure(ledger, file=file, page_no=0, step="自动切题·漏题",
                   reason=reason, detail=reason, severity="warn")
