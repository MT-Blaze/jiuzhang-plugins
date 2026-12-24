"""图片黑名单：同一张图（二维码、机构水印等）按 **sha256 + 感知哈希** 永久拦截。

为什么按 sha256：中转站配图本身就是内容寻址（``pimg_<sha256[:16]>``），
同一张水印换名字、换批次、重新上传，字节一样哈希就一样；按文件名拦不住。

为什么还要 pHash：同一张水印被重新截图、缩放、JPEG 重压之后字节全变，
sha256 一点都拦不住。所以每条再存一个 64 位感知哈希（``phash``，16 位 hex），
命中判定用汉明距离 ≤ 阈值（默认 8）做兜底；阈值存在 TOML 顶层，可手工调。

存法：工作区 ``data/image_blacklist.toml``（配置用 TOML，AGENTS §5）。
消费点有三个：
- ``pending.service._prepare_document``：识别/入库时命中就**不落盘、不写文档引用**；
- ``api.assets.upload_asset``：重新框选上传同一张图时回 409，避免绕回来；
- ``api.assets.blacklist_asset``：录入端「加入黑名单」的唯一写入口。

这个模块只做纯文件与字典操作，不碰数据库、不联网；路径解析可注入临时根目录，
单测不会读工作区生产数据。感知哈希只依赖 Pillow（宿主已有），不引 numpy。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import math
import re
import tomllib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse

BLACKLIST_FILENAME = "image_blacklist.toml"
DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
PHASH_RE = re.compile(r"^[0-9a-f]{16}$")
# 与识别侧同一族托管前缀；只认这三种，图标/前端资产不允许拉黑。
URI_ROOTS = ("pending", "uploads", "pool")

# 感知哈希参数：32×32 灰度 → 左上 8×8 低频 DCT → 与中位数比。
DEFAULT_PHASH_THRESHOLD = 8
PHASH_MIN_STDDEV = 4.0
PHASH_SIZE = 32
PHASH_LOW = 8

_MD_IMAGE = r"!\[[^\]]*\]\(\s*{target}\s*\)"
_TEX_IMAGE_HEAD = r"\\includegraphics(?:\[[^\]]*\])?\{\s*"
_TEX_IMAGE_TAIL = r"\s*\}"
# 宿主约定：自建 logger 的 INFO 可能被 lastResort 丢掉，统一挂 uvicorn.error。
_log = logging.getLogger("uvicorn.error")


@dataclass(frozen=True)
class BlacklistEntry:
    """一条黑名单：哈希是主键，uri 只作人工排查线索，note 由老师自己写。

    ``phash`` 放最后且默认空串：旧条目录进来的位置参数不受影响。
    """

    sha256: str
    uri: str = ""
    note: str = ""
    added_at: str = ""
    phash: str = ""


@dataclass(frozen=True)
class BlacklistMatch:
    """一次匹配结论：``reason`` 取 ``"sha256"`` / ``"phash"`` / 空串。"""

    hit: bool = False
    reason: str = ""
    entry: BlacklistEntry | None = None
    distance: int = -1


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def blacklist_path(root: Path | str | None = None) -> Path:
    base = Path(root) if root is not None else Path(_settings().data_dir)
    return base / BLACKLIST_FILENAME


def _settings():  # 延迟导入：单测只给 root 时不碰 SDK 配置
    from jzo_plugin_sdk.config import settings

    return settings


def _roots(overrides: dict[str, Path] | None = None) -> dict[str, Path]:
    if overrides:
        return {str(key): Path(value) for key, value in overrides.items()}
    settings = _settings()
    return {
        "pending": Path(settings.pending_assets_dir),
        "uploads": Path(settings.uploads_dir),
        "pool": Path(settings.pool_assets_dir),
    }


def resolve_uri(uri: str, roots: dict[str, Path] | None = None) -> Path | None:
    """``/static/{pending|uploads|pool}/<name>`` → 真实文件；越界/不存在一律 None。"""
    text = str(uri or "").strip()
    if not text:
        return None
    parsed = urlparse(text)
    if parsed.scheme or parsed.netloc or parsed.query:
        return None
    for kind in URI_ROOTS:
        prefix = "/static/" + kind + "/"
        if not text.startswith(prefix):
            continue
        relative = text[len(prefix):]
        if not relative or "/" in relative or "\\" in relative or relative.startswith("."):
            return None
        root = _roots(roots)[kind]
        target = (root / relative).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            return None
        return target if target.is_file() else None
    return None


def digest_of_uri(uri: str, roots: dict[str, Path] | None = None) -> str:
    """读字节算 sha256；文件不存在回空串（调用方当「拦不住」处理，绝不瞎猜）。"""
    target = resolve_uri(uri, roots)
    if target is None:
        return ""
    try:
        return hashlib.sha256(target.read_bytes()).hexdigest()
    except OSError:
        return ""


# ---------------------------------------------------------------- 感知哈希


_COS_TABLE: list[list[float]] | None = None


def _cos_table() -> list[list[float]]:
    """u=0..7、x=0..31 的 DCT 基函数表，进程内只算一次。"""
    global _COS_TABLE
    if _COS_TABLE is None:
        _COS_TABLE = [
            [math.cos((2 * x + 1) * u * math.pi / (2 * PHASH_SIZE))
             for x in range(PHASH_SIZE)]
            for u in range(PHASH_LOW)
        ]
    return _COS_TABLE


def phash_of_bytes(raw: bytes) -> str:
    """图片字节 → 16 位小写 hex 感知哈希；低对比或坏图回空串（绝不抛异常）。

    流程：灰度 → 32×32 LANCZOS → 8×8 低频 DCT（基函数 cos((2x+1)uπ/64)）
    → 64 个系数取中位数 → 大于中位数为 1，拼成 64 位整数再输出 16 位 hex。
    """
    if not raw:
        return ""
    try:  # 延迟导入：不用图片能力时黑名单模块不该逼宿主装 Pillow
        from PIL import Image, ImageStat
    except ImportError:
        return ""
    try:
        with Image.open(io.BytesIO(raw)) as opened:
            gray = opened.convert("L").resize(
                (PHASH_SIZE, PHASH_SIZE),
                getattr(Image, "Resampling", Image).LANCZOS,
            )
        # 近纯色图（大片留白）DCT 系数几乎全等，比中位数出来的位全是噪声，直接放弃。
        if float(ImageStat.Stat(gray).stddev[0]) < PHASH_MIN_STDDEV:
            return ""
        # Pillow 13 已弃用 getdata()，只用 tobytes()。
        pixels = list(gray.tobytes())
    except Exception:  # 解码/IO 什么都算不出来的图，黑名单不该跟着炸
        return ""

    table = _cos_table()
    # 行方向先做一维 DCT，只留前 8 个低频 u。
    rows = [
        [sum(basis[x] * pixels[y * PHASH_SIZE + x] for x in range(PHASH_SIZE))
         for basis in table]
        for y in range(PHASH_SIZE)
    ]
    # 列方向再压一次，得到 8×8 系数。
    coeffs = [
        sum(table[v][y] * rows[y][u] for y in range(PHASH_SIZE))
        for v in range(PHASH_LOW)
        for u in range(PHASH_LOW)
    ]
    ordered = sorted(coeffs)
    median = (ordered[31] + ordered[32]) / 2
    bits = 0
    for index, value in enumerate(coeffs):
        if value > median:
            bits |= 1 << (len(coeffs) - 1 - index)
    return format(bits, "016x")


def phash_of_uri(uri: str, roots: dict[str, Path] | None = None) -> str:
    """托管地址 → 感知哈希；文件不存在回空串。"""
    target = resolve_uri(uri, roots)
    if target is None:
        return ""
    try:
        return phash_of_bytes(target.read_bytes())
    except OSError:
        return ""


def hamming_hex(left: str, right: str) -> int:
    """两个 16 位 hex 的汉明距离；非法/长度不对一律按最远 64 处理。"""
    one = str(left or "").strip().lower()
    two = str(right or "").strip().lower()
    if not PHASH_RE.match(one) or not PHASH_RE.match(two):
        return 64
    return (int(one, 16) ^ int(two, 16)).bit_count()


# ---------------------------------------------------------------- 存取


def load_entries(root: Path | str | None = None) -> dict[str, BlacklistEntry]:
    """读 TOML；文件缺失/损坏都回空表（黑名单坏了宁可不拦，也不能让录题全挂）。"""
    path = blacklist_path(root)
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}
    images = data.get("images")
    entries: dict[str, BlacklistEntry] = {}
    if not isinstance(images, dict):
        return entries
    for digest, raw in images.items():
        key = str(digest).strip().lower()
        if not DIGEST_RE.match(key):
            continue
        row = raw if isinstance(raw, dict) else {}
        entries[key] = BlacklistEntry(
            sha256=key,
            uri=str(row.get("uri") or ""),
            note=str(row.get("note") or ""),
            added_at=str(row.get("added_at") or ""),
            phash=str(row.get("phash") or "").strip().lower(),
        )
    return entries


def load_threshold(root: Path | str | None = None) -> int:
    """读顶层 ``phash_threshold``；缺失/损坏/越界一律回默认 8。"""
    path = blacklist_path(root)
    if not path.is_file():
        return DEFAULT_PHASH_THRESHOLD
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return DEFAULT_PHASH_THRESHOLD
    value = data.get("phash_threshold")
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_PHASH_THRESHOLD
    if value < 0 or value > 64:
        return DEFAULT_PHASH_THRESHOLD
    return value


def _toml_string(value: str) -> str:
    """TOML 基本字符串：JSON 的转义集合是它的子集，引号/反斜杠都安全。"""
    return json.dumps(str(value), ensure_ascii=False)


def save_entries(entries: dict[str, BlacklistEntry],
                 root: Path | str | None = None,
                 threshold: int | None = None) -> Path:
    """整表落盘；``threshold`` 不传就沿用盘上现值，绝不把用户手改的阈值重置。"""
    path = blacklist_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if threshold is None:
        threshold = load_threshold(root)
    lines = [
        "# 图片黑名单：键是图片字节的 sha256；识别/入库与配图上传都会先核这一张表。",
        "# 由录题工作台「加入黑名单」自动维护，也可手工增删。",
        "# phash_threshold：感知哈希（16 位 hex）的汉明距离阈值，越小越严。",
        f"phash_threshold = {int(threshold)}",
        "[images]",
    ]
    for digest in sorted(entries):
        row = entries[digest]
        lines.append("")
        lines.append(f"[images.{_toml_string(digest)}]")
        lines.append(f"added_at = {_toml_string(row.added_at or now_iso())}")
        if row.uri:
            lines.append(f"uri = {_toml_string(row.uri)}")
        if row.note:
            lines.append(f"note = {_toml_string(row.note)}")
        if row.phash:
            lines.append(f"phash = {_toml_string(row.phash)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def add(uri: str = "", sha256: str = "", note: str = "",
        root: Path | str | None = None,
        roots: dict[str, Path] | None = None) -> BlacklistEntry:
    """按 uri 或哈希新增一条；同一个哈希重复加入只更新备注与时间。

    uri 可读时顺手算 pHash（算不出来就留空，坏图照样能按 sha256 拦住）；
    同 sha256 幂等，旧 phash/uri/note 都保留，只有这次算出非空 phash 才覆盖。
    """
    digest = str(sha256 or "").strip().lower()
    raw = b""
    target = resolve_uri(uri, roots) if uri else None
    if target is not None:
        try:
            raw = target.read_bytes()
        except OSError:
            raw = b""
    if raw and not digest:
        digest = hashlib.sha256(raw).hexdigest()
    if not DIGEST_RE.match(digest):
        raise ValueError("图片不存在或路径非法，算不出 sha256")
    entries = load_entries(root)
    previous = entries.get(digest)
    entry = BlacklistEntry(
        sha256=digest,
        uri=str(uri or (previous.uri if previous else "")),
        note=str(note or (previous.note if previous else "")),
        added_at=now_iso(),
        phash=(phash_of_bytes(raw) if raw else "")
        or (previous.phash if previous else ""),
    )
    entries[digest] = entry
    save_entries(entries, root)
    return entry


# ---------------------------------------------------------------- 匹配


def is_blocked(sha256: str, root: Path | str | None = None) -> bool:
    digest = str(sha256 or "").strip().lower()
    return bool(digest) and digest in load_entries(root)


def digest_is_blocked(digest: str, roots: dict[str, Path] | None = None) -> bool:
    """先按根目录读生产黑名单；供 ``api.assets`` 用。"""
    return is_blocked(digest)


def uri_is_blocked(uri: str, root: Path | str | None = None,
                   roots: dict[str, Path] | None = None) -> bool:
    digest = digest_of_uri(uri, roots)
    return bool(digest) and is_blocked(digest, root)


def match_sha256(digest: str, root: Path | str | None = None) -> BlacklistMatch:
    """精确命中：字节完全一样。"""
    key = str(digest or "").strip().lower()
    if not DIGEST_RE.match(key):
        return BlacklistMatch()
    entry = load_entries(root).get(key)
    if entry is None:
        return BlacklistMatch()
    _log.info("图片黑名单命中：sha256=%s", key)
    return BlacklistMatch(hit=True, reason="sha256", entry=entry, distance=0)


def match_phash(phash: str, root: Path | str | None = None,
                threshold: int | None = None) -> BlacklistMatch:
    """相似命中：与所有非空 phash 比汉明距离，取最近一条，≤ 阈值才算中。"""
    probe = str(phash or "").strip().lower()
    if not PHASH_RE.match(probe):
        return BlacklistMatch()
    limit = load_threshold(root) if threshold is None else int(threshold)
    best: BlacklistEntry | None = None
    best_distance = 65
    for entry in load_entries(root).values():
        if not entry.phash:
            continue
        distance = hamming_hex(probe, entry.phash)
        if distance < best_distance:
            best, best_distance = entry, distance
    if best is None or best_distance > limit:
        return BlacklistMatch()
    _log.info("图片黑名单命中：phash=%s 距离=%d 阈值=%d", probe, best_distance, limit)
    return BlacklistMatch(hit=True, reason="phash", entry=best, distance=best_distance)


def match_bytes(raw: bytes, root: Path | str | None = None) -> BlacklistMatch:
    """先 sha256 精确、再 pHash 相似；命中打一条 INFO（reason 只在真命中时非空）。"""
    if not raw:
        return BlacklistMatch()
    exact = match_sha256(hashlib.sha256(raw).hexdigest(), root)
    if exact.hit:
        return exact
    return match_phash(phash_of_bytes(raw), root)


def match_uri(uri: str, root: Path | str | None = None,
              roots: dict[str, Path] | None = None) -> BlacklistMatch:
    """托管地址 → 匹配；文件不存在回未命中，不报错。字节只读一次。"""
    target = resolve_uri(uri, roots)
    if target is None:
        return BlacklistMatch()
    try:
        raw = target.read_bytes()
    except OSError:
        return BlacklistMatch()
    return match_bytes(raw, root)


def strip_refs(text: Any, targets: Iterable[str]) -> str:
    """从正文里删掉指向这些 uri / ``asset://id`` 的图片引用（只删图，不删字）。"""
    value = str(text if text is not None else "")
    for raw in targets:
        target = str(raw or "").strip()
        if not target:
            continue
        escaped = re.escape(target)
        value = re.sub(_MD_IMAGE.format(target=escaped), "", value)
        value = re.sub(_TEX_IMAGE_HEAD + escaped + _TEX_IMAGE_TAIL, "", value)
        value = value.replace(target, "")
    # 引用删掉后留下的双空格/行尾空格顺手收一下；正文其余字符原样保留。
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = re.sub(r"[ \t]+\n", "\n", value)
    return value


def drop_blocked(document: dict[str, Any], blocked_ids: Iterable[str],
                 blocked_uris: Iterable[str] = ()) -> dict[str, Any]:
    """把命中黑名单的图片从一份题目文档里摘干净（原地改，返回同一份）。

    摘三处：``images`` 条目、选项 ``image_ids``、题干/选项/解析里的图片引用。
    哈希命中但文件名未知（还没落盘）时，只能靠 ``asset://<id>`` 与 id 两把钥匙。
    """
    ids = {str(value) for value in blocked_ids if value}
    uris = {str(value) for value in blocked_uris if value}
    targets = set(uris)
    targets.update("asset://" + image_id for image_id in ids)

    images = document.get("images")
    if isinstance(images, list):
        kept = []
        for image in images:
            if not isinstance(image, dict):
                kept.append(image)
                continue
            image_id = str(image.get("id") or "")
            uri = str(image.get("uri") or "")
            if image_id in ids or (uri and uri in uris):
                if uri:
                    targets.add(uri)
                if image_id:
                    targets.add("asset://" + image_id)
                continue
            kept.append(image)
        document["images"] = kept

    for option in document.get("options") or []:
        if not isinstance(option, dict):
            continue
        if isinstance(option.get("image_ids"), list):
            option["image_ids"] = [
                image_id for image_id in option["image_ids"]
                if str(image_id) not in ids
            ]
        if isinstance(option.get("content"), str):
            option["content"] = strip_refs(option["content"], targets)

    if isinstance(document.get("stem"), str):
        document["stem"] = strip_refs(document["stem"], targets)
    from ..ingest.intake import solution_fields
    solution_fields.map_texts(document, lambda value: strip_refs(value, targets))
    return document


__all__ = [
    "BLACKLIST_FILENAME",
    "BlacklistEntry",
    "BlacklistMatch",
    "DEFAULT_PHASH_THRESHOLD",
    "PHASH_LOW",
    "PHASH_MIN_STDDEV",
    "PHASH_SIZE",
    "add",
    "blacklist_path",
    "digest_is_blocked",
    "digest_of_uri",
    "drop_blocked",
    "hamming_hex",
    "is_blocked",
    "load_entries",
    "load_threshold",
    "match_bytes",
    "match_phash",
    "match_sha256",
    "match_uri",
    "phash_of_bytes",
    "phash_of_uri",
    "resolve_uri",
    "save_entries",
    "strip_refs",
    "uri_is_blocked",
]
