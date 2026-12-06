"""题号链信任门禁：跨页题号链与整卷密度下限（台账:141 欠账，2026-11-18 实测定标）。

两条机械不变量，只判「链可不可信」，不判答案区从哪行开始（T7 仍欠）：
- 跨页题号链：本页最小题号 ≤ 上一页已切最大题号 是回跳；本页最小题号
  > 上一页已切最大题号 + 本页块数 + 1 是向前跳。两者都是答案区编号冒充题号
  （如答案页的「68.45」被当成题号 68），该页不自动切，逐页记 info。
- 密度下限：整卷切出块数 / 页数 低于 MIN_QUESTION_DENSITY ⇒ 链基本拿不到，
  整份不自动切，只留页图＋框选。实测见 biz 记录 20261118_a2-image-ingest。
"""

from __future__ import annotations

from typing import Any

# 块/页。2026-11-18 实测：好卷 3.4–10.0（哈九中扣答案页后 3.4、师大附中 6.67、
# 一中 6.33、庆中 10.0）；台账:141 坏卷 0.1/0.4/0.6。1.0 居中且容得下一页一题。
MIN_QUESTION_DENSITY = 1.0


def _numbers(regions: list[dict[str, Any]]) -> list[int]:
    out = []
    for region in regions or []:
        try:
            out.append(int(region.get("no")))
        except (TypeError, ValueError):
            continue
    return out


def apply_chain_guards(page_images: list[dict[str, Any]],
                       lines_by_page: dict[int, list[dict[str, Any]]] | None = None,
                       ledger: dict[str, Any] | None = None,
                       file: str = "") -> list[str]:
    """就地清掉不可信题块；返回批级如实说明。逐页失败走显性化账本。"""
    from ..route import ledger_failure  # 延迟导入：route 反过来引用本模块
    notes: list[str] = []
    lines_by_page = lines_by_page or {}
    previous_max = 0
    past_skip = False
    for entry in sorted(page_images or [], key=lambda e: int(e.get("page") or 0)):
        try:
            page_no = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            continue
        numbers = _numbers(entry.get("regions") or [])
        if not numbers:
            if lines_by_page.get(page_no) and ledger is not None:
                if past_skip:
                    reason = ("本页 OCR 认出 %d 行但题号链没命中，疑似解析页续页，"
                              "已跳过自动切题" % len(lines_by_page[page_no]))
                else:
                    reason = ("OCR 认出 %d 行但题号链没命中，本页未自动切题，可在左栏框选切题"
                              % len(lines_by_page[page_no]))
                ledger_failure(ledger, file=file, page_no=page_no,
                               step=f"自动切题·P{page_no}", reason=reason, detail=reason,
                               severity="info" if past_skip else "error")
            continue
        if previous_max and min(numbers) <= previous_max:
            reason = ("本页题号从 %d 回跳（上一页已切到 %d），疑似答案/解析页，"
                      "已跳过自动切题" % (min(numbers), previous_max))
            entry["regions"] = []
            past_skip = True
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
            if ledger is not None:
                ledger_failure(ledger, file=file, page_no=page_no,
                               step=f"自动切题·P{page_no}", reason=reason, detail=reason,
                               severity="info")
            continue
        previous_max = max(previous_max, max(numbers))
    total = sum(len(entry.get("regions") or []) for entry in page_images or [])
    pages = len(page_images or [])
    if pages and total and total / pages < MIN_QUESTION_DENSITY:
        for entry in page_images:
            entry["regions"] = []
        notes.append("题号密度 %d 块 / %d 页 = %.2f 低于下限 %.1f，题号链不可信，"
                     "未自动切题，可在左栏框选切题"
                     % (total, pages, total / pages, MIN_QUESTION_DENSITY))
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