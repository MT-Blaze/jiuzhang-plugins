"""中国百强中学（2023 第十届）种子：TOML 名单 → dim_schools 的幂等导入。

数据文件是同目录 seeds/schools_top100.toml（100 所，按省份、不排名，来源与抓取
时间写在 [meta] 段）。本模块只做三件事：

- 读：load() 把 TOML 读成 TopSchool 元组，元数据留在 meta()；
- 判：plan(existing) 对着出厂 / 在库学校判哪些该插、哪些跳过（重名、同校异写、
  同地区简称冲突、认不出地区），并算好 code / region_id / 拼音；
- 写：import_schools(conn) 对现成库做 INSERT OR IGNORE，二次执行 0 新增；
  单测与命令行都走这一条路径。传入建库那批的 batch 指纹（(id, code) 序列）时，
  只要库里还留着其中一条，就认定这批曾经进过库：计划里缺的那些是老师删掉的，
  一律不复活（v25 迁移就靠这个口子，见 migrate_v25）。

口径（与既有写入口逐字一致，不另立一套）：

- code：沿用录题端 _school_id_for_name 的稳定式
  sch_ + sha256("school:"+name)[:11]（同一个名字在哪台机器上都得到同一号）；
  撞号时加 '#' 盐再哈希，绝不覆盖别人的号。
- 拼音：只走 pinyin_store.school_values，与建校、迁移同一套算法，不手写。
- region_id：只走 regions.match_region_id（省+市 文本）；认不出就跳过并记原因。
- 简称：TOML 里给的俗写；空串按 dictionary.create_school 的建校口径用全称占位
  （schema 要求 short_name 非空且同地区唯一），不凭空造一个。同地区简称已被
  占用的行跳过，不覆盖老师定下来的名字。

命令行（在插件 backend 目录、把底座仓放进 PYTHONPATH）：

    python -m bank_engine.school_top100 --db <引擎库路径> [--dry-run]
"""

from __future__ import annotations

import argparse
import hashlib
import sqlite3
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from . import pinyin_store, regions

SEED_PATH = Path(__file__).with_name("seeds") / "schools_top100.toml"
# 直辖市：省名就是市名，region 只写一遍；其余省份即使省名与市名同字（吉林 / 吉林）
# 也必须写「省+市」，与 dim_schools.region 的既有文本口径一致。
MUNICIPALITIES = frozenset({"北京", "上海", "天津", "重庆"})
CODE_PREFIX = "sch_"
NAME_LIMIT = 120
SHORT_LIMIT = 60
# code 撞号时的盐：正常永远用不到（11 位十六进制约 1.7e13 空间），撞了也不覆盖别人。
CODE_SALT_LIMIT = 8

# 同校异写判定：只抹掉末尾的学校类型词与「市」，不碰校名主体。
# 「哈尔滨市第三中学 / 哈尔滨市第三中学校」「东北育才中学 / 东北育才学校」
# 「长春市第十一中学 / 长春市第十一高中」都归到同一个规范形。
_SCHOOL_SUFFIXES = ("高级中学", "中学校", "学校", "中学", "高中", "校")


@dataclass(frozen=True)
class TopSchool:
    """榜单一行：全称、俗写简称、省、市。"""

    name: str
    short_name: str
    province: str
    city: str

    @property
    def region_text(self) -> str:
        """落 dim_schools.region 的文本：直辖市只写省名，其余「省+市」。"""
        if self.province in MUNICIPALITIES and self.city == self.province:
            return self.province
        return self.province + self.city


@dataclass(frozen=True)
class PlannedSchool:
    """一条准备落库的学校：所有列都算好，写库只照抄。"""

    name: str
    short_name: str
    code: str
    region: str
    region_id: int
    initials: str
    pinyin: str
    short_initials: str
    short_pinyin: str

    def insert_row(self) -> tuple[str, str, str, str, int, str, str, str, str]:
        return (
            self.name,
            self.short_name,
            self.code,
            self.region,
            self.region_id,
            self.initials,
            self.pinyin,
            self.short_initials,
            self.short_pinyin,
        )


@dataclass(frozen=True)
class SkippedSchool:
    """一条没落库的榜单学校与原因（回传单要逐条给）。"""

    name: str
    reason: str


@dataclass
class ImportReport:
    """一次导入的结果：插了哪些、跳过哪些。"""

    inserted: tuple[PlannedSchool, ...] = ()
    skipped: tuple[SkippedSchool, ...] = ()
    total: int = 0

    @property
    def inserted_count(self) -> int:
        return len(self.inserted)

    @property
    def skipped_count(self) -> int:
        return len(self.skipped)

    def lines(self) -> list[str]:
        """给命令行 / 测试看的逐条清单。"""
        out = [f"榜单 {self.total} 条：新增 {self.inserted_count}，跳过 {self.skipped_count}"]
        for row in self.inserted:
            out.append(f"  + {row.name}（{row.region}，{row.code}）")
        for row in self.skipped:
            out.append(f"  - {row.name}：{row.reason}")
        return out


def _payload(path: Path = SEED_PATH) -> dict[str, object]:
    with Path(path).open("rb") as handle:
        return tomllib.load(handle)


def meta(path: Path = SEED_PATH) -> dict[str, object]:
    """榜单元数据（来源 URL、抓取时间、条数）；测试与回传单取证用。"""
    found = _payload(path).get("meta")
    if not isinstance(found, dict):
        raise ValueError("schools_top100.toml 缺 [meta] 段")
    return {str(key): value for key, value in found.items()}


def load(path: Path = SEED_PATH) -> tuple[TopSchool, ...]:
    """读榜单：校验必填字段与榜单内重名，返回按文件顺序的元组。"""
    payload = _payload(path)
    raw = payload.get("schools")
    if not isinstance(raw, list) or not raw:
        raise ValueError("schools_top100.toml 缺 schools 数组")
    rows: list[TopSchool] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("schools 里每一行都必须是表")
        name = str(item.get("name") or "").strip()
        short_name = str(item.get("short_name") or "").strip()
        province = str(item.get("province") or "").strip()
        city = str(item.get("city") or "").strip()
        if not name or not province or not city:
            raise ValueError(f"学校缺 name / province / city：{item!r}")
        if name in seen:
            raise ValueError(f"榜单内重名：{name}")
        seen.add(name)
        rows.append(TopSchool(name, short_name, province, city))
    declared = meta(path).get("entries_in_source")
    if isinstance(declared, int) and declared != len(rows):
        raise ValueError(f"entries_in_source={declared} 与实收 {len(rows)} 条不一致")
    return tuple(rows)


def _canonical(name: str) -> str:
    """同校异写用的规范形：去掉末尾学校类型词，再去掉「市」。"""
    text = name.strip()
    for suffix in _SCHOOL_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            text = text[: -len(suffix)]
            break
    return text.replace("市", "")


def code_for(name: str, taken: Iterable[str] = ()) -> str:
    """学校编码：与录题端同一稳定式；撞号加盐重算，不覆盖既有号。"""
    used = set(taken)
    salt = ""
    for _ in range(CODE_SALT_LIMIT):
        digest = hashlib.sha256(("school:" + name + salt).encode("utf-8")).hexdigest()[:11]
        code = CODE_PREFIX + digest
        if code not in used:
            return code
        salt += "#"
    raise ValueError(f"学校编码连续撞号，拒绝覆盖：{name}")


def _existing_sets(
    existing: Iterable[Sequence[object]],
) -> tuple[set[str], dict[str, str], set[tuple[object, str]], set[str]]:
    """把在库行整理成四份索引：全称、规范形、同地区简称、已用 code。"""
    names: set[str] = set()
    canonical: dict[str, str] = {}
    region_short: set[tuple[object, str]] = set()
    codes: set[str] = set()
    for row in existing:
        name = str(row[0] or "").strip()
        short_name = str(row[1] or "").strip()
        region_id = row[2]
        code = str(row[3] or "").strip()
        if name:
            names.add(name)
            canonical.setdefault(_canonical(name), name)
        if short_name:
            region_short.add((region_id, short_name))
        if code:
            codes.add(code)
    return names, canonical, region_short, codes


def plan(
    existing: Iterable[Sequence[object]] = (),
) -> tuple[tuple[PlannedSchool, ...], tuple[SkippedSchool, ...]]:
    """对在库学校（全称 / 简称 / region_id / code 四列）算一次落库计划。

    纯函数：不碰数据库、不提交；import_schools 与建库种子共用它。
    """
    existing = tuple(existing)
    names, canonical, region_short, codes = _existing_sets(existing)
    planned: list[PlannedSchool] = []
    skipped: list[SkippedSchool] = []
    for row in load():
        name = row.name[:NAME_LIMIT]
        if name in names:
            skipped.append(SkippedSchool(row.name, "重名：库里已有同全称的学校"))
            continue
        same = canonical.get(_canonical(name))
        if same is not None:
            skipped.append(SkippedSchool(row.name, f"同校异写：库里已有「{same}」"))
            continue
        region_id = regions.match_region_id(row.region_text)
        if region_id is None:
            skipped.append(SkippedSchool(row.name, "认不出地区：省+市 匹配不到 dim_regions"))
            continue
        short_name = (row.short_name or row.name)[:SHORT_LIMIT]
        if (region_id, short_name) in region_short:
            owner = next(
                (str(item[0]) for item in existing
                 if item[2] == region_id and str(item[1] or "").strip() == short_name),
                "同地区别的学校",
            )
            skipped.append(
                SkippedSchool(row.name, f"简称冲突：「{short_name}」已被{owner}占用")
            )
            continue
        code = code_for(name, codes)
        initials, full, short_initials, short_full = pinyin_store.school_values(
            name, short_name
        )
        planned.append(
            PlannedSchool(
                name=name,
                short_name=short_name,
                code=code,
                region=row.region_text,
                region_id=int(region_id),
                initials=initials,
                pinyin=full,
                short_initials=short_initials,
                short_pinyin=short_full,
            )
        )
        names.add(name)
        canonical[_canonical(name)] = name
        region_short.add((region_id, short_name))
        codes.add(code)
    return tuple(planned), tuple(skipped)


def batch_seen(
    conn: sqlite3.Connection, batch: Sequence[Sequence[object]]
) -> bool:
    """这批学校是否曾经进过这个库：只认 (id, code) 双双对得上的行。

    建库种子把百强批固定接在基线之后（id 连续、code 由名字算出）；老师手建的
    学校即使撞了名字或编号，也基本落不到这个 id 槽位上。删掉几所只少几条证据，
    只要还剩一条，就说明这批曾经导入过。
    """
    pairs = tuple((int(item[0]), str(item[1])) for item in batch)
    if not pairs:
        return False
    placeholders = ",".join("?" * len(pairs))
    found = {
        int(row[0]): str(row[1])
        for row in conn.execute(
            "SELECT id, code FROM dim_schools WHERE id IN (" + placeholders + ")",
            [item[0] for item in pairs],
        )
    }
    return any(found.get(ident) == code for ident, code in pairs)


def _present_codes(
    conn: sqlite3.Connection, planned: Sequence[PlannedSchool]
) -> set[str]:
    """计划里的这些 code，库里已经有的那些。"""
    codes = [row.code for row in planned]
    if not codes:
        return set()
    placeholders = ",".join("?" * len(codes))
    return {
        str(row[0])
        for row in conn.execute(
            "SELECT code FROM dim_schools WHERE code IN (" + placeholders + ")", codes
        )
    }


def import_schools(
    conn: sqlite3.Connection,
    *,
    batch: Sequence[Sequence[object]] = (),
) -> ImportReport:
    """把榜单灌进现成库：INSERT OR IGNORE，二次执行 0 新增。

    batch 是建库种子那批的 (id, code) 指纹（seeding.TOP100_BATCH）。给了它、
    且库里还留着其中任意一条，就说明这批曾经进过这个库：计划里的学校要么还在
    （重名 / 被改名，跳过），要么是老师删掉的（不复活）。没给、或一条都对不上，
    就按老库处理，整批补进来。

    调用方负责提交 / 回滚：命令行提交，--dry-run 回滚，测试自己掌事务。
    """
    existing = tuple(
        conn.execute("SELECT name, short_name, region_id, code FROM dim_schools")
    )
    planned, skipped = plan(existing)
    inserted: list[PlannedSchool] = []
    misses = list(skipped)
    if batch and batch_seen(conn, batch):
        present = _present_codes(conn, planned)
        for row in planned:
            misses.append(
                SkippedSchool(
                    row.name,
                    "同 code 已在库（学校被改名）：不重复插入"
                    if row.code in present
                    else "历史批次已入库、后被删除：不复活",
                )
            )
        return ImportReport((), tuple(misses), len(load()))
    for row in planned:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO dim_schools "
            "(name, short_name, code, region, region_id, "
            "initials, pinyin, short_initials, short_pinyin) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            row.insert_row(),
        )
        if cursor.rowcount == 1:
            inserted.append(row)
        else:
            misses.append(SkippedSchool(row.name, "唯一约束冲突：INSERT OR IGNORE 未落行"))
    return ImportReport(tuple(inserted), tuple(misses), len(load()))


def _count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM dim_schools").fetchone()[0])


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口：打印逐条清单，成功回 0。"""
    parser = argparse.ArgumentParser(description="把中国百强中学种子导进 dim_schools（幂等）")
    parser.add_argument("--db", default="", help="引擎库路径；缺省按 paths.engine_db_path()")
    parser.add_argument("--dry-run", action="store_true", help="只算不落库（结束回滚）")
    args = parser.parse_args(argv)
    from . import paths
    from .seeding import TOP100_BATCH

    db_path = Path(args.db) if args.db else paths.engine_db_path()
    if not db_path.is_file():
        print(f"引擎库不存在：{db_path}", file=sys.stderr)
        return 2
    conn = sqlite3.connect(db_path, timeout=30.0)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        before = _count(conn)
        report = import_schools(conn, batch=TOP100_BATCH)
        if args.dry_run:
            conn.rollback()
        else:
            conn.commit()
        after = _count(conn)
    finally:
        conn.close()
    for line in report.lines():
        print(line)
    print(f"dim_schools：{before} → {after}（{'试运行，未落库' if args.dry_run else '已提交'}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "ImportReport",
    "PlannedSchool",
    "SEED_PATH",
    "SkippedSchool",
    "TopSchool",
    "batch_seen",
    "code_for",
    "import_schools",
    "load",
    "main",
    "meta",
    "plan",
]
