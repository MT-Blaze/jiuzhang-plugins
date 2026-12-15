"""公式图片识别分派：一张公式图送选中席位，按 catalog 步骤名分派出 latex。

通道：ai＝云 VLM 单图、vlm_local＝本地视觉座、mineru/mineru_local＝MinerU；
其余座 blocked 显性。失败 ok=False（人话 detail），绝不编造。
审核重认（公式块定位与裁图）已随 2026-12-15 代码精简退役；
这里只保留 Word 公式图识别在用的 ``dispatch`` 与整页 MinerU 在用的 ``batch_context``。
"""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from ...ai.platform import center as ai_center
from ...ai.recognition import recognize as ai_recognize
from . import mineru_extract, mineru_local, mineru_service, vlm_local, vlm_service


def batch_context(batch_id: str) -> tuple[list[dict[str, Any]], bytes]:
    """批次的页图题块清单＋原卷 PDF 字节（文字层坐标用）；读不到就当没有。"""
    from ...pending import assets, service
    from ...pending.batch import batches
    from ...pending.db import connect

    try:
        page_images = service.list_batch_questions(batch_id).get("page_images") or []
    except Exception:  # noqa: BLE001 - 批次不在/库读不通只影响坐标来源
        page_images = []
    con = connect()
    try:
        row = batches.batch_row(con, batch_id)
        backup = str(row["source_backup"] or "") if row is not None else ""
    finally:
        con.close()
    for path in assets.backup_paths(backup):
        if path.suffix.lower() == ".pdf":
            try:
                return page_images, path.read_bytes()
            except OSError:
                break
    return page_images, b""


def _strip_math(text: str) -> str:
    return str(text or "").strip().strip("$").strip()


async def dispatch(entry: dict[str, Any], png: bytes,
                   item: dict[str, Any]) -> dict[str, Any]:
    """把一块公式图送选中席；按 catalog 步骤名分派，失败 ok=False 显性。"""
    if not png:
        return {"ok": False, "detail": "公式块裁不出来（坐标落在题图外或太小）"}
    steps = [str(step) for step in entry.get("plan_recognize") or []]
    step = steps[0] if steps else ""
    if step == "ai":
        binding = ai_center.resolve_task("ocr")
        if not binding.is_configured:
            return {"ok": False, "detail": "「视觉识别(OCR)」还没指派可用模型"}
        url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        try:
            outcome = await ai_recognize.recognize(
                [url], context={"type": "formula", "stem": "", "question_no": ""},
                task="ocr")
        except Exception as exc:  # noqa: BLE001 - 出网失败显性
            return {"ok": False, "detail": "云端 AI OCR 公式识别失败：%s" % str(exc)[:200]}
        if not outcome.get("ok") or not outcome.get("question"):
            return {"ok": False, "detail": str(outcome.get("detail") or "云端 AI OCR 没认出公式")}
        latex = _strip_math(str(outcome["question"].get("stem") or ""))
        return {"ok": bool(latex), "latex": latex,
                "detail": "" if latex else "云端 AI OCR 返回的公式正文为空"}
    if step == "vlm_local":
        ready = await asyncio.to_thread(
            vlm_service.ensure_ready, str(entry.get("id") or "").removeprefix("vlm_"))
        if not ready.get("ok"):
            return {"ok": False, "detail": str(ready.get("detail") or "本地 VLM 不可用")}
        outcome = await asyncio.to_thread(
            vlm_local.recognize_image_recovering, png, ready, kind="formula")
        if not outcome.get("ok"):
            return {"ok": False, "detail": str(outcome.get("detail") or "本地 VLM 没认出公式")}
        return {"ok": True, "latex": str(outcome.get("latex") or ""),
                "detail": "本地 VLM 公式已转写"}
    if step in ("mineru", "mineru_local"):
        if step == "mineru_local":
            ready = await asyncio.to_thread(mineru_service.ensure_ready)
            if not ready.get("ok"):
                return {"ok": False, "detail": str(ready.get("detail") or "本地 MinerU 不可用")}
            outcome = await asyncio.to_thread(
                mineru_local.parse_image, "公式块.png", png, ready)
        else:
            binding = ai_center.find_mineru()
            if binding is None:
                return {"ok": False, "detail": "MinerU 没有可用的账号"}
            outcome = await asyncio.to_thread(
                mineru_extract.extract, "公式块.png", png,
                binding.base_url, binding.api_key,
                model=binding.model or "mineru")
        if not outcome.get("ok"):
            return {"ok": False, "detail": str(outcome.get("detail") or "MinerU 没认出公式")}
        latex = _strip_math(str(outcome.get("markdown") or ""))
        return {"ok": bool(latex), "latex": latex,
                "detail": "" if latex else "MinerU 返回的公式正文为空"}
    return {"ok": False,
            "detail": str(entry.get("detail") or "")
            or "选中席位没有可用的公式重认通道，请改选整题座（MinerU/云端 AI OCR/本地VLM）。"}
