"""中转站的物理文件层：暂存配图、原文件只读副本与入库时的搬迁。

四条硬规矩：
- 图片只认魔数，解码后硬上限 8 MiB，文件名一律底座生成——请求自报的 MIME 不作数；
- **同一份内容只存一份**：切图按 sha256 寻址，同内容已存在就复用已有文件名，
  不再写第二个副本；文件名只跟内容走，复用永远不改旧引用；
- 池子里的题在审核期间，配图只落 ``pending_assets/``，被否决的题连一张图都不许留在
  主库资源目录里；未审数归零时原文件副本与残留切图**物理删除**，磁盘不养废纸；
- 入库那一刻才把 ``pimg_x`` 搬进 ``uploads/`` 并改名 ``img_x``；写主库失败就原样搬回，
  绝不出现「图进了主库、题没进」的半截状态。

号段/路径常量与错误类型见 pending/db.py。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re
import secrets
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from jzo_plugin_sdk import wire
from jzo_plugin_sdk.config import settings
from .db import (
    LOCAL_TZ,
    DATA_URL_RE,
    EXTENSIONS,
    MAX_ASSET_BYTES,
    MAX_DATA_URL_CHARS,
    PENDING_ASSET_PREFIX,
    PENDING_ASSET_RE,
    PENDING_ASSET_URI_PREFIX,
    POOL_ASSET_PREFIX,
    POOL_ASSET_RE,
    POOL_ASSET_URI_PREFIX,
    PendingError,
    UPLOAD_ASSET_PREFIX,
    UPLOAD_ASSET_URI_PREFIX,
    connect,
    pending_assets_dir,
    pool_assets_dir,
)

def _sniff_mime(data: bytes) -> str:
    """按魔数认图；不认识就回空串（绝不信请求自报的 MIME）。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def decode_data_url(data_url: Any) -> tuple[str, bytes]:
    """data URL → (MIME, 字节)。不合规就抛，绝不猜。"""
    if not isinstance(data_url, str) or not data_url:
        raise PendingError("配图缺少 data_url")
    if len(data_url) > MAX_DATA_URL_CHARS:
        raise PendingError("图片过大（解码后上限 8 MiB）")
    matched = DATA_URL_RE.match(data_url)
    if matched is None:
        raise PendingError("只接受 PNG / JPEG / WebP 的 base64 data URL")
    declared, payload = matched.group(1), matched.group(2)
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PendingError("图片 base64 内容不合法") from exc
    if not raw:
        raise PendingError("图片内容为空")
    if len(raw) > MAX_ASSET_BYTES:
        raise PendingError("图片过大（解码后上限 8 MiB）")
    actual = _sniff_mime(raw)
    if not actual:
        raise PendingError("不是可识别的 PNG / JPEG / WebP 图片")
    if actual != declared:
        raise PendingError("图片魔数与声明的格式不一致")
    return actual, raw


def _content_asset_name(mime: str, digest: str) -> str:
    """内容寻址的文件名：同一份字节永远算出同一个名字。"""
    return PENDING_ASSET_PREFIX + digest[:16] + EXTENSIONS[mime]


def _atomic_write(target: Path, raw: bytes) -> None:
    """先写同目录临时文件再原子改名：半截文件不会以图片身份被读到。"""
    temp = target.parent / (".pending-" + secrets.token_hex(8) + ".tmp")
    try:
        temp.write_bytes(raw)
        os.replace(temp, target)
    finally:
        if temp.exists():
            temp.unlink()


def _same_bytes(target: Path, raw: bytes) -> bool:
    """已有那份是不是同一份字节：先看大小，再逐字节比。"""
    try:
        if target.stat().st_size != len(raw):
            return False
        return target.read_bytes() == raw
    except OSError:
        return False


def _find_same_content(root: Path, raw: bytes, extension: str, skip: str = "") -> str:
    """在老版本随机名落下的文件里找同内容的那一份。

    先按大小筛、再逐字节比：只读同一尺寸的候选，不把整个目录的字节读一遍。
    """
    try:
        entries = list(os.scandir(root))
    except OSError:
        return ""
    size = len(raw)
    for entry in entries:
        name = entry.name
        if name == skip or not name.endswith(extension) or not PENDING_ASSET_RE.match(name):
            continue
        try:
            if entry.stat().st_size != size:
                continue
            if (root / name).read_bytes() == raw:
                return name
        except OSError:
            continue
    return ""


def _write_unique_asset(raw: bytes, mime: str) -> str:
    """整份内容单独落一份、不与他人共用（页面图等批次独占的资产走这条）。"""
    root = pending_assets_dir()
    root.mkdir(parents=True, exist_ok=True)
    for _ in range(5):
        name = PENDING_ASSET_PREFIX + secrets.token_hex(8) + EXTENSIONS[mime]
        target = root / name
        if target.exists():
            continue
        _atomic_write(target, raw)
        return name
    raise PendingError("生成配图文件名失败，请重试")


def write_pending_asset(raw: bytes, mime: str) -> str:
    """配图落进 ``pending_assets/``，**按内容寻址**：同一份内容只占一个文件。

    文件名由内容指纹算出（``pimg_<sha256 前 16 位>.<ext>``）：写盘前先算指纹，
    已有同内容的一份（含老版本随机名落下的那种）就直接复用它的文件名，不写第二份。
    并发写同一内容时两侧算出同一个名字，``os.replace`` 原子收敛成一份。
    文件名只跟内容走，复用不会改动任何旧引用。
    """
    extension = EXTENSIONS.get(mime)
    if not extension:
        raise PendingError("配图格式不支持")
    digest = hashlib.sha256(raw).hexdigest()
    root = pending_assets_dir()
    root.mkdir(parents=True, exist_ok=True)
    target = root / _content_asset_name(mime, digest)
    if _same_bytes(target, raw):
        return target.name
    existing = _find_same_content(root, raw, extension, skip=target.name)
    if existing:
        return existing
    if target.exists():
        # 16 位指纹撞上了另一份内容（概率可忽略，也防半截文件）：绝不覆盖，退回随机名。
        return _write_unique_asset(raw, mime)
    try:
        _atomic_write(target, raw)
    except OSError:
        # 并发写同一份：另一个线程刚把它原子改名到位，字节一样就算成功。
        if not _same_bytes(target, raw):
            raise PendingError("配图写入失败，请重试") from None
    return target.name


_SVG_FORBIDDEN = ("<script", "<foreignobject", "javascript:", " onload=", " onerror=")


def write_generated_asset(raw: bytes, mime: str) -> str:
    """底座自己渲染出来的页面图落盘（原卷页）。

    与 :func:`write_pending_asset` 的区别有两处：一是只收底座生成的内容，不接受
    任何请求载荷；二是**不做内容复用**——页图归它所在的那一批，批次收口要整份
    删掉，跟别的批次共用一个文件会让「删一批」动到另一批还在读的图。SVG 是文本
    页面的还原图，落盘前要过一遍禁用元素检查，保证它能当 ``<img>`` 读、当不了
    脚本容器。
    """
    if mime not in EXTENSIONS:
        raise PendingError("页面图格式不支持")
    if not raw:
        raise PendingError("页面图内容为空")
    if len(raw) > MAX_ASSET_BYTES:
        raise PendingError("页面图过大（上限 8 MiB）")
    if mime == "image/svg+xml":
        text = raw.decode("utf-8", errors="replace").lower()
        if "<svg" not in text:
            raise PendingError("页面图不是 SVG")
        if any(token in text for token in _SVG_FORBIDDEN):
            raise PendingError("页面图含不允许的内容")
    else:
        actual = _sniff_mime(raw)
        if actual != mime:
            raise PendingError("页面图魔数与声明格式不一致")
    return _write_unique_asset(raw, mime)


def asset_path(name: str) -> Path:
    """把池子里记的文件名解析成真实路径；名字不合规一律拒绝，绝不拼路径。"""
    if not PENDING_ASSET_RE.match(str(name or "")):
        raise PendingError("配图文件名不合法")
    root = pending_assets_dir()
    target = root / name
    try:
        target.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise PendingError("配图路径越界") from exc
    return target


def pool_asset_path(name: str) -> Path:
    """重题池成品图的真实路径：只认 ``cimg_`` 号段，越界一律拒绝。"""
    if not POOL_ASSET_RE.match(str(name or "")):
        raise PendingError("重题池配图文件名不合法")
    root = pool_assets_dir()
    target = root / name
    try:
        target.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise PendingError("重题池配图路径越界") from exc
    return target


def rewrite_asset_uris(document: dict[str, Any], mapping: dict[str, str]) -> None:
    """把文档里的配图 uri 换一批：``mapping`` 是「旧 uri → 新 uri」。

    正文（题干 / 选项 / 解析）是 Markdown 文本，图引用直接写在里面；入库时
    配图从 pending 搬进 uploads，正文里的旧地址必须一起换，否则主库里的图会 404。
    """
    images = document.get("images")
    if isinstance(images, list):
        for image in images:
            if isinstance(image, dict):
                new_uri = mapping.get(str(image.get("uri") or ""))
                if new_uri:
                    image["uri"] = new_uri
    stem = document.get("stem")
    if isinstance(stem, str) and stem:
        document["stem"] = rewrite_uri_text(stem, mapping)
    from ..ingest.intake import solution_fields
    solution_fields.map_texts(
        document, lambda value: rewrite_uri_text(value, mapping))
    options = document.get("options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and isinstance(option.get("content"), str):
                option["content"] = rewrite_uri_text(option["content"], mapping)


def _referenced_names(table: str, columns: tuple[str, ...], names: Iterable[str],
                      exclude: tuple[str, str] | None = None) -> set[str]:
    """``table`` 里 ``columns`` 这些 JSON 文本列还引没引用这些文件名。

    表名与列名只由本模块的字面量传入，不接外部参数拼 SQL。库读不出来就把
    全部名字都当「还有人在用」——宁可留着文件当垃圾，也不让清理动作删数据。
    """
    wanted = [str(name) for name in names if name]
    if not wanted:
        return set()
    try:
        con = connect()
    except (PendingError, sqlite3.Error):
        return set(wanted)   # 库读不出来就全当有人在用：留着文件，绝不冒险删
    try:
        where = " OR ".join(column + " LIKE ?" for column in columns)
        sql = "SELECT 1 FROM " + table + " WHERE (" + where + ")"
        if exclude:
            sql += " AND " + exclude[0] + " <> ?"
        sql += " LIMIT 1"
        found: set[str] = set()
        for name in wanted:
            params: tuple[Any, ...] = tuple("%" + name + "%" for _ in columns)
            if exclude:
                params += (exclude[1],)
            if con.execute(sql, params).fetchone() is not None:
                found.add(name)
        return found
    except sqlite3.Error:
        return set(wanted)
    finally:
        con.close()


def drop_assets(assets: Iterable[dict[str, Any]]) -> list[dict[str, str]]:
    """把配图从 ``pending_assets/`` 里删掉，返回删不掉的（否决与入库失败都走这条）。

    **还有题在用就留着**：内容复用之后同一个文件名可能被不止一道题引着，
    谁先退场就把文件带走，剩下的那道立刻成死链。删不掉的残留文件不该让整次
    操作失败：它只是垃圾，不是数据；但要把名字交回去，批次卡才能如实说
    「这几份没删掉」。
    """
    names: list[str] = []
    for item in assets or []:
        name = str((item or {}).get("name") or "")
        if PENDING_ASSET_RE.match(name) and name not in names:
            names.append(name)
    root = pending_assets_dir()
    present = [name for name in names if (root / name).is_file()]
    keep = _referenced_names("pending_questions", ("doc_json", "assets_json"), present)
    failed: list[dict[str, str]] = []
    for name in names:
        if name in keep:
            continue
        path = pending_assets_dir() / name
        try:
            if path.is_file():
                path.unlink()
        except OSError as error:
            failed.append({"name": name, "why": str(error) or "删除失败"})
    return failed


def remove_batch_files(item_assets: Iterable[dict[str, Any]],
                       page_assets: Iterable[dict[str, Any]],
                       source_backup: str = "") -> list[dict[str, str]]:
    """批次收口时清磁盘：切图、页图、原文件副本，逐个记下删不掉的。"""
    failed = drop_assets(item_assets)
    failed.extend(drop_assets(
        {"name": str(entry.get("name") or "")}
        for entry in page_assets or [] if isinstance(entry, dict)))
    for backup in backup_paths(source_backup):
        try:
            if backup.is_file():
                backup.unlink()
        except OSError as error:
            failed.append({"name": backup.name, "why": str(error) or "删除失败"})
    return failed


def backup_path(source_backup: str) -> Path | None:
    """原文件副本的路径：只许工作区 ``data/`` 里的相对路径，越界一律拒绝。"""
    text = str(source_backup or "").strip()
    if not text:
        return None
    if text.startswith("/") or "\\" in text:
        raise PendingError("原文件副本路径必须是工作区内的相对路径")
    parts = [part for part in text.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise PendingError("原文件副本路径非法")
    root = Path(settings.data_dir).resolve()
    target = root.joinpath(*parts)
    try:
        target.resolve().relative_to(root)
    except ValueError as exc:
        raise PendingError("原文件副本路径越界") from exc
    return target


def backup_paths(source_backup: str) -> list[Path]:
    """一批可能有多份原文件副本（一次拖入好几个文件）。

    存法有两种：单个副本是普通相对路径；多个副本是 JSON 数组。
    两种都只许落在工作区 ``data/`` 里，越界一律拒绝。
    """
    text = str(source_backup or "").strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            items = wire.loads(text)
        except (TypeError, ValueError) as exc:
            raise PendingError("原文件副本清单损坏") from exc
        if not isinstance(items, list):
            raise PendingError("原文件副本清单损坏")
    else:
        items = [text]
    paths: list[Path] = []
    for item in items:
        path = backup_path(str(item))
        if path is not None:
            paths.append(path)
    return paths


PENDING_SOURCES_DIRNAME = "pending_sources"


def store_source_backup(filename: str, data: bytes) -> str:
    """把拖进来的原文件在工作区 ``data/`` 下留一份**只读副本**，返回相对路径。

    副本是给这一批兜底用的：批次未审数归零时底座会物理删掉它，磁盘不养废纸。
    老师盘上的原件底座一个字节都不碰——这里只写副本。
    """
    raw = str(filename or "").strip()
    safe = re.sub(r"[^\w.\-]+", "_", raw, flags=re.UNICODE).strip("._") or "source"
    safe = safe[:80]
    folder = Path(settings.data_dir) / PENDING_SOURCES_DIRNAME
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(LOCAL_TZ).strftime("%Y%m%d-%H%M%S")
    target = folder / f"{stamp}_{secrets.token_hex(3)}_{safe}"
    target.write_bytes(data)
    return f"{PENDING_SOURCES_DIRNAME}/{target.name}"


def _upload_target_name(source_name: str, source_prefix: str) -> str:
    """主库资源目录里的目标名：先按号段一一对应，撞名再补一段随机后缀。

    撞名说明主库已经有一份同名（内容相同）的图：这时另起一个名字，
    是为了让「写库失败把图搬回去」只撤得掉本次这一份，撤不到别人正在读的那份。
    """
    uploads_root = Path(settings.uploads_dir)
    base = UPLOAD_ASSET_PREFIX + source_name[len(source_prefix):]
    if not (uploads_root / base).exists():
        return base
    stem, extension = os.path.splitext(base)
    for _ in range(5):
        candidate = stem + "_" + secrets.token_hex(4) + extension
        if not (uploads_root / candidate).exists():
            return candidate
    raise PendingError("生成主库配图文件名失败，请重试")


def move_assets_to_uploads(assets: list[dict[str, Any]],
                           pending_id: str = "") -> dict[str, str]:
    """把配图从 ``pending_assets/`` 搬进 ``uploads/``，返回「旧 uri → 新 uri」。

    文件名也跟着换：池子里叫 ``pimg_x.png``，进主库后叫 ``img_x.png``——
    两套目录的名字空间本来就该分开，不然主库里会出现一堆 ``pimg_`` 开头的文件。

    **还有别的题在用的那一份只复制、不搬走**：内容复用之后同一个文件可能被两道题
    共着，搬走就把另一道的题图搬成了死链；等最后一道题入库或退场，池子里那份由
    :func:`drop_assets` 按引用收掉。
    """
    mapping: dict[str, str] = {}
    uploads_root = Path(settings.uploads_dir)
    uploads_root.mkdir(parents=True, exist_ok=True)
    names = [str((asset or {}).get("name") or "") for asset in assets]
    pending_root = pending_assets_dir()
    present = [name for name in names if PENDING_ASSET_RE.match(name)
               and (pending_root / name).is_file()]
    shared = _referenced_names("pending_questions", ("doc_json", "assets_json"), present,
                               exclude=("id", pending_id) if pending_id else None)
    for asset in assets:
        name = str((asset or {}).get("name") or "")
        if not PENDING_ASSET_RE.match(name):
            continue
        source = asset_path(name)
        if not source.is_file():
            continue
        target_name = _upload_target_name(name, PENDING_ASSET_PREFIX)
        target = uploads_root / target_name
        if name in shared:
            shutil.copyfile(str(source), str(target))
        else:
            shutil.move(str(source), str(target))
        mapping[PENDING_ASSET_URI_PREFIX + name] = UPLOAD_ASSET_URI_PREFIX + target_name
    return mapping


def copy_pool_assets_to_uploads(assets: Iterable[dict[str, Any]]) -> dict[str, str]:
    """把**重题池**的成品图复制进 ``uploads/``，返回「旧 uri → 新 uri」。

    重题池并解法、分开存的时候，主库那份要能长期读，所以必须落 ``uploads/``；
    而 ``pool_assets/`` 那一份是这条池内条目自己的，裁决退场时由 :func:`drop_pool_assets`
    收干净。号段照旧：``cimg_x.png`` 进主库改名 ``img_x.png``。
    """
    mapping: dict[str, str] = {}
    uploads_root = Path(settings.uploads_dir)
    uploads_root.mkdir(parents=True, exist_ok=True)
    for asset in assets or []:
        name = str((asset or {}).get("name") or "") if isinstance(asset, dict) else ""
        if not POOL_ASSET_RE.match(name):
            continue
        source = pool_asset_path(name)
        if not source.is_file():
            continue
        target_name = _upload_target_name(name, POOL_ASSET_PREFIX)
        target = uploads_root / target_name
        if not target.is_file():
            shutil.copyfile(str(source), str(target))
        mapping[POOL_ASSET_URI_PREFIX + name] = UPLOAD_ASSET_URI_PREFIX + target_name
    return mapping


def copy_pending_asset_to_pool(asset: Any) -> dict[str, Any]:
    """把待审池那一份成品图**复制**进 ``pool_assets/``，返回池内资产条目。

    是复制不是搬：待审行在同一条事务里才被删掉，文件先搬走的话事务一旦回滚
    就再也拼不回来——「池里有了、批次里还留着」可以是半态，「图没了、题也没了」
    是真丢数据。批次 ``assets_json`` 仍记着 ``pimg_`` 那一份，未审数归零时由
    ``service._settle_batch`` 统一清，与本目录互不相干。

    源文件不在就是失败（原判据 3.6 的「图文件缺失」一路）：宁可整条不搬，
    也不让池里躺着一条点开是死链的题。
    """
    name = str((asset or {}).get("name") or "") if isinstance(asset, dict) else ""
    if not PENDING_ASSET_RE.match(name):
        raise PendingError("配图文件名不合法")
    source = asset_path(name)
    if not source.is_file():
        raise PendingError("配图文件已不在中转站目录里，无法搬进重题池")
    raw = source.read_bytes()
    target_name = POOL_ASSET_PREFIX + name[len(PENDING_ASSET_PREFIX):]
    root = pool_assets_dir()
    root.mkdir(parents=True, exist_ok=True)
    target = root / target_name
    if not target.is_file():
        temp = root / (".pool-" + secrets.token_hex(8) + ".tmp")
        try:
            temp.write_bytes(raw)
            os.replace(temp, target)
        finally:
            if temp.exists():
                temp.unlink()
    entry = {key: value for key, value in (asset or {}).items() if key != "name"}
    entry["name"] = target_name
    entry["uri"] = POOL_ASSET_URI_PREFIX + target_name
    entry["bytes"] = len(raw)
    entry["sha256"] = hashlib.sha256(raw).hexdigest()
    return entry


def drop_pool_assets(assets: Iterable[dict[str, Any]]) -> int:
    """只删 ``pool_assets/`` 里的那几份；``pending_assets/`` 与 ``uploads/`` 一个字节不碰。

    目录分开之后，「池里 delete 删到批次还在用的图」这件事在物理上就不成立了。
    但池内条目之间仍可能同图：同内容的 ``pimg_`` 抽走时落成同一个 ``cimg_`` 名字，
    这一条退场前要先问一句「还有别的池内条目引着它吗」，有就留着。
    """
    names = [str((item or {}).get("name") or "") if isinstance(item, dict) else ""
             for item in assets or []]
    keep = _referenced_names("duplicate_pool", ("doc_json", "assets_json"), names)
    deleted = 0
    for name in names:
        if name in keep or not POOL_ASSET_RE.match(name):
            continue
        path = pool_assets_dir() / name
        try:
            if path.is_file():
                path.unlink()
                deleted += 1
        except OSError:
            # 删不掉的残留文件只是垃圾，不该让已经成功的裁决动作报失败。
            pass
    return deleted


def remove_uploaded_copies(mapping: dict[str, str]) -> None:
    """写库没过：把刚复制进 ``uploads/`` 的那几份删掉。

    只删本次复制的产物（:func:`copy_pool_assets_to_uploads` 的输出），绝不动
    ``pending_assets/`` 与 ``pool_assets/`` 里的原件；删不掉就当垃圾留着，
    不让收尾的清理把已经发生的业务失败盖住。
    """
    for _old_uri, new_uri in (mapping or {}).items():
        name = str(new_uri or "")[len(UPLOAD_ASSET_URI_PREFIX):]
        if not name.startswith(UPLOAD_ASSET_PREFIX):
            continue
        try:
            path = Path(settings.uploads_dir) / name
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def rewrite_uri_text(text: str, mapping: dict[str, str]) -> str:
    """把正文（解析、题干）里出现的旧 uri 换成新 uri。

    :func:`rewrite_asset_uris` 还改 ``images`` 数组与题干/选项正文；解析正文也是
    Markdown 文本，图引用就写在里面，「新增解析」并进去的那段必须换一遍，
    不然主库解法里的图指向的还是池子目录。
    """
    body = str(text or "")
    for old_uri, new_uri in (mapping or {}).items():
        body = body.replace(old_uri, new_uri)
    return body


def restore_assets(mapping: dict[str, str]) -> None:
    """写库没过：把已经搬进主库资源目录的配图搬回池子。

    共享的那一份当时是**复制**过去的：池子里原件还在，就只把这次复制到主库的
    副本删掉，绝不把池子里的原件再覆盖一遍；只有搬走的那种才需要搬回来。
    """
    for old_uri, new_uri in mapping.items():
        name = old_uri[len(PENDING_ASSET_URI_PREFIX):]
        target_name = new_uri[len(UPLOAD_ASSET_URI_PREFIX):]
        try:
            source = Path(settings.uploads_dir) / target_name
            if not source.is_file():
                continue
            pending = asset_path(name)
            if pending.is_file():
                source.unlink()
            else:
                shutil.move(str(source), str(pending))
        except (OSError, PendingError):
            pass
