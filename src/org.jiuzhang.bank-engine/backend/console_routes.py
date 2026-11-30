"""题库字典页与静态资源：随引擎同包发布，页面与数据共用一个插件。"""

from __future__ import annotations

from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter(tags=["bank-console"])

_MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
}
_HEADERS = {"Cache-Control": "no-cache"}


def _dist_root() -> Path:
    return Path(__file__).resolve().parents[1] / "dist"


@router.get("/bank-console", include_in_schema=False)
def bank_console_page() -> FileResponse:
    return FileResponse(_dist_root() / "dict.html",
                        media_type="text/html; charset=utf-8", headers=_HEADERS)


@router.get("/bank-console/assets/{asset_path:path}", include_in_schema=False)
def bank_console_asset(asset_path: str) -> FileResponse:
    root = (_dist_root() / "dict").resolve()
    relative = PurePosixPath(asset_path.replace("\\", "/"))
    if not relative.parts or relative.is_absolute() or ".." in relative.parts:
        raise HTTPException(status_code=404, detail="资源路径非法")
    target = root.joinpath(*relative.parts)
    try:
        target.resolve().relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="资源路径越界") from exc
    media_type = _MEDIA_TYPES.get(target.suffix.lower())
    if media_type is None or not target.is_file():
        raise HTTPException(status_code=404, detail="资源不存在")
    return FileResponse(target, media_type=media_type, headers=_HEADERS)


__all__ = ["router"]
