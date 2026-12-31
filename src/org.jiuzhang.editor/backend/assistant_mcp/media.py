"""MCP 配图读取：只从题库记录的 /static/uploads/ 引用解析并限流。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
参照参考项目 ``mathbank/mcp_tools.py`` 的按用途/序号取图、去重与总字节预算，
图片改从九章 ``uploads/`` 目录读取，不接收工具入参里的文件路径。
"""

from __future__ import annotations

import base64
import io
import os
import re
import stat
from pathlib import Path
from typing import Any, Callable

from . import schemas
from .reader import BankReader, ReadError

UPLOAD_PREFIX = "/static/uploads/"
SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,120}$")
MAX_READ_BYTES = 8 * 1024 * 1024


def image_block(media_type: str, data: bytes) -> dict[str, str]:
    return {"type": "image", "mimeType": media_type,
            "data": base64.b64encode(data).decode("ascii")}


def _safe_upload_path(reader: BankReader, url: str) -> Path:
    if not isinstance(url, str) or not url.startswith(UPLOAD_PREFIX):
        raise ReadError("图片暂不可读，请检查配图记录。")
    name = url[len(UPLOAD_PREFIX):]
    if not SAFE_NAME.fullmatch(name) or ".." in name:
        raise ReadError("图片暂不可读，请检查配图记录。")
    root = reader.uploads_dir.resolve()
    target = reader.uploads_dir / name
    try:
        info = target.lstat()
    except OSError:
        raise ReadError("图片文件不存在或暂不可读。") from None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ReadError("图片文件类型异常，已拒绝读取。")
    try:
        target.resolve().relative_to(root)
    except ValueError:
        raise ReadError("图片路径越界，已拒绝读取。") from None
    return target


def read_asset_image(reader: BankReader, asset: dict[str, Any]) -> dict[str, Any]:
    target = _safe_upload_path(reader, str(asset.get("url") or ""))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        with os.fdopen(os.open(target, flags), "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_READ_BYTES:
                raise ReadError("图片过大或不可读")
            raw = handle.read(MAX_READ_BYTES + 1)
    except OSError:
        raise ReadError("图片文件不存在或暂不可读。") from None
    if len(raw) > MAX_READ_BYTES:
        raise ReadError("图片过大或不可读")
    width = asset.get("width")
    height = asset.get("height")
    media = asset.get("media_type") or "application/octet-stream"
    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(raw)) as image:
            image = ImageOps.exif_transpose(image)
            width, height = image.size
            if len(raw) > schemas.IMAGE_LIMIT:
                buffer = io.BytesIO()
                converted = image.convert("RGBA" if "A" in image.getbands() else "RGB")
                converted.save(buffer, format="PNG")
                if buffer.tell() <= schemas.IMAGE_LIMIT:
                    raw, media = buffer.getvalue(), "image/png"
                else:
                    buffer = io.BytesIO()
                    converted.convert("RGB").save(buffer, format="JPEG", quality=88)
                    if buffer.tell() > schemas.IMAGE_LIMIT:
                        raise ReadError("图片过大，请缩小原图后重试。")
                    raw, media = buffer.getvalue(), "image/jpeg"
            elif not media or media == "application/octet-stream":
                media = Image.MIME.get(image.format, media)
    except ReadError:
        raise
    except Exception:  # noqa: BLE001 - 无 Pillow 或坏图都按不可读处理
        if len(raw) > schemas.IMAGE_LIMIT:
            raise ReadError("图片过大或不便携，请缩小原图后重试。") from None
        if media == "application/octet-stream":
            media = "image/png" if target.suffix.lower() == ".png" else "image/jpeg"
    return {"data": raw, "media_type": media, "width": width, "height": height}


def _role_assets(item: dict[str, Any], role: str) -> list[dict[str, Any]]:
    assets = [asset for asset in item.get("assets") or []
              if role in (asset.get("roles") or [])]
    return sorted(assets, key=lambda asset: (asset.get("role_indices") or {}).get(role, 999))


def picture(reader: BankReader, args: Any) -> tuple[dict[str, Any], dict[str, str]]:
    if (args.id is None) == (args.seq_num is None):
        raise ReadError("请提供 id 或 seq_num 中的一项")
    single, assets = reader.assets_for(args.id, args.seq_num)
    choices = _role_assets({"assets": assets}, args.role)
    if args.index > len(choices):
        raise ReadError(f"该用途共有 {len(choices)} 张图片，请检查 role 和 index")
    asset = choices[args.index - 1]
    if asset.get("status") != "available":
        raise ReadError(f"该图暂不可读（{asset.get('status')}），请检查图片和资料目录")
    image = read_asset_image(reader, asset)
    meta = {
        "id": single["id"], "seq_num": single["seq_num"], "role": args.role,
        "index": args.index, "total": len(choices),
        "width": image["width"], "height": image["height"], "has_vector": False,
    }
    return meta, image_block(image["media_type"], image["data"])


def inline_images(reader: BankReader, result: dict[str, Any], roles: list[str],
                  cancelled: Callable[[], bool]) -> list[dict[str, str]]:
    blocks: list[dict[str, str]] = []
    result["images"] = []
    remaining = schemas.IMAGE_LIMIT
    attempts = 0
    for item in result.get("items") or []:
        returned: dict[str, int] = {}
        for role in roles:
            choices = _role_assets(item, role)
            for index, asset in enumerate(choices, 1):
                meta: dict[str, Any] = {
                    "id": item["id"], "seq_num": item.get("seq_num"),
                    "role": role, "index": index, "status": asset.get("status"),
                }
                result["images"].append(meta)
                if asset.get("status") != "available":
                    continue
                url = str(asset.get("url") or "")
                if url in returned:
                    meta["image_number"] = returned[url]
                    continue
                if attempts >= schemas.INLINE_IMAGE_LIMIT or remaining <= 0:
                    meta["status"] = "deferred"
                    continue
                if cancelled():
                    raise ReadError("已取消读取配图")
                attempts += 1
                try:
                    image = read_asset_image(reader, asset)
                except (ReadError, OSError):
                    meta["status"] = "unreadable"
                    continue
                if len(image["data"]) > remaining:
                    meta["status"] = "deferred"
                    continue
                remaining -= len(image["data"])
                blocks.append(image_block(image["media_type"], image["data"]))
                meta["image_number"] = returned[url] = len(blocks)
    result["images_complete"] = all("image_number" in entry for entry in result["images"])
    return blocks


__all__ = ["image_block", "inline_images", "picture", "read_asset_image"]
