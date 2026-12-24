"""组卷排版后端 HTTP 路由（由底座 backend runtime 挂载到主应用）。"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, HTTPException, Response
from jzo_plugin_sdk.security import require_write_token

from . import config_store, export_service, latex_compile, preview_store, records_store, word_export


def _bad_request(exc: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/paper-gen", tags=["paper-gen"])

    @router.get("/health", summary="组卷排版后端健康检查")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "xelatex": bool(latex_compile.find_xelatex()),
            "pandoc": bool(word_export.find_pandoc()),
        }

    # ---------- 工作区配置与「我的模板」 ----------
    @router.get("/config", summary="读取当前工作区的组卷配置与自定义模板")
    def read_config() -> dict[str, Any]:
        return config_store.load_document()

    @router.put(
        "/config",
        summary="保存当前工作区的组卷配置与自定义模板（写令牌）",
        dependencies=[Depends(require_write_token)],
    )
    def write_config(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            return config_store.save_document(payload)
        except ValueError as exc:
            raise _bad_request(exc) from exc

    # ---------- 试卷记录 ----------
    @router.get("/records", summary="列出当前工作区已保存的试卷记录")
    def list_records() -> dict[str, Any]:
        return records_store.list_records()

    @router.get("/records/{record_id}", summary="读取一份试卷记录（含题目只读快照）")
    def read_record(record_id: str) -> dict[str, Any]:
        record = records_store.get_record(record_id)
        if record is None:
            raise HTTPException(status_code=404, detail="试卷记录不存在")
        return record

    @router.post(
        "/records",
        summary="保存试卷记录（新建或按 id 更新；写令牌）",
        dependencies=[Depends(require_write_token)],
    )
    def write_record(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        try:
            record = records_store.save_record(payload)
        except ValueError as exc:
            raise _bad_request(exc) from exc
        return {**records_store._summary(record), "saved": True}

    @router.delete(
        "/records/{record_id}",
        summary="删除一份试卷记录（只删记录，不动题库题目；写令牌）",
        dependencies=[Depends(require_write_token)],
    )
    def remove_record(record_id: str) -> dict[str, Any]:
        if not records_store.delete_record(record_id):
            raise HTTPException(status_code=404, detail="试卷记录不存在")
        return {"deleted": True, "id": record_id}

    # ---------- 成品预览（XeLaTeX 编译 → PDF → 页面图） ----------
    @router.post(
        "/preview",
        summary="编译成品预览：返回 preview_id 与页面尺寸（写令牌，单并发防重）",
        dependencies=[Depends(require_write_token)],
    )
    def compile_preview(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
        if not latex_compile.PREVIEW_LOCK.acquire(blocking=False):
            raise HTTPException(status_code=429, detail="已有试卷正在更新预览，请稍候再试")
        try:
            target = str(payload.get("target") or "student")
            try:
                result = export_service.compile_preview(payload, target)
            except export_service.ExportError as exc:
                raise HTTPException(
                    status_code=400,
                    detail={"message": str(exc), "diagnostic": exc.diagnostic,
                            "log": (exc.log or "")[-6000:]},
                ) from exc
            return result
        finally:
            latex_compile.PREVIEW_LOCK.release()

    @router.get("/preview/{preview_id}/pages/{number}", summary="成品预览单页 PNG")
    def preview_page(preview_id: str, number: int) -> Response:
        if not (1 <= number <= 500):
            raise HTTPException(status_code=400, detail="页码超出范围")
        try:
            image = preview_store.render_page(preview_id, number)
        except (KeyError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc) or "预览已过期，请刷新") from exc
        return Response(image, media_type="image/png", headers={"Cache-Control": "no-store"})

    @router.get("/preview/{preview_id}/pdf", summary="成品预览 PDF 原文件")
    def preview_pdf(preview_id: str) -> Response:
        try:
            pdf = preview_store.get_pdf(preview_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="成品预览已过期，请刷新预览") from exc
        return Response(pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})

    # ---------- 导出 ----------
    @router.post(
        "/export",
        summary="导出 PDF / TeX 源码包 / Word / 一键打包（写令牌；返回二进制）",
        dependencies=[Depends(require_write_token)],
    )
    def export(payload: dict[str, Any] = Body(...)) -> Response:
        target = str(payload.get("target") or "").strip()
        if not latex_compile.EXPORT_LOCK.acquire(timeout=180):
            raise HTTPException(status_code=429, detail="已有导出任务在运行，请稍后再试")
        try:
            try:
                result = export_service.export_target(payload, target)
            except export_service.ExportError as exc:
                raise HTTPException(
                    status_code=400,
                    detail={"message": str(exc), "diagnostic": exc.diagnostic,
                            "log": (exc.log or "")[-6000:]},
                ) from exc
        finally:
            latex_compile.EXPORT_LOCK.release()
        filename = result["filename"]
        headers = {
            "Content-Disposition": (
                "attachment; filename=\"paper_export\"; filename*=utf-8''" + quote(filename)
            ),
            "X-Export-Filename": quote(filename),
            "X-Export-Engine": result.get("engine") or "xelatex",
            "Cache-Control": "no-store",
        }
        if result.get("notice"):
            headers["X-Export-Warning"] = quote(str(result["notice"])[:400])
        if result.get("warnings"):
            headers["X-Export-Warnings"] = quote("；".join(result["warnings"])[:400])
        return Response(result["data"], media_type=result["content_type"], headers=headers)

    @router.get("/pandoc/status", summary="本机 pandoc 探测（只读）")
    def pandoc_status() -> dict[str, Any]:
        return word_export.pandoc_status()

    return router


__all__ = ["build_router"]
