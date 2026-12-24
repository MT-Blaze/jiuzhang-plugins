"""MinerU 整卷阶段事件 → 老师看得懂的进度文案（从 ``mineru_whole`` 拆出）。"""

from __future__ import annotations

from typing import Any

from . import mineru_download

PIPELINE_PDF = "PDF整卷→MinerU 云端"
PIPELINE_WORD = "Word 整卷→MinerU 云端"
STAGE_LABELS = {
    "apply": "申请上传地址",
    "upload": "上传原文件",
    "download": "下载结果包",
    "unpack": "解压结果包",
    "done": "结果包已下载，准备拆题",
}
# 等待期 state 翻人话：排队/解析中/其他原样注明。
WAIT_LABELS = {
    "": "云端排队中", "pending": "云端排队中", "queued": "云端排队中",
    "waiting": "云端排队中", "running": "云端解析中",
    "converting": "云端解析中", "processing": "云端解析中",
}


def stage_label(stage: str, state: str = "") -> str:
    """MinerU 阶段 → 老师看得懂的短语；未知 state 原样挂出，绝不吞成空白。"""
    if stage == "wait":
        return WAIT_LABELS.get(state, "云端处理中（%s）" % state if state else "云端排队中")
    return STAGE_LABELS.get(stage, stage or "云端处理中")


def stage_phase(stage: str, attempt: int = 0,
                prefix: str = "mineru_whole") -> str:
    """阶段 → 进度栏 phase：下载按「第几次」分开，重试时人眼能看出是新的一轮。"""
    if stage == "download" and attempt:
        return "%s_download_%d" % (prefix, attempt)
    return prefix + "_" + (stage or "wait")


def budget_text(seconds: int) -> str:
    if seconds >= 60 and seconds % 60 == 0:
        return "%d 分钟" % (seconds // 60)
    return "%d 秒" % seconds


def event_text(event: dict[str, Any]) -> str:
    """结果包阶段事件 → 老师看得懂的一行：第几次、用了多久、收了多少、总预算。"""
    data = event if isinstance(event, dict) else {}
    stage = str(data.get("stage") or "")
    state = str(data.get("state") or "")
    attempt = int(data.get("attempt") or 0)
    attempts = int(data.get("attempts") or 0)
    # 只有下载/解压这两步分「第几次」；收口那行不该挂次数，免得读成还在重试。
    rounds = ("第 %d/%d 次" % (attempt, attempts)
              if attempts and stage in ("download", "unpack") else "")
    reason = str(data.get("reason") or "").strip()
    if state == "retry":
        return "结果包下载重试（%s）：%s" % (rounds or "下一次", reason or "本次没取回来")
    parts = [stage_label(stage, state)]
    if rounds:
        parts.append(rounds)
    received = int(data.get("received") or 0)
    total = int(data.get("total") or 0)
    if received:
        parts.append("已收 %s%s" % (mineru_download.size_text(received),
                                   "/" + mineru_download.size_text(total) if total else ""))
    elapsed = int(data.get("elapsed") or 0)
    budget = int(data.get("budget") or 0)
    if elapsed:
        parts.append("用时 %d 秒" % elapsed)
    if budget:
        parts.append("总预算 %s" % budget_text(budget))
    return "，".join(parts)


def stage_snapshot(event: dict[str, Any], *, total: int = 0, eta_text: str = "",
                   pipeline: str = PIPELINE_PDF, prefix: str = "mineru_whole"
                   ) -> dict[str, Any]:
    """阶段事件 → route 补丁；预取心跳、正式结算与 Word 整卷共用这一处文案与 phase。"""
    data = event if isinstance(event, dict) else {}
    stage = str(data.get("stage") or "")
    text = event_text(data)
    return {
        "note": pipeline + " · " + text,
        "recognize_progress": {
            "phase": stage_phase(stage, int(data.get("attempt") or 0), prefix),
            "pipeline": pipeline, "stage": stage, "stage_text": text,
            "eta_text": eta_text, "done": 0, "total": total,
        },
    }
