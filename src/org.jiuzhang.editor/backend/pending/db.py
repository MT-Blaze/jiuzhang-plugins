'中转站的库层：独立 SQLite、号段、结构版本与字典基线。'
from __future__ import annotations
import hashlib
import re
import secrets
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from jzo_plugin_sdk import wire
from ..questions import store as questions
from jzo_plugin_sdk.config import settings
from jzo_plugin_sdk.content import pinyin
PENDING_ID_PREFIX = "p_"
PENDING_ID_RE = re.compile(r"^p_[A-Za-z0-9_-]{8,64}$")
POOL_ID_PREFIX = "pool_"
POOL_ACTION_ID_PREFIX = "pa_"
POOL_ID_RE = re.compile(r"^pool_[A-Za-z0-9_-]{8,64}$")
BATCH_ID_RE = re.compile(r"^B-\d{3,}$")
SOURCE_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
PENDING_DB_FILENAME = "pending.db"
PENDING_SQLITE_MAGIC = b"SQLite format 3\x00"
LOCAL_TZ = timezone(timedelta(hours=8))
PENDING_ASSETS_DIRNAME = "pending_assets"
PENDING_ASSET_PREFIX = "pimg_"
PENDING_ASSET_RE = re.compile(r"^pimg_[0-9a-f]{16}\.(?:png|jpg|webp|svg)$")
PENDING_ASSET_URI_PREFIX = "/static/pending/"
UPLOAD_ASSET_URI_PREFIX = "/static/uploads/"
UPLOAD_ASSET_PREFIX = "img_"
POOL_ASSETS_DIRNAME = "pool_assets"
POOL_ASSET_PREFIX = "cimg_"
POOL_ASSET_RE = re.compile(r"^cimg_[0-9a-f]{16}\.(?:png|jpg|webp)$")
POOL_ASSET_URI_PREFIX = "/static/pool/"
SCHEMA_VERSION = 19
MAX_BATCH_QUESTIONS = 500
MAX_ASSET_BYTES = 8 * 1024 * 1024
MAX_DATA_URL_CHARS = 12 * 1024 * 1024
DATA_URL_RE = re.compile(r"^data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=]+)$")
EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
              "image/svg+xml": ".svg"}
_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")
META_SCHOOL_LIMIT = 24
META_NAME_LIMIT = 120
HIDDEN_TAG_PREFIX = "#"
GROUP_SEP = "|"
GROUP_ITEM_SEP = "\x1f"
_PICK_STATS_DDL = """
CREATE TABLE IF NOT EXISTS school_pick_stats (
    code         TEXT PRIMARY KEY,
    pick_count   INTEGER NOT NULL DEFAULT 0,
    last_used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_school_pick_stats_count
    ON school_pick_stats (pick_count DESC);
"""
_REGION_PICK_STATS_DDL = """
CREATE TABLE IF NOT EXISTS region_pick_stats (
    region_id    INTEGER PRIMARY KEY,
    pick_count   INTEGER NOT NULL DEFAULT 0,
    last_used_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_region_pick_stats_count
    ON region_pick_stats (pick_count DESC);
"""
_SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    batch_id      TEXT PRIMARY KEY,
    label         TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    source_backup TEXT NOT NULL DEFAULT '',
    source_name   TEXT NOT NULL DEFAULT '',
    -- 原文件内容的 sha256（v14，文件级查重）：同一条 sha 且仍有未审题的批次，
    -- 再拖同一份文件进来就不再建新批。老库由 v13→v14 迁移尽量回填，回填不到的留空串。
    source_sha256 TEXT NOT NULL DEFAULT '',
    meta_json     TEXT NOT NULL DEFAULT '{}',
    approved_json TEXT NOT NULL DEFAULT '[]',
    total         INTEGER NOT NULL DEFAULT 0,
    pending_count INTEGER NOT NULL DEFAULT 0,
    assets_json   TEXT NOT NULL DEFAULT '[]',
    -- 原卷页面图（批次层，不挂题身）：[{"name","uri","page"}]。
    page_assets_json TEXT NOT NULL DEFAULT '[]',
    -- 原卷批次：1 表示这一批按原卷大图导入，左栏整卷铺页图、老师自己框选切题。
    -- 判定要跨刷新与重启都留着，不能靠「当前有没有题」来猜。
    scan_batch    INTEGER NOT NULL DEFAULT 0,
    -- 解析路由体检：{channel, text_layer, garbled, ...}。只给老师提示，不触发 AI。
    route_json    TEXT NOT NULL DEFAULT '{}',
    -- 批次公共元数据的展示快照（v16）：按 meta_json 与学校字典代号缓存的 decorate 结果。
    meta_cache_json TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS workspace_globals (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    stage       TEXT NOT NULL DEFAULT '',
    subject_id  INTEGER,
    version_id  INTEGER,
    updated_at  TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS pending_questions (
    id          TEXT PRIMARY KEY,
    batch_id    TEXT NOT NULL,
    doc_json    TEXT NOT NULL,
    assets_json TEXT NOT NULL,
    origin      TEXT NOT NULL DEFAULT '',
    page_no     INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    seq         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_pending_questions_batch
    ON pending_questions (batch_id, created_at ASC, id ASC);
CREATE TABLE IF NOT EXISTS meta_history (
    kind       TEXT NOT NULL,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (kind, value)
);
CREATE TABLE IF NOT EXISTS schools (
    id         TEXT PRIMARY KEY,
    full_name  TEXT NOT NULL,
    short_name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_schools_short_name ON schools (short_name);
CREATE INDEX IF NOT EXISTS idx_schools_full_name ON schools (full_name);
CREATE TABLE IF NOT EXISTS scene_types (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exam_types (
    name       TEXT NOT NULL,
    scene      TEXT NOT NULL DEFAULT '',
    weight     INTEGER NOT NULL DEFAULT 0,
    pinyin     TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (name, scene)
);
CREATE INDEX IF NOT EXISTS idx_exam_types_name ON exam_types (name);
-- 整批初查的结论（军令 #32 · S3 判据 3.3）。进程内缓存只是「这一次会话里的快取」，
-- 底座一起就全空；批次卡片于是报「还没扫」，老师重开程序会以为初查白跑了。
-- 这两张表就是让结论跨过重启可读：**只存结论，不存题目**，池内容永远是事实来源。
CREATE TABLE IF NOT EXISTS dedupe_scans (
    batch_id      TEXT PRIMARY KEY,
    provider_id   TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL,                 -- done / failed
    scanned       INTEGER NOT NULL DEFAULT 0,
    redundant     INTEGER NOT NULL DEFAULT 0,
    batch_redundant INTEGER NOT NULL DEFAULT 0,
    bank_redundant  INTEGER NOT NULL DEFAULT 0,
    main_scanned  INTEGER NOT NULL DEFAULT 0,
    tier          TEXT NOT NULL DEFAULT 'loose',
    truncated     INTEGER NOT NULL DEFAULT 0,
    code          TEXT NOT NULL DEFAULT '',      -- failed 时的机读码（可重试）
    retryable     INTEGER NOT NULL DEFAULT 0,
    message       TEXT NOT NULL DEFAULT '',      -- failed 时给老师看的那句话
    finished_at   TEXT NOT NULL,
    generation    INTEGER NOT NULL DEFAULT 0     -- 落库时的进程内世代号，防旧代覆盖新代
);
CREATE TABLE IF NOT EXISTS dedupe_findings (
    batch_id     TEXT NOT NULL,
    item_id      TEXT NOT NULL,
    reason       TEXT NOT NULL,                  -- batch（批内互重）/ bank（主库已有）
    keep_id      TEXT NOT NULL DEFAULT '',       -- reason=batch 时保留者；bank 为空
    existing_id  TEXT NOT NULL DEFAULT '',       -- reason=bank 时命中的主题号
    level        TEXT NOT NULL,                  -- certain/very_similar/fairly_similar/possible
    percent      INTEGER NOT NULL DEFAULT 0,
    similarity   REAL NOT NULL DEFAULT 0,        -- 骨架相似度：候选行的可解释数字
    fingerprint  TEXT NOT NULL DEFAULT '',
    signals_json TEXT NOT NULL DEFAULT '[]',     -- 可展开的命中/未命中明细（原样回投）
    -- 跨批候选的对端批次（v14）：reason=pool 时指向「别批」，其余 reason 恒为空串。
    -- 只作提示，绝不参与 drop_ids / 一键剔除。
    peer_batch_id TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL,
    PRIMARY KEY (batch_id, item_id)
);
CREATE INDEX IF NOT EXISTS idx_dedupe_findings_batch_level
    ON dedupe_findings (batch_id, level, item_id);
-- 重题池（军令 #32 · S4 判据 4.1–4.3）。这张表**独立于待审池与批次**：
-- 一条进来题只占一条（``item_id`` 唯一），自带题目文档与自己裁下来的成品图，
-- 批次删了照常可读；来源批次号与原文件名只是溯源字段。整页底图不进这里。
CREATE TABLE IF NOT EXISTS duplicate_pool (
    pool_id      TEXT PRIMARY KEY,
    item_id      TEXT NOT NULL UNIQUE,          -- 一条一题：同一进来题不占两条
    batch_id     TEXT NOT NULL DEFAULT '',      -- 溯源：来自哪一批（不作外键）
    source_name  TEXT NOT NULL DEFAULT '',      -- 溯源：来自哪个原文件
    provider_id  TEXT NOT NULL DEFAULT '',      -- 配的主库
    main_id      TEXT NOT NULL DEFAULT '',      -- 最像的那道主库原题
    level        TEXT NOT NULL DEFAULT '',      -- certain/very_similar/fairly_similar/possible
    percent      INTEGER NOT NULL DEFAULT 0,
    similarity   REAL NOT NULL DEFAULT 0,
    signals_json TEXT NOT NULL DEFAULT '[]',
    doc_json     TEXT NOT NULL,                 -- 池内自带完整题目文档
    assets_json  TEXT NOT NULL DEFAULT '[]',    -- 只记题自己的成品图，不记底图
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_duplicate_pool_main ON duplicate_pool (main_id, item_id);
CREATE INDEX IF NOT EXISTS idx_duplicate_pool_batch ON duplicate_pool (batch_id);
-- 裁决记录（判据 4.9 + 5.3 的数据层那一半）：条目裁决完就从池里退场，
-- 但这条记录留着——拖档重扫时按它挡住复活，同时它就是最小审计
-- （时间、动作、来源批次、主库题 id），不再另开第三张表。
CREATE TABLE IF NOT EXISTS pool_actions (
    action_id   TEXT PRIMARY KEY,
    pool_id     TEXT NOT NULL DEFAULT '',
    item_id     TEXT NOT NULL DEFAULT '',
    batch_id    TEXT NOT NULL DEFAULT '',       -- 来源批次（审计字段）
    main_id     TEXT NOT NULL DEFAULT '',       -- 主库题 id（审计字段）
    action      TEXT NOT NULL,                  -- 四个动作之一
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pool_actions_item ON pool_actions (item_id, created_at);
-- 原页证据复核（v15）：疑点驱动、只报不改；独立存放，绝不回写题目正文。
-- status 记复核结论（pending/match/mismatch/uncertain/skipped/text_only/cancelled），
-- decision 留给老师采用/忽略（''/adopted/ignored），建议单独存 suggestion。
CREATE TABLE IF NOT EXISTS evidence_reviews (
    id               TEXT PRIMARY KEY,
    batch_id         TEXT NOT NULL,
    pending_id       TEXT NOT NULL DEFAULT '',
    run_id           TEXT NOT NULL DEFAULT '',
    question_no      TEXT NOT NULL DEFAULT '',
    field            TEXT NOT NULL,
    kind             TEXT NOT NULL,
    severity         TEXT NOT NULL DEFAULT 'warn',
    original_excerpt TEXT NOT NULL DEFAULT '',
    current_text     TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL DEFAULT 'pending',
    suggestion       TEXT NOT NULL DEFAULT '',
    evidence         TEXT NOT NULL DEFAULT '',
    reason           TEXT NOT NULL DEFAULT '',
    crops_json       TEXT NOT NULL DEFAULT '[]',
    meta_json        TEXT NOT NULL DEFAULT '{}',
    decision         TEXT NOT NULL DEFAULT '',
    model            TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    checked_at       TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_evidence_reviews_batch
    ON evidence_reviews (batch_id, pending_id, created_at);
CREATE INDEX IF NOT EXISTS idx_evidence_reviews_item
    ON evidence_reviews (pending_id, created_at);
-- 批次解析作业状态（v17）：每批一条，断点续跑账本。状态只认本表；
-- route_json 仍是展示快照，不承载调度语义。
CREATE TABLE IF NOT EXISTS parse_jobs (
    batch_id         TEXT PRIMARY KEY,
    pending_id       TEXT NOT NULL DEFAULT '',
    source_name      TEXT NOT NULL DEFAULT '',
    source_sha256    TEXT NOT NULL DEFAULT '',
    page_only        INTEGER NOT NULL DEFAULT 0,
    layout_engine    TEXT NOT NULL DEFAULT 'auto',
    recognize_engine TEXT NOT NULL DEFAULT 'auto',
    parse_workers    INTEGER NOT NULL DEFAULT 1,
    status           TEXT NOT NULL DEFAULT 'queued',  -- queued/running/done/failed
    error            TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    started_at       TEXT NOT NULL DEFAULT '',
    finished_at      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_parse_jobs_status
    ON parse_jobs (status, created_at);
""" + _PICK_STATS_DDL + _REGION_PICK_STATS_DDL
class PendingError(Exception):
    """中转站操作失败（数据不合规、库不可写等）。"""
class PendingDatabaseCorrupt(PendingError):
    """中转站库文件存在但不是 SQLite：报错必须带路径与字节数，不许抛 sqlite3 原文。"""
    def __init__(self, path: Any, size: Any = 0, *, reason: str = "") -> None:
        self.path = str(path)
        self.size = int(size or 0)
        message = f"中转站库文件不是 SQLite：{self.path}（{self.size} 字节）"
        if reason:
            message += "；" + reason
        super().__init__(message + "。请从备份恢复或重建中转站库。")
class PendingNotFound(PendingError):
    """池子里没有这一条（或没有这个批次）。"""
class PendingConflict(PendingError):
    """同一条被并发处理掉了。"""
class PendingDuplicate(PendingError):
    '主库已有同题。``existing_id`` 指向主库里那道题。'
    def __init__(self, message: str, existing_id: str = "") -> None:
        super().__init__(message)
        self.existing_id = existing_id
class PendingDuplicateAnswer(PendingDuplicate):
    '主库已有高度相似题，**且两边答案对不上**——这一档只许放弃，不许覆盖或合并。'
    def __init__(self, message: str, existing_id: str = "", *, existing: str = "",
                 incoming: str = "") -> None:
        super().__init__(message, existing_id)
        self.existing_answer = existing
        self.incoming_answer = incoming
def pending_db_path() -> Path:
    """中转站库文件：当前工作区下的独立 SQLite。"""
    return Path(settings.data_dir) / PENDING_DB_FILENAME
def pending_assets_dir() -> Path:
    """中转站配图目录：入库前配图只落在这里。"""
    return Path(settings.data_dir) / PENDING_ASSETS_DIRNAME
def pool_assets_dir() -> Path:
    """重题池成品图目录：只归重题池自己清理，批次那边的删除动作碰不到这里。"""
    return Path(settings.data_dir) / POOL_ASSETS_DIRNAME
def _database_size(path: Path) -> int:
    """库文件字节数；取不到就算 0，报错本身不该被统计失败再打断一次。"""
    try:
        return int(path.stat().st_size)
    except OSError:
        return 0
def is_sqlite_corruption(error: BaseException) -> bool:
    '这条 sqlite3 错误是不是「文件不是库/库坏了」，而不是锁/约束/用法错。'
    if not isinstance(error, sqlite3.DatabaseError):
        return False
    if type(error) is sqlite3.DatabaseError:
        return True
    text = str(error).lower()
    return any(marker in text for marker in
               ("not a database", "malformed", "encrypted"))
def _refuse_foreign_sqlite(path: Path) -> bool:
    '打开前先验文件头：空白文件算新库，其余不是 SQLite format 3 一律拒开。'
    if not path.is_file():
        return False
    size = _database_size(path)
    if size == 0:  # 0 字节是合法的新库，交给 SQLite 自己写头
        return False
    try:
        with path.open("rb") as handle:
            head = handle.read(20)
    except OSError as exc:
        raise PendingDatabaseCorrupt(
            path, size, reason="文件读不出来：" + type(exc).__name__) from exc
    if head[:16] != PENDING_SQLITE_MAGIC:
        raise PendingDatabaseCorrupt(
            path, size, reason="文件头不是 SQLite format 3")
    return len(head) >= 20 and head[18:20] == b"\x02\x02"
def connect() -> sqlite3.Connection:
    path = pending_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    already_wal = _refuse_foreign_sqlite(path)
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(path, timeout=10.0)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA busy_timeout = 5000")
        con.execute("PRAGMA temp_store = MEMORY")
        if not already_wal:
            try:
                con.execute("PRAGMA journal_mode = WAL")
            except sqlite3.Error:
                pass
        _ensure_schema(con, str(path))
    except sqlite3.DatabaseError as exc:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass
        if not is_sqlite_corruption(exc):
            raise
        raise PendingDatabaseCorrupt(
            path, _database_size(path), reason="SQLite 打开失败：" + type(exc).__name__) from exc
    except BaseException:
        if con is not None:
            con.close()
        raise
    return con
def _table_names(con: sqlite3.Connection) -> set[str]:
    return {row[0] for row in con.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
    )}
_DEDUPE_COLUMN_PATCHES = {
    "dedupe_scans": (("message", "TEXT NOT NULL DEFAULT ''"),),
    "dedupe_findings": (("similarity", "REAL NOT NULL DEFAULT 0"),),
}
_PAGE_COLUMN_PATCHES = {
    "batches": (("page_assets_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("scan_batch", "INTEGER NOT NULL DEFAULT 0")),
    "pending_questions": (("page_no", "INTEGER NOT NULL DEFAULT 1"),),
}
_SOURCE_SHA_COLUMN_PATCHES = {
    "batches": (("source_sha256", "TEXT NOT NULL DEFAULT ''"),),
    "dedupe_findings": (("peer_batch_id", "TEXT NOT NULL DEFAULT ''"),),
}
_DEDUPE_TABLES = ("dedupe_scans", "dedupe_findings")
_POOL_TABLES = ("duplicate_pool", "pool_actions")
_PICK_STATS_TABLES = ("school_pick_stats", "region_pick_stats")
_EVIDENCE_TABLES = ("evidence_reviews",)
_PARSE_JOB_TABLES = ("parse_jobs",)
def _ensure_dedupe_columns(con: sqlite3.Connection) -> None:
    '``PRAGMA table_info`` 逐表探一次，缺列才 ``ALTER TABLE ADD COLUMN``。'
    names = _table_names(con)
    if not set(_DEDUPE_TABLES + _POOL_TABLES + _PICK_STATS_TABLES
               + _EVIDENCE_TABLES + _PARSE_JOB_TABLES) <= names:
        for statement in _SCHEMA.strip().split(";"):
            text = statement.strip()
            if text:
                con.execute(text)
        con.commit()
        return
    patched = False
    for patches_by_table in (_DEDUPE_COLUMN_PATCHES, _PAGE_COLUMN_PATCHES,
                             _SOURCE_SHA_COLUMN_PATCHES):
        for table, patches in patches_by_table.items():
            if table not in names:
                continue
            have = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
            for column, ddl in patches:
                if column in have:
                    continue
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
                patched = True
    if patched:
        con.commit()
_SCHEMA_READY_LOCK = threading.Lock()
_SCHEMA_READY: set[str] = set()
def _ensure_schema(con: sqlite3.Connection, path_key: str = "") -> None:
    version = int(con.execute("PRAGMA user_version").fetchone()[0])
    if version > SCHEMA_VERSION:
        raise PendingError(
            f"中转站结构版本 {version} 高于程序支持的 {SCHEMA_VERSION}，请升级程序或恢复备份。"
        )
    if version == SCHEMA_VERSION:
        if path_key:
            with _SCHEMA_READY_LOCK:
                if path_key in _SCHEMA_READY:
                    return
        else:
            pass
        ready_marker = path_key
    else:
        ready_marker = ""
        if path_key:
            with _SCHEMA_READY_LOCK:
                _SCHEMA_READY.discard(path_key)
    if version == SCHEMA_VERSION:
        _ensure_dedupe_columns(con)
        if ready_marker:
            with _SCHEMA_READY_LOCK:
                _SCHEMA_READY.add(ready_marker)
        return
    if version == 1:
        if "pending_items" in _table_names(con):
            con.execute("ALTER TABLE pending_items RENAME TO pending_items_v1")
    for statement in _SCHEMA.strip().split(";"):
        text = statement.strip()
        if text:
            con.execute(text)
    if version == 1:
        _migrate_v1_rows(con)
    if version < 3:
        _migrate_v2_columns(con)
    if version < 4:
        _migrate_v3_sequence(con)
    if version < 5:
        _migrate_v4_dictionary(con)
    if version < 6:
        _migrate_v5_pinyin(con)
    if version < 9:
        _migrate_v8_page_images(con)
    if version < 10:
        _migrate_v9_scan_batch(con)
    if version < 11:
        _migrate_v10_route_json(con)
    if version < 12:
        _migrate_v11_school_pick_stats(con)
    if version < 13:
        _migrate_v12_region_pick_stats(con)
    if version < 14:
        _migrate_v13_source_sha(con)
    if version < 15:
        _migrate_v14_evidence_reviews(con)
    if version < 16:
        _migrate_v15_meta_cache(con)
    if version < 17:
        _migrate_v16_parse_jobs(con)
    if 0 < version < 18:
        # v17 → v18：doc_json 文本规范化要备份 + 单事务，旧迁移先落盘再交接。
        con.commit()
        from . import migrate_v18
        migrate_v18.upgrade(con, path_key=path_key)
    if 0 < version < 19:
        # v18 → v19：罗马小问标号/选项图改判/题头分值规范化（各自备份 + 单事务）。
        con.commit()
        from . import migrate_v19
        migrate_v19.upgrade(con, path_key=path_key)
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_pending_questions_seq"
        " ON pending_questions (batch_id, seq ASC)"
    )
    if version != SCHEMA_VERSION:
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    con.commit()
def _school_id_for_name(name: str) -> str:
    """迁移与旧客户端按名字建档时的稳定 ID：同一名字在哪台机器上都得到同一号。"""
    return "sch_" + hashlib.sha256(("school:" + name).encode("utf-8")).hexdigest()[:11]
def _migrate_v4_dictionary(con: sqlite3.Connection) -> None:
    'v4 → v5：把旧批次里的学校名搬进字典，题目只留 ID。'
    now = questions.now_iso()
    rows = con.execute(
        "SELECT batch_id, source_name, meta_json FROM batches"
    ).fetchall()
    for row in rows:
        try:
            meta = wire.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        names = meta.pop("schools", None)
        if isinstance(names, list) and names:
            ids = [str(item) for item in (meta.get("school_ids") or []) if str(item)]
            for raw in names:
                name = str(raw or "").strip()[:120]
                if not name:
                    continue
                existing = con.execute(
                    "SELECT id FROM schools WHERE full_name = ? OR short_name = ? LIMIT 1",
                    (name, name),
                ).fetchone()
                if existing is not None:
                    school_id = str(existing["id"])
                else:
                    school_id = _school_id_for_name(name)
                    con.execute(
                        "INSERT OR IGNORE INTO schools"
                        " (id, full_name, short_name, created_at, updated_at)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (school_id, name, name[:60], now, now),
                    )
                if school_id not in ids:
                    ids.append(school_id)
            meta["school_ids"] = ids
        original = str(row["source_name"] or "").strip()[:120]
        if original:
            meta.setdefault("source_name", original)
            meta.setdefault("display_name", meta["source_name"])
        meta.pop("standard_name", None)
        meta.pop("name_mode", None)
        con.execute(
            "UPDATE batches SET meta_json = ? WHERE batch_id = ?",
            (wire.dumps(meta, ensure_ascii=False, separators=(",", ":")), row["batch_id"]),
        )
def _migrate_v5_pinyin(con: sqlite3.Connection) -> None:
    'v5 → v6：旧字典表补一列拼音首字母。'
    columns = {str(row["name"]) for row in con.execute("PRAGMA table_info(exam_types)")}
    if "pinyin" not in columns:
        con.execute("ALTER TABLE exam_types ADD COLUMN pinyin TEXT NOT NULL DEFAULT ''")
    rows = con.execute("SELECT DISTINCT name FROM exam_types").fetchall()
    for row in rows:
        name = str(row["name"])
        con.execute("UPDATE exam_types SET pinyin = ? WHERE name = ?",
                    (pinyin.initials(name), name))
def _migrate_v3_sequence(con: sqlite3.Connection) -> None:
    'v3 → v4：给每一批的题补上「录入次序」。'
    columns = {str(row["name"]) for row in con.execute("PRAGMA table_info(pending_questions)")}
    if "seq" not in columns:
        con.execute("ALTER TABLE pending_questions ADD COLUMN seq INTEGER NOT NULL DEFAULT 0")
    rows = con.execute(
        "SELECT id, batch_id FROM pending_questions"
        " ORDER BY batch_id ASC, created_at ASC, id ASC"
    ).fetchall()
    counters: dict[str, int] = {}
    for row in rows:
        batch_id = str(row["batch_id"])
        counters[batch_id] = counters.get(batch_id, 0) + 1
        con.execute("UPDATE pending_questions SET seq = ? WHERE id = ?",
                    (counters[batch_id], row["id"]))
def _migrate_v8_page_images(con: sqlite3.Connection) -> None:
    'v8 → v9：批次补原卷页面图清单，待审条目补页号。'
    for table, patches in _PAGE_COLUMN_PATCHES.items():
        have = {str(row[1]) for row in con.execute(f"PRAGMA table_info({table})")}
        for column, ddl in patches:
            if column not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
def _migrate_v9_scan_batch(con: sqlite3.Connection) -> None:
    """v9 → v10：批次补「纯图片卷」标记，默认 0（老批次都按有文本处理）。"""
    have = {str(row[1]) for row in con.execute("PRAGMA table_info(batches)")}
    if "scan_batch" not in have:
        con.execute("ALTER TABLE batches ADD COLUMN scan_batch INTEGER NOT NULL DEFAULT 0")
def _migrate_v10_route_json(con: sqlite3.Connection) -> None:
    """v10 → v11：批次补解析路由体检，默认空对象（老批次没跑过新探测器）。"""
    have = {str(row[1]) for row in con.execute("PRAGMA table_info(batches)")}
    if "route_json" not in have:
        con.execute("ALTER TABLE batches ADD COLUMN route_json TEXT NOT NULL DEFAULT '{}'")
def _migrate_v11_school_pick_stats(con: sqlite3.Connection) -> None:
    'v11 → v12：新增学校使用频次表（只影响候选排序，不动题库引擎 schema）。'
    for statement in _PICK_STATS_DDL.strip().split(";"):
        text = statement.strip()
        if text:
            con.execute(text)
def _migrate_v12_region_pick_stats(con: sqlite3.Connection) -> None:
    'v12 → v13：新增参考地区的使用频次表（只影响候选排序，不动题库引擎 schema）。'
    for statement in _REGION_PICK_STATS_DDL.strip().split(";"):
        text = statement.strip()
        if text:
            con.execute(text)
def _sha256_of_file(path: Path) -> str:
    """算一份原文件副本的 sha256；读不出来回空串（回填失败不许把迁移带崩）。"""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()
def _source_backup_file(source_backup: Any) -> Path | None:
    '批次上的原文件副本 → 磁盘路径；认不出、越界、文件不在都回 None。'
    raw = str(source_backup or "").strip()
    if not raw:
        return None
    if raw.startswith("["):
        try:
            items = wire.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(items, list) or len(items) != 1:
            return None
        raw = str(items[0] or "")
    if not raw or raw.startswith("/") or "\\" in raw:
        return None
    parts = [part for part in raw.split("/") if part]
    if not parts or any(part in (".", "..") for part in parts):
        return None
    root = Path(settings.data_dir).resolve()
    target = root.joinpath(*parts)
    try:
        target.resolve().relative_to(root)
    except ValueError:
        return None
    return target if target.is_file() else None
def _migrate_v13_source_sha(con: sqlite3.Connection) -> None:
    'v13 → v14：批次补 source_sha256、候选补 peer_batch_id，并回填旧批次。'
    have = {str(row[1]) for row in con.execute("PRAGMA table_info(batches)")}
    if "source_sha256" not in have:
        con.execute("ALTER TABLE batches ADD COLUMN source_sha256 TEXT NOT NULL DEFAULT ''")
    have = {str(row[1]) for row in con.execute("PRAGMA table_info(dedupe_findings)")}
    if "peer_batch_id" not in have:
        con.execute("ALTER TABLE dedupe_findings ADD COLUMN peer_batch_id TEXT NOT NULL DEFAULT ''")
    rows = con.execute(
        "SELECT batch_id, source_backup FROM batches"
        " WHERE COALESCE(source_sha256, '') = ''").fetchall()
    for row in rows:
        path = _source_backup_file(row["source_backup"])
        if path is None:
            continue
        digest = _sha256_of_file(path)
        if digest:
            con.execute("UPDATE batches SET source_sha256 = ? WHERE batch_id = ?",
                        (digest, row["batch_id"]))
def _migrate_v14_evidence_reviews(con: sqlite3.Connection) -> None:
    """v14 → v15：新增原页证据复核表（纯增量，不碰任何既有行）。"""
    for statement in _SCHEMA.strip().split(";"):
        text = statement.strip()
        if "evidence_reviews" in text and text.upper().startswith("CREATE"):
            con.execute(text)
def _migrate_v15_meta_cache(con: sqlite3.Connection) -> None:
    """v15 → v16：批次公共元数据展示快照列 + 工作区全局设置镜像表（纯增量）。"""
    columns = {str(row[1]) for row in con.execute("PRAGMA table_info(batches)")}
    if "meta_cache_json" not in columns:
        con.execute("ALTER TABLE batches ADD COLUMN meta_cache_json TEXT NOT NULL DEFAULT ''")
    for statement in _SCHEMA.strip().split(";"):
        text = statement.strip()
        if "workspace_globals" in text and text.upper().startswith("CREATE"):
            con.execute(text)
def _migrate_v16_parse_jobs(con: sqlite3.Connection) -> None:
    """v16 → v17：新增解析作业状态表与状态索引（纯增量，不碰既有行）。"""
    for statement in _SCHEMA.strip().split(";"):
        text = statement.strip()
        if "parse_jobs" in text and text.upper().startswith("CREATE"):
            con.execute(text)
def _migrate_v2_columns(con: sqlite3.Connection) -> None:
    'v2 → v3：批次补上「原文件名」「公共元数据」「已入库题号」三列，外加一张历史名单表。'
    columns = {str(row["name"]) for row in con.execute("PRAGMA table_info(batches)")}
    if "source_name" not in columns:
        con.execute("ALTER TABLE batches ADD COLUMN source_name TEXT NOT NULL DEFAULT ''")
    if "meta_json" not in columns:
        con.execute("ALTER TABLE batches ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
    if "approved_json" not in columns:
        con.execute("ALTER TABLE batches ADD COLUMN approved_json TEXT NOT NULL DEFAULT '[]'")
def _migrate_v1_rows(con: sqlite3.Connection) -> None:
    """v1 → v2：老池子里的题整体收进一个历史批次 ``B-001``，一条不丢。"""
    if "pending_items_v1" not in _table_names(con):
        return
    rows = con.execute(
        "SELECT id, doc_json, assets_json, origin, created_at, updated_at"
        " FROM pending_items_v1 ORDER BY created_at ASC, id ASC"
    ).fetchall()
    created = rows[0]["created_at"] if rows else questions.now_iso()
    con.execute(
        "INSERT OR REPLACE INTO batches"
        " (batch_id, label, created_at, updated_at, source_backup, total, pending_count, assets_json)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ("B-001", batch_label(created), created, questions.now_iso(), "",
         len(rows), len(rows), "[]"),
    )
    for row in rows:
        con.execute(
            "INSERT OR REPLACE INTO pending_questions"
            " (id, batch_id, doc_json, assets_json, origin, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row["id"], "B-001", row["doc_json"], row["assets_json"],
             row["origin"], row["created_at"], row["updated_at"]),
        )
    con.execute("DROP TABLE pending_items_v1")
def local_now() -> datetime:
    return datetime.now(LOCAL_TZ)
def batch_label(moment: Any) -> str:
    """批次的时间戳：``2026-11-01-星期日-15:30``。"""
    if isinstance(moment, str):
        try:
            moment = datetime.fromisoformat(moment)
        except ValueError:
            moment = local_now()
    return f"{moment:%Y-%m-%d}-{_WEEKDAYS[moment.weekday()]}-{moment:%H:%M}"
def new_pending_id() -> str:
    """签发中转站号段：``p_`` + 十六进制，与主库的 ``q_`` 号段永不相交。"""
    return PENDING_ID_PREFIX + secrets.token_hex(12)
def new_pool_id() -> str:
    """重题池号段（军令 #32 · S4）：``pool_`` 前缀，与 ``p_`` / ``q_`` 都不相交。"""
    return POOL_ID_PREFIX + secrets.token_hex(12)
def new_pool_action_id() -> str:
    """裁决记录号段：``pa_``，一条动作一号，回传单按它对账。"""
    return POOL_ACTION_ID_PREFIX + secrets.token_hex(12)
def next_batch_id(con: sqlite3.Connection) -> str:
    """批次号 ``B-001`` 起递增；删过批次也不回填——号段只增不复用。"""
    numbers = []
    for row in con.execute("SELECT batch_id FROM batches"):
        matched = BATCH_ID_RE.match(str(row["batch_id"] or ""))
        if matched:
            numbers.append(int(matched.group(0)[2:]))
    return "B-%03d" % ((max(numbers) + 1) if numbers else 1)
