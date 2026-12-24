"""解析路由账本与自动切图（从 ``ingest.service`` 拆出；具体引擎在 layout/ 与 recognize/）。

本模块只做三件事：解析体检 → 批次路由标记；页图题块 → 自动切图入池；
切完题后的坏题统计与「交给识别调度员」。版面探测与识别算法本身归
``app.core.ingest.layout`` / ``app.core.ingest.recognize``，这里只传参、只记账。
"""

from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any, Callable

from . import quality as ingest_quality
from .render import service as page_render
from .render import tailcut
from .layout import router as layout_router
from .recognize import (
    crosspage, guards, local as recognize_local, router as recognize_router,
)
from .route_flags import route_payload

logger = logging.getLogger(__name__)

# 坏题率分诊线：低于它只补坏题，达到或越过就判定本地提取崩盘。
INGEST_BAD_RATE_THRESHOLD = recognize_router.BAD_RATE_THRESHOLD


# route 快照重写时从库里保全的键：失败账、过程流水、整卷原文与题干来源。
#
# ``whole_markdown``（整卷原文）与 ``stem_sources``（哪题取整卷、哪题退回裁图）
# 必须跟失败账同一个待遇：重切/重跑解析会拿一份全新快照重写批次，快照里不必带
# 它们，但也不能因为没带就把云端真相丢掉——B-003 就是重切一次就把整卷结果弄没了。
_STICKY_KEYS = ("failures", "progress", "whole_markdown", "whole_markdown_sha",
                "markdown_questions", "mineru_questions", "missing_local",
                "stem_sources", "whole_text", "whole_text_repairs",
                "mineru_bundle_validation", "mineru_pages_rejected",
                "mineru_pages_recovered", "mineru_figure_crops",
                "mineru_figure_slots", "mineru_page_checks", "evidence_review")


def save_route(service: Any, batch_id: str, route: dict[str, Any]) -> None:
    """路由标记是增强信息：写不进去只影响提示，绝不回滚已入池的题目。

    失败显性化（2026-11-18 卡）：识别调度员中途会用全新 route 快照重写批次，
    快照里没带 failures/progress 时把库里已有的那两份旧账保全进来，
    成因与过程流水不因快照重写而丢。整卷原文与题干来源同一口径（见 _STICKY_KEYS）。
    note 等其余键语义一字不动。
    """
    try:
        if any(key not in route for key in _STICKY_KEYS):
            stored = service.read_batch_route(batch_id)
            for key in _STICKY_KEYS:
                if key not in route and stored.get(key):
                    route[key] = stored[key]
        service.set_batch_route(batch_id, route)
    except Exception as error:  # noqa: BLE001 - 老批次/并发删除都不该拖垮解析
        # 进度写不进去老师就会看到「一直停在同一拍」：必须留一行服务端日志。
        logger.warning("批次路由没写进去（%s）：%s", batch_id, error)


def start_route(route: dict[str, Any]) -> dict[str, Any]:
    """解析开工：阶段 parsing、未完成；已有快照不覆盖。"""
    route.setdefault("phase", "parsing")
    route["done"] = False
    return route


def finish_route(route: dict[str, Any]) -> dict[str, Any]:
    """解析收口：无论成功失败都写完成，前端 watchRoute 才能收摊。"""
    route["phase"] = "done"
    route["done"] = True
    return route


# ---------------------------------------------------------------- 失败显性化账本
# 口径（2026-11-18 拍板）：过程进运行日志、成因进报错诊断、成因落盘挂批次。
# 账本随每次解析在内存里累积，经 save_route 落进 route_json 的 failures/progress
# 两键（零 schema 迁移，route_json 本身即先例）。整块下架：删掉本段与
# service.py 里的 ledger_* 调用点即可，保批保卷行为不受影响。

PROGRESS_LIMIT = 40


def new_ledger() -> dict[str, Any]:
    """一份文件一个账本：failures 按 file+step 去重，progress 环形上限 40 条。"""
    return {"failures": [], "progress": [], "seq": 0}


def ledger_progress(ledger: dict[str, Any], text: str, level: str = "info",
                    kind: str = "", phase: str = "") -> None:
    """记一条过程摘要（人话一句）；seq 单调递增，前端据此增量播报不刷屏。

    ``kind="heartbeat"`` 标记识别心跳、``phase`` 是阶段键，前端按阶段合并只留最新；
    普通流水不带这两个键，进度条目形状与旧版完全一致。

    **心跳不许挤掉阶段行**（2026-12-08 拍板）：环形缓冲满员时先丢**最老的心跳**，
    只有整条缓冲都是阶段/失败行时才退化成丢最老一条。心跳另存 ``ledger["heartbeat"]``
    （只留最新一拍），要复盘「当时卡在哪一步」不必翻那 40 行。
    """
    ledger["seq"] = int(ledger.get("seq") or 0) + 1
    entry: dict[str, Any] = {"seq": ledger["seq"], "text": str(text)[:400],
                             "level": str(level)}
    if kind:
        entry["kind"] = str(kind)
        if str(kind) == "heartbeat":
            ledger["heartbeat"] = dict(entry)
    if phase:
        entry["phase"] = str(phase)
    rows = ledger["progress"]
    rows.append(entry)
    while len(rows) > PROGRESS_LIMIT:
        oldest_beat = next((index for index, row in enumerate(rows[:-1])
                            if row.get("kind") == "heartbeat"), None)
        del rows[0 if oldest_beat is None else oldest_beat]


HEARTBEAT_SECONDS = 5.0


def _elapsed_text(seconds: int) -> str:
    """秒数说人话：不足一分钟报秒，否则报分秒。"""
    if seconds < 60:
        return "%d 秒" % seconds
    return "%d 分 %d 秒" % (seconds // 60, seconds % 60)


def elapsed_seconds(started: float,
                    clock: Callable[[], float] = time.monotonic) -> int:
    """本卷真实耗时：从作业开工时刻到现在，四舍五入到整秒，负值归零。

    与心跳「已用 …」同一口径（同一个开工时刻、同样 ``round``），不是把
    AI 调用时长相加；排队等单槽的时间不算进来。
    """
    return max(0, int(round(clock() - started)))


def _token_text(ai_usage: dict[str, Any] | None) -> str:
    """整卷 AI token 一段；没有有效调用（calls==0）时返回空串，优雅省略。"""
    if not isinstance(ai_usage, dict):
        return ""
    calls = int(ai_usage.get("calls") or 0)
    if calls <= 0:
        return ""
    total = ai_usage.get("total_tokens")
    head = "AI token —" if total is None else "AI token %d" % int(total)
    prompt = ai_usage.get("prompt_tokens")
    completion = ai_usage.get("completion_tokens")
    inner = "入 %s / 出 %s" % (
        "—" if prompt is None else int(prompt),
        "—" if completion is None else int(completion),
    )
    unknown = int(ai_usage.get("usage_unknown_calls") or 0)
    if unknown:
        inner += "；另有 %d 次未返回用量" % unknown
    return head + "（" + inner + "）"


def _beat_text(prog: dict[str, Any], note: str, done: int, total: int,
               elapsed: int) -> str:
    """有心跳阶段时拼「链路 · 阶段（已回 i/N，已用 …；预计…）」；没有阶段名就说人话。

    引擎只报 done/total 的口径（整卷 Markdown 回填）过去打出来是「识别中 0/22」：
    老师看不懂 22 是什么单位。这里改按**块与题**报：
    「整卷解析：22 块（含答案页编号 12）（已回 0/22，已用 30 秒）」。
    """
    stage = str(prog.get("stage") or "")
    pipeline = str(prog.get("pipeline") or "")
    if not stage:
        counts = prog.get("counts") if isinstance(prog.get("counts"), dict) else {}
        # 只有整卷口径才带 counts.blocks；其余引擎只报 done/total，一律按「题」报。
        blocks = int(counts.get("blocks") or 0)
        if blocks > 0:
            text = "整卷解析：%d 块" % blocks
            answer = int(counts.get("answer") or 0)
            if answer > 0:
                text += "（含答案页编号 %d）" % answer
            text += "（已回 %d/%d，已用 %s）" % (done, blocks, _elapsed_text(elapsed))
            return (pipeline + " · " + text) if pipeline else text
        if total > 0:
            # 逐题口径一律按「题」报，不让老师自己把「份/块/页」换算成题。
            text = "逐题识别：已回 %d/%d 题，已用 %s" % (
                done, total, _elapsed_text(elapsed))
        else:
            text = "识别中 %s（已用 %s）" % (note[:200], _elapsed_text(elapsed))
        return (pipeline + " · " + text) if pipeline else text
    label = str(prog.get("stage_text") or stage)
    parts = (["已回 %d/%d" % (done, total)] if total > 0 else []) \
        + ["已用 " + _elapsed_text(elapsed)]
    eta = str(prog.get("eta_text") or "")
    if eta:
        parts.append(eta)
    head = (pipeline + " · " + label) if pipeline else label
    return "%s（%s）" % (head, "；".join(parts))


def heartbeat_relay(ledger: dict[str, Any],
                    clock: Callable[[], float] = time.monotonic
                    ) -> Callable[[dict[str, Any]], bool]:
    """引擎快照接进过程流水，返回是否新记一条：阶段/份数一变立即播、完成必播，
    同阶段 5 秒最多一条；阶段取 recognize_progress.phase，缺省按 note 去数字归一。"""
    started = clock()
    state = {"phase": "", "done": -1, "total": 0, "stage": "", "label": "", "at": 0.0}

    def relay(snapshot: dict[str, Any] | None) -> bool:
        route = snapshot if isinstance(snapshot, dict) else {}
        note = str(route.get("note") or "").strip()
        if not note:
            return False
        prog = route.get("recognize_progress") or {}
        done = int(prog.get("done") or 0)
        total = int(prog.get("total") or 0)
        stage = str(prog.get("stage") or "")
        label = str(prog.get("stage_text") or "")
        phase = str(prog.get("phase") or "") or re.sub(r"\d+", "#", note)[:80]
        now = clock()
        changed = (phase != state["phase"] or done != state["done"]
                   or total != state["total"] or stage != state["stage"]
                   or label != state["label"])
        finished = total > 0 and done >= total
        if not changed and not finished and now - state["at"] < HEARTBEAT_SECONDS:
            return False
        state.update(phase=phase, done=done, total=total, stage=stage,
                     label=label, at=now)
        elapsed = max(0, int(round(now - started)))
        text = _beat_text(prog, note, done, total, elapsed)
        ledger_progress(ledger, text, "info", kind="heartbeat", phase=phase)
        return True

    return relay


def failure_reason(error: BaseException, fallback: str) -> str:
    """成因翻成人话：质检拒收有固定口径，其余异常按步骤给兜底句。"""
    from ..questions import store as questions

    if isinstance(error, questions.QuestionValidationError):
        return "识别结果没通过题目质检（缺必填字段），已留占位，可对着原卷补录"
    return fallback


def failure_detail(error: BaseException) -> str:
    """完整现场：质检拒收给 ValidationError 原文，其余给异常原文＋堆栈尾段。"""
    import traceback

    from ..questions import store as questions

    if isinstance(error, questions.QuestionValidationError):
        return "QuestionValidationError: " + "；".join(error.errors)
    lines = traceback.format_exception(type(error), error, error.__traceback__)
    return "".join(lines)[-2000:]


def ledger_failure(ledger: dict[str, Any], *, file: str, page_no: int, step: str,
                   reason: str, detail: str, retryable: bool = True,
                   severity: str = "error", code: str = "") -> None:
    """记一条成因：按 file+step 去重追加，同时落一条对应级别的过程行。

    ``severity="info"``（解析页已跳过）/``"warn"``（漏题提醒）只做提示，
    前端失败徽标按 severity 只数 error；默认 error 与老调用点行为一致。
    """
    key = (str(file), str(step))
    for entry in ledger["failures"]:
        if (entry.get("file"), entry.get("step")) == key:
            return
    level = severity if severity in ("info", "warn") else "error"
    entry = {
        "file": str(file), "page_no": int(page_no or 0), "step": str(step),
        "reason": str(reason)[:400], "detail": str(detail)[:4000],
        "retryable": bool(retryable), "severity": level,
    }
    if code:
        entry["code"] = str(code)
    ledger["failures"].append(entry)
    verb = "失败：" if level == "error" else "提示："
    ledger_progress(ledger, "%s %s%s%s" % (file, step, verb, reason), level)


def attach_surface(route: dict[str, Any], ledger: dict[str, Any]) -> dict[str, Any]:
    """把账本挂到 route 上随 save_route 落盘；空账不挂键，成功批次不留失败痕。

    route 里已有的失败条目（识别具体档失败显性化）与账本按 file+step 合并，
    两边都不丢。
    """
    if ledger.get("failures"):
        merged = list(route.get("failures") or [])
        seen = {(entry.get("file"), entry.get("step")) for entry in merged}
        for entry in ledger["failures"]:
            if (entry.get("file"), entry.get("step")) not in seen:
                merged.append(entry)
        route["failures"] = merged
    if ledger.get("progress"):
        route["progress"] = list(ledger["progress"])
    return route


def merge_ledger(target: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    """把另一线程攒下的账本并回主账本：失败按 file+step 去重，流水重排 seq。

    切题放进线程池后它记的流水先落在自己的账本里；回到事件循环再并回来，
    主账本（含云端阶段心跳）的 seq 仍然单调递增，谁也不覆盖谁。
    """
    if not source:
        return target
    seen = {(entry.get("file"), entry.get("step"))
            for entry in target.get("failures") or []}
    for entry in source.get("failures") or []:
        key = (entry.get("file"), entry.get("step"))
        if key in seen:
            continue
        seen.add(key)
        target.setdefault("failures", []).append(entry)
    for row in source.get("progress") or []:
        target["seq"] = int(target.get("seq") or 0) + 1
        target.setdefault("progress", []).append({**row, "seq": target["seq"]})
    overflow = len(target.get("progress") or []) - PROGRESS_LIMIT
    if overflow > 0:
        del target["progress"][:overflow]
    return target


def surface_failure(service: Any, batch_id: str, ledger: dict[str, Any], *,
                    file: str, page_no: int, step: str, error: BaseException,
                    fallback: str, persist: bool = False) -> None:
    """吞异常点的统一开口：成因翻人话落账；早退路径 persist=True 立刻落盘。"""
    ledger_failure(ledger, file=file, page_no=page_no, step=step,
                   reason=failure_reason(error, fallback),
                   detail=failure_detail(error))
    if persist:
        save_route(service, batch_id, attach_surface({}, ledger))


# 占位题干为什么没被填上：回填被拒 vs 云端原文根本没这题。
# 失败账的 code 是唯一判据，坏题账据此补一个结构化 cause，文案仍由各自条目负责。
_FAILURE_CAUSES = {
    "whole_backfill_rejected": "backfill_rejected",
    "whole_not_recognized": "mineru_missing",
}


def _failure_cause(route: Any, question_no: str) -> str:
    """按题号回查失败账，给坏题账标一个占位成因；查不到返回空串。"""
    if not isinstance(route, dict) or not question_no:
        return ""
    for entry in route.get("failures") or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("question_no") or "").strip() != question_no:
            continue
        cause = _FAILURE_CAUSES.get(str(entry.get("code") or ""))
        if cause:
            return cause
    return ""


def _bad_refs(items: list[Any], indexes: list[Any],
              reasons: Any = None,
              route: Any = None) -> list[dict[str, Any]]:
    """坏题下标翻成播报定位：真题号优先，没认出题号就退回全卷第几块。

    ``reasons`` 是 ``triage_documents`` 的 ``{下标: [判定项]}``；原样附到
    对应定位上，供日志点名「第 4 题：连续空选项」和诊断面板结构化查看。
    ``route`` 有失败账时补 ``cause``：回填被拒与云端没认出各是一条。
    """
    docs = [item.get("question") if isinstance(item, dict) else None for item in items]
    by_index = reasons if isinstance(reasons, dict) else {}
    refs: list[dict[str, Any]] = []
    for index in indexes:
        if not isinstance(index, int) or not 0 <= index < len(docs):
            continue
        question = docs[index] if isinstance(docs[index], dict) else {}
        source = question.get("source")
        source = source if isinstance(source, dict) else {}
        question_no = str(source.get("question_no") or "").strip()
        found = by_index.get(index)
        ref = {
            "question_no": question_no,
            "block": index + 1,
            "reasons": [str(reason) for reason in found
                        if str(reason).strip()] if isinstance(found, list) else [],
        }
        cause = _failure_cause(route, question_no)
        if cause:
            ref["cause"] = cause
        refs.append(ref)
    return refs


def _stats_payload(report: dict[str, Any], items: list[Any],
                   route: Any = None) -> dict[str, Any]:
    """统计账连同坏题定位与原因一起落 route，日志才能点名到题。"""
    return {
        "total": int(report["total"]),
        "bad": int(report["bad"]),
        "rate": round(float(report["rate"]) * 100.0, 1),
        "bad_refs": _bad_refs(items, report.get("bad_indexes") or [],
                              report.get("reasons"), route),
    }


def _bad_sort_key(ref: dict[str, Any]) -> tuple[int, int, str, int]:
    """有题号的按题号升序在前，没题号的按切块序号升序在后。"""
    question_no = str(ref.get("question_no") or "").strip()
    match = re.match(r"\d+", question_no)
    if match:
        return (0, int(match.group()), question_no, int(ref.get("block") or 0))
    if question_no:
        return (1, 0, question_no, int(ref.get("block") or 0))
    return (2, int(ref.get("block") or 0), "", int(ref.get("block") or 0))


def _bad_label(refs: list[dict[str, Any]]) -> str:
    """「第 4、17 题」；题号缺失的题并成「第 N 块」。

    有判定原因时逐题带上：``第 1 题：空题干；第 4 题：连续空选项``。
    没有原因（老 route 或体检未给）时保持原来的紧凑题号串，不改旧口径。
    """
    ordered = sorted(refs, key=_bad_sort_key)
    numbered: list[str] = []
    blocks: list[int] = []
    detailed = False
    for ref in ordered:
        question_no = str(ref.get("question_no") or "").strip()
        if question_no:
            numbered.append(question_no)
        else:
            blocks.append(int(ref.get("block") or 0))
        if any(str(reason).strip() for reason in (ref.get("reasons") or [])):
            detailed = True
    if not detailed:
        parts = []
        if numbered:
            parts.append("第 %s 题" % "、".join(numbered))
        if blocks:
            parts.append("、".join("第 %d 块" % block for block in blocks))
        return "，".join(parts)
    rows: list[str] = []
    for ref in ordered:
        question_no = str(ref.get("question_no") or "").strip()
        prefix = ("第 %s 题" % question_no) if question_no \
            else ("第 %d 块" % int(ref.get("block") or 0))
        found = [str(reason).strip() for reason in (ref.get("reasons") or [])
                 if str(reason).strip()]
        rows.append("%s：%s" % (prefix, "、".join(found)) if found else prefix)
    return "；".join(rows)


def ledger_stats(ledger: dict[str, Any], name: str, route: dict[str, Any], *,
                 elapsed_seconds: int | None = None,
                 ai_usage: dict[str, Any] | None = None) -> None:
    """识别收口后把坏题账翻成一条过程摘要：无坏题绿字，有坏题黄字。

    ``elapsed_seconds`` 是本套卷从作业开工到收口的真实耗时（与心跳同一口径），
    ``ai_usage`` 是 ``usage.tally_snapshot`` 的整卷 token 合计。两者都会写进
    ``route["stats"]`` 的结构化字段，便于后端/UI 以后直接取；日志仍保持一行。
    """
    stats = route.get("stats") or {}
    if stats:
        seconds = None
        if elapsed_seconds is not None:
            seconds = max(0, int(round(float(elapsed_seconds))))
            stats["elapsed_seconds"] = seconds
            stats["elapsed_text"] = _elapsed_text(seconds)
        if ai_usage is not None:
            stats["ai_usage"] = dict(ai_usage)
        route["stats"] = stats
        text = "%s 识别完成：共 %s 题，坏题 %s 道" % (
            name, stats.get("total"), stats.get("bad"))
        if int(stats.get("bad") or 0) > 0:
            label = _bad_label(stats.get("bad_refs") or [])
            if label:
                text += "（%s）" % label
        if seconds is not None:
            text += "；总耗时 %s" % _elapsed_text(seconds)
        token = _token_text(ai_usage)
        if token:
            text += "；" + token
        ledger_progress(ledger, text, "warn" if stats.get("bad") else "ok")
    backfill = route.get("backfill") or {}
    if backfill.get("filled"):
        ledger_progress(ledger, "%s %d 处行内公式已原位回填"
                        % (name, backfill["filled"]), "ok")
    if backfill.get("pending"):
        ledger_progress(ledger, "%s %d 道题行内公式留待核（无锚点或未认出）"
                        % (name, backfill["pending"]), "warn")


def append_notes(route: dict[str, Any], notes: list[str]) -> dict[str, Any]:
    """把单文件分拣的如实说明并进批次路由，老师重开批次时能看到。"""
    if notes:
        route["note"] = (str(route.get("note") or "") + " " + " ".join(notes)).strip()
    return route


def open_ledger(layout_engine: str, recognize_engine: str
                ) -> tuple[str, str, dict[str, Any], str]:
    """闸口＋开账（2026-11-18 拍板）：残留值未就绪 → 回 auto，原因进账本与批次 note，不静默。"""
    from . import registry

    picked_layout, layout_note = registry.gate_layout(layout_engine)
    picked_recognize, recognize_note = registry.gate_recognize(recognize_engine)
    gate_note = " ".join(note for note in (layout_note, recognize_note) if note)
    ledger = new_ledger()
    if gate_note:
        ledger_progress(ledger, gate_note, "warn")
    return picked_layout, picked_recognize, ledger, gate_note


def note_layout_failure(ledger: dict[str, Any], name: str,
                        picked_layout: str, layout: dict[str, Any] | None) -> None:
    """具体档版面失败显性化：只走选中引擎，没探到就如实记成因，不偷换。"""
    if picked_layout == layout_router.LAYOUT_AUTO or (layout or {}).get("ok"):
        return
    ledger_failure(ledger, file=name, page_no=0, step="版面探测",
                   reason=str((layout or {}).get("detail") or "选中的版面引擎没找到题块"),
                   detail=str((layout or {}).get("attempts") or ""))


def apply_layout(page_images: list[dict[str, Any]],
                 layout: dict[str, Any] | None) -> None:
    """把版面引擎探出的题块就地写回页图；没探到就保留原有绿框。"""
    found = (layout or {}).get("pages") or {}
    if not found:
        return
    for entry in page_images:
        try:
            page_no = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            continue
        regions = found.get(page_no) or found.get(str(page_no))
        if isinstance(regions, list) and regions:
            entry["regions"] = regions


def attach_layout(route: dict[str, Any], layout: dict[str, Any] | None) -> dict[str, Any]:
    """把 YOLO 实际用的版本、硬件与逐级状态挂到批次路由，宿主据此播报到运行日志。"""
    if not layout:
        return route
    if layout.get("status"):
        route["layout_status"] = list(layout["status"])
    if layout.get("model"):
        route["layout_model"] = dict(layout["model"])
    return route


def auto_split_shell(page_no: int, number: Any, asset_id: str, title: str
                     ) -> dict[str, Any]:
    """自动切图生成的一道待审题；题块一律先落显性占位壳交切图识别。"""
    return recognize_local.build_document(page_no, number, asset_id, title)


def auto_split_pages(name: str, data: bytes, batch_id: str,
                     page_images: list[dict[str, Any]],
                     layout: dict[str, Any] | None = None,
                     ledger: dict[str, Any] | None = None,
                     guard: Callable[[], bool] | None = None,
                     stats: dict[str, Any] | None = None) -> list[str]:
    """把页图上的题块全部裁成待审题；失败只记警告，绝不拖垮页图与手动框选。

    题块坐标是页面图像素，``page_render.crop_pdf_regions`` 换回 PDF 点后
    按 300 dpi 直接从原 PDF 裁图。19 块一次落池，顺序就是卷面顺序。
    裁前先过题号链门禁（回跳/密度），OCR 卷再判跨页续段并纵拼（T8）。
    密度分母只算题干页（guards.splitting_pages）：答案/解析/空白/封面页不产题，
    不能拿来摊薄密度（2026-12-08 B-014 修）；stats 回填这次判定的密度账。

    每个题块先落一道显性占位壳，正文由切图识别回填；宁可显性待识别，
    也不落残缺题干。
    """
    import base64

    from ..pending import service

    def allowed() -> bool:
        """落池前问一句：这一批还是作业当初那一批吗（号可能已被复用）。"""
        return True if guard is None else bool(guard())

    lines_by_page = (layout or {}).get("lines_by_page") or {}
    columns = (layout or {}).get("columns") or {}
    notes = tailcut.split_unlabelled_tail(page_images, lines_by_page,
                                          ledger=ledger, file=name)
    guard_stats = stats if stats is not None else {}
    notes += guards.apply_chain_guards(page_images, lines_by_page,
                                       ledger=ledger, file=name, stats=guard_stats)
    def report_pdf_crash(crash: Any) -> None:
        if ledger is None:
            return
        ledger_failure(ledger, file=name, page_no=crash.page_no, step="pdf_crash",
                       reason=crash.note(), detail=crash.detail(), code="pdf_crash")

    crops, crop_notes = page_render.crop_pdf_regions(
        data, page_images, on_crash=report_pdf_crash)
    notes += crop_notes
    if not crops:
        return notes
    extra, trace, cross_notes = crosspage.stitch_cross_questions(
        name, data, page_images, lines_by_page, columns, crops,
        on_crash=report_pdf_crash,
        excluded_pages=set(guard_stats.get("excluded_pages") or ()))
    notes += cross_notes
    if trace and ledger is not None:
        ledger_progress(ledger, "%s 跨页题 %d 道已按 D15 纵拼，两段原图随题留存"
                        % (name, len(trace)), "ok")
    title = str(Path(name or "").stem or name or "")[:120]
    items: list[dict[str, Any]] = []
    # 每个题块在页图清单里的"落点"：页图条目 + regions 下标。裁图跑在子进程里，
    # crop["region"] 是重新反序列化出来的副本，往它上面写 pending_id 写不回页图。
    # 必须按 (条目, index) 回到 page_images 里的原件上改，重开批次才认得「已入池」。
    region_slots: list[tuple[dict[str, Any], int]] = []
    for entry in page_images:
        try:
            page_no = int(entry.get("page") or 0)
        except (TypeError, ValueError):
            continue
        for crop in crops.get(page_no) or []:
            region = crop["region"]
            key = (page_no, int(crop["index"]))
            region.update(trace.get(key) or {})
            asset_id = "img_auto_%d_%d" % key
            items.append({
                "question": auto_split_shell(page_no, crop.get("no"), asset_id, title),
                "assets": [{"id": asset_id,
                            "data_url": "data:image/png;base64,"
                                        + base64.b64encode(crop["png"]).decode("ascii")}]
                          + (extra.get(key) or []),
                "page_no": page_no})
            region_slots.append((entry, int(crop["index"])))
    if not items:
        return notes
    if not allowed():  # 批次号被复用/批次已删：一题都不许写
        return notes
    try:
        result = service.save_draft(items, batch_id=batch_id,
                                         origin="ingest.auto_split")
    except Exception as error:  # noqa: BLE001 - 自动落池失败仍保留页图与绿框
        notes.append(f"自动切图落池失败（{error}），可在左侧逐框确认切分")
        return notes
    saved_ids = [str(value) for value in (result.get("saved_ids") or [])]
    for (entry, index), pending_id in zip(region_slots, saved_ids):
        if not pending_id:
            continue
        regions = entry.get("regions")
        if isinstance(regions, list) and 0 <= index < len(regions):
            regions[index]["pending_id"] = pending_id
    if not allowed():
        return notes
    try:
        # 题块与待审题绑定后再写回一次：老师重开批次时框上就知道「已入池」。
        service.set_batch_pages(batch_id, page_images)
    except Exception:  # noqa: BLE001 - 绑定写不进去只影响重开批次的状态标记
        pass
    return notes


# ---------------------------------------------------------------- 坏题分诊与回填

def _engine_note(picked: str, kind: str, auto_note: str) -> str:
    """具体档的人话路由说明由 catalog 的 route_note_* 声明；自动档底座自述。"""
    if picked == "auto":
        return auto_note
    from . import registry
    for item in registry.catalog():
        if str(item.get("id")) == picked and item.get("route_note_" + kind):
            return str(item["route_note_" + kind])
    return "版面：只跑选中的版面引擎，失败不降级其他引擎。" if kind == "layout" else "识别：只交选中的识别引擎，失败不降级。"


def scan_route(layout_engine: str = layout_router.LAYOUT_AUTO,
               recognize_engine: str = recognize_router.RECOGNIZE_AUTO,
               health: dict[str, Any] | None = None,
               gate_note: str = "") -> dict[str, Any]:
    """本次解析走哪条路：只描述计划，真正的坏题率等切完再算。

    PDF 一律按纯扫描件整页识别；文本层只用于定位题块，不取正文。
    自动分流在具体档上不偷换座位。
    """
    health = health or {}
    picked_layout = layout_router.normalize_engine(layout_engine)
    picked_recognize = recognize_router.normalize_engine(recognize_engine)
    route = route_payload("scan_image", health)
    route["layout_engine"] = picked_layout
    route["recognize_engine"] = picked_recognize
    route["phase"] = "parsing"
    route["done"] = False
    recognize_note = ("识别：PDF 统一按原卷扫描，整页交本地 OCR 转写，"
                      "不取文本层、不裁公式块、不猜公式。")
    route["note"] = (
        _engine_note(picked_layout, "layout",
                     "版面：自动，原卷页图用文本层/本机 YOLO 定位题块，不达标才退回云端。")
        + _engine_note(picked_recognize, "recognize", recognize_note))
    if health.get("has_text_layer"):
        route["note"] += " 本卷有文本层，只用于定位题块，正文仍由切图识别转写。"
    append_notes(route, [gate_note])
    return route


def log_stats(report: dict[str, Any]) -> None:
    """静默统计只写服务端日志：一行账，供老师回看时不被弹窗打断。"""
    logger.info("[STAT] 本次解析总题数: %d, 坏题数: %d, 坏题率: %.1f%%",
                int(report.get("total") or 0), int(report.get("bad") or 0),
                float(report.get("rate") or 0.0) * 100.0)


def log_documents(documents: list[Any]) -> dict[str, Any]:
    """文本/Word 这类不走切图的解析也记一笔坏题账（只记，不自动调 AI）。"""
    report = ingest_quality.triage_documents(documents)
    log_stats(report)
    return report


async def fill_scan_batch(
        batch_id: str, recognize_engine: str = recognize_router.RECOGNIZE_AUTO,
        health: dict[str, Any] | None = None, layout_engine: str = layout_router.LAYOUT_AUTO,
        layout: dict[str, Any] | None = None, gate_note: str = "",
        on_snapshot: Callable[[dict[str, Any]], None] | None = None,
        guard: Callable[[], bool] | None = None) -> dict[str, Any]:
    """切完题后的分诊：算坏题率、打一行静默统计，再交给识别调度员。

    返回值就是写回批次的 route：老师重开批次时能看到这次选了哪两个引擎、
    实际由谁探出题块、坏题率多少、最后补回几道；闸口归一原因不被识别汇总吞掉。
    PDF 一律整页识别；版面能读到答案区时再补一次答案页整页识别回填。
    """
    from ..pending import service

    try:
        items = service.list_batch_questions(batch_id).get("items") or []
    except Exception:  # noqa: BLE001 - 批次刚被删/库读不通时只影响统计
        items = []
    report = ingest_quality.triage_documents([item.get("question") for item in items])
    log_stats(report)
    route = scan_route(layout_engine, recognize_engine, health, gate_note)
    attach_layout(route, layout)
    if layout:
        route["layout_detected"] = str(layout.get("engine") or "")
        route["layout_attempts"] = list(layout.get("attempts") or [])
    route["stats"] = _stats_payload(report, items, route)

    def allowed() -> bool:
        """落盘前问一句：这一批还是作业当初那一批吗（号可能已被复用）。"""
        return True if guard is None else bool(guard())

    def progress(snapshot: dict[str, Any]) -> None:
        if not allowed():
            return
        if on_snapshot is not None:
            on_snapshot(snapshot)
        else:
            save_route(service, batch_id, snapshot)

    if not items:
        from .recognize import mineru_whole as recognize_mineru_whole
        from .recognize import whole_prefetch

        # 切题前已发云、本地却没落下任何占位：X 驱动口径下仍按云端题单建题，
        # 本地没有切图只是缺对照图，不再把整卷结果丢掉等重切。
        prefetched = whole_prefetch.take(batch_id)
        if prefetched is not None:
            def stage(event: dict[str, Any]) -> None:
                patch = whole_prefetch.snapshot(event)
                route["note"] = patch["note"]
                route["recognize_progress"] = patch["recognize_progress"]
                # 交回去的必须是 route 本身：落盘方拿它整份快照覆盖，别传半张。
                progress(route)

            outcome = await recognize_mineru_whole.try_whole(
                batch_id, [], [], None, route, progress, prefetched=prefetched)
            if outcome is None:  # 预取条件在等结果期间失效：原文仍要留下
                await whole_prefetch.settle_empty(prefetched, route, stage)
            else:
                if layout:
                    from . import answer_pages

                    await answer_pages.backfill(batch_id, layout, route)
                try:  # 建完题按成品重算统计，分母同样以云端题数为准
                    latest = service.list_batch_questions(batch_id).get("items") or []
                    fresh = ingest_quality.triage_documents(
                        [item.get("question") for item in latest])
                    if int(fresh.get("total") or 0) > 0:
                        stats = _stats_payload(fresh, latest, route)
                        cloud_total = int(route.get("mineru_questions") or 0)
                        persisted = int(route.get("persisted_questions") or 0)
                        if cloud_total > 0:
                            stats["mineru_total"] = cloud_total
                        if persisted > 0:
                            stats["total"] = persisted
                        elif cloud_total > 0:
                            stats["total"] = cloud_total
                        route["stats"] = stats
                        log_stats(fresh)
                except Exception:  # noqa: BLE001 - 统计读不通不能打断返回
                    pass
                built = int(route.get("persisted_questions")
                            or route.get("mineru_questions") or 0)
                missing_nos = route.get("missing_question_nos") or []
                if outcome.get("ok") and built > 0:
                    route["note"] = ("已按整卷题单建 %d 题，可在原卷视图对照核对。"
                                     % built)
                    if missing_nos:
                        route["note"] += "缺题：第 %s 题。" % "、".join(
                            str(number) for number in missing_nos)
                else:
                    detail = str((outcome or {}).get("detail") or "").strip()
                    if detail:
                        route["note"] += " " + detail + "。"
                    route["note"] += " 这次没拆出题目。"
        else:
            route["note"] += " 没有可用的云端整卷识别结果，可在原卷视图手动新增切题。"
        route["phase"] = "done"
        route["done"] = True
        return route

    if not allowed():  # 识别回填前再对一次身份证：这一批不是我们的就不写
        route["note"] += " 这一批已经换人（批次号被复用），本次识别不写回。"
        route["phase"] = "done"
        route["done"] = True
        return route
    filled = await recognize_router.fill_batch(
        batch_id, items, recognize_engine, report, route, progress)
    if layout:
        from . import answer_pages

        # 答案页是独立角色：整页送云端；未识别/失败时如实留空，不再走本地规则兜底。
        await answer_pages.backfill(batch_id, layout, filled)
    try:  # 回填后按成品重算坏题账，失败保留切题前的旧 stats
        latest = service.list_batch_questions(batch_id).get("items") or []
        fresh = ingest_quality.triage_documents([item.get("question") for item in latest])
        if int(fresh.get("total") or 0) > 0:
            stats = _stats_payload(fresh, latest, filled)
            # X 驱动：整卷分母以 MinerU 认出的题数为准；stats.total 用真实落库数，
            # 本地缺图单独成一项，不与「坏题」混在一起。
            cloud_total = int(filled.get("mineru_questions") or 0)
            persisted = int(filled.get("persisted_questions")
                            or route.get("persisted_questions") or 0)
            if cloud_total > 0:
                stats["mineru_total"] = cloud_total
            if persisted > 0:
                stats["total"] = persisted
            elif cloud_total > 0:
                stats["total"] = cloud_total
            missing_nos = filled.get("missing_question_nos") or []
            if missing_nos:
                stats["missing_question_nos"] = list(missing_nos)
            missing_local = filled.get("missing_local") or []
            if missing_local:
                stats["missing_local"] = len(missing_local)
                stats["missing_local_refs"] = [
                    {"question_no": str(number)} for number in missing_local]
            filled["stats"] = stats
            log_stats(fresh)
    except Exception:  # noqa: BLE001 - 统计读不通不能打断回填返回
        pass
    return append_notes(filled, [gate_note])