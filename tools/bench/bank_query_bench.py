"""题库筛选查询 / 级联目录 / 题篮 / 翻页 基准（合成临时库，不碰真实 data/）。

用法（插件仓根目录，用底座 .venv 解释器）：
    ../jiuzhang-operator/.venv/Scripts/python.exe tools/bench/bank_query_bench.py --questions 5000 --repeats 30
    ... --json out.json            # 落盘前后对比用的结果摘要
    ... --snapshot                 # 追加全库查重快照（N 小时用）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_ROOT = ROOT / "src" / "org.jiuzhang.bank-engine"
OPERATOR_ROOT = ROOT.parent / "jiuzhang-operator"
for path in (str(PLUGIN_ROOT), str(OPERATOR_ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

from backend.bank_engine import (  # noqa: E402
    builder, compat_api, compat_cache, compat_catalog, compat_doc, compat_ext,
    compat_query, compat_state, compat_store, dict_cache, paths, runtime,
)

TYPES = ("single_choice", "multiple_choice", "fill_blank", "solution", "proof")
GRADES = ("高一", "高二", "高三")
WORDS = ("函数", "数列", "几何", "概率", "方程", "不等式", "向量", "三角")
STAMP = "2026-01-01T00:00:00Z"


def _pct(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, int(round((len(ordered) - 1) * pct)))
    return ordered[index]


def _ms(seconds: float) -> float:
    return round(seconds * 1000.0, 3)


def _digest(payload: object) -> str:
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _result_digest(value: object) -> str:
    if (isinstance(value, tuple) and len(value) == 2
            and isinstance(value[1], int) and isinstance(value[0], list)):
        value = {"total": value[1], "items": value[0]}
    return _digest(value)


def _populate(db_path: Path, count: int) -> dict:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        chapters = [int(r[0]) for r in conn.execute(
            "SELECT c.id FROM dim_textbook_chapters c WHERE c.parent_id IS NOT NULL "
            "ORDER BY c.id LIMIT 100")]
        while len(chapters) < 100:
            chapters.append(chapters[-1])
        point_rows = []
        for j in range(200):
            name = f"{WORDS[j % len(WORDS)]}知识点{j}"
            point_rows.append((1000 + j, name, f"kp_bench_{j:04d}", j, 2, None, "", ""))
        conn.executemany(
            "INSERT INTO dim_knowledge_points (id, name, code, sort_order, subject_id, "
            "parent_id, initials, pinyin) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", point_rows)
        conn.executemany(
            "INSERT INTO chapter_knowledge_map (chapter_id, knowledge_point_id, sort_order) "
            "VALUES (?, ?, ?)",
            [(cid, 1000 + j * 2, 0) for j, cid in enumerate(chapters)]
            + [(cid, 1000 + j * 2 + 1, 1) for j, cid in enumerate(chapters)])
        conn.executemany(
            "INSERT INTO knowledge_module_map (module_id, knowledge_point_id, sort_order) "
            "VALUES (?, ?, ?)",
            [(j % 10 + 1, 1000 + j, j) for j in range(200)])

        exam_ids = list(range(90001, 90021))
        conn.executemany(
            "INSERT INTO exams (id, name, year, region_id, exam_org_id, exam_level_id, "
            "exam_type_id, grade_id, subject_id) VALUES (?, ?, 2026, 1, 1, 2, 3, 10, 2)",
            [(eid, f"合成联考卷{eid - 90000}") for eid in exam_ids])
        conn.executemany(
            "INSERT INTO exam_school_map (exam_id, school_id) VALUES (?, ?)",
            [(eid, (eid - 90001) % 300 + 1) for eid in exam_ids])

        stems, questions, options, answers, solutions = [], [], [], [], []
        qkm, extensions, stem_exams = [], [], []
        for i in range(count):
            sid = f"s_b{i:010d}"
            qid = f"q_b{i:010d}"
            fmt = (i // 4) % 5 + 1
            difficulty = (i // 20) % 5 + 1
            word = WORDS[i % len(WORDS)]
            stem_text = f"已知{word} $f(x)=x^{{{i % 7 + 1}}}$，求第 {i} 题的单调区间与最值。"
            module_id = (i // 3) % 10 + 1
            stems.append((sid, 2, stem_text, fmt, module_id, STAMP, STAMP))
            questions.append((qid, sid, 1, f"（{i % 3 + 1}）请解答。", difficulty, 2, 0,
                              STAMP, STAMP))
            if fmt in (1, 2):
                for k, label in enumerate("ABCD"):
                    options.append((sid, label, f"选项{label} $x={k}$",
                                    1 if k == 0 else 0, k))
            answers.append((qid, "choice" if fmt in (1, 2) else "text",
                            "A" if fmt in (1, 2) else f"$x={i % 7 + 1}$", 1, 0))
            solutions.append((qid, None if i % 4 else f"解法{i % 3 + 1}",
                              f"由{word}性质可得答案（第 {i} 题）。", 1, 0))
            if i % 3 == 0:
                solutions.append((qid, "解法二", f"另解：利用{word}定义。", 0, 1))
            pid = 1000 + i % 200
            qkm.append((qid, pid))
            if i % 7 == 0:
                qkm.append((qid, 1000 + (i + 1) % 200))
            grade = GRADES[i % 3]
            extensions.append((qid, compat_ext.EXT_GRADE_KEY, "grade", "str", grade))
            if i % 2 == 0:
                extensions.append((qid, compat_ext.EXT_TAGS_KEY, "tags.0", "str",
                                   f"{word}标签"))
            if i % 10 == 0:
                extensions.append((qid, compat_ext.EXT_MIGRATION_KEY, "flags.0", "str",
                                   "answer_absent"))
            stem_exams.append((sid, exam_ids[i % len(exam_ids)], str(i % 60 + 1)))

        conn.executemany(
            "INSERT INTO stems (id, subject_id, stem, format_id, module_id, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)", stems)
        conn.executemany(
            "INSERT INTO questions (id, stem_id, ordinal, prompt, difficulty_id, "
            "quality_id, usage_count, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", questions)
        conn.executemany(
            "INSERT INTO stem_options (stem_id, option_label, content, "
            "is_correct, sort_order) VALUES (?, ?, ?, ?, ?)", options)
        conn.executemany(
            "INSERT INTO question_answers (question_id, answer_kind, answer_content, "
            "is_primary, sort_order) VALUES (?, ?, ?, ?, ?)", answers)
        conn.executemany(
            "INSERT INTO question_solutions (question_id, title, content, is_primary, "
            "sort_order) VALUES (?, ?, ?, ?, ?)", solutions)
        conn.executemany(
            "INSERT INTO question_knowledge_map (question_id, knowledge_point_id) "
            "VALUES (?, ?)", qkm)
        conn.executemany(
            "INSERT INTO question_extensions (question_id, namespace, ext_key, "
            "ext_type, ext_value) VALUES (?, ?, ?, ?, ?)", extensions)
        conn.executemany(
            "INSERT INTO stem_exams (stem_id, exam_id, question_no) VALUES (?, ?, ?)",
            stem_exams)
        conn.commit()
    finally:
        conn.close()
    chapter_id = chapters[0]
    point_code = f"kp_bench_{1000 % 200:04d}"
    return {"chapter_id": chapter_id, "point_code": point_code,
            "options": len(options), "solutions": len(solutions)}


def _timed(call, repeats: int) -> tuple[list[float], object]:
    samples: list[float] = []
    result = None
    for _ in range(repeats):
        started = time.perf_counter()
        result = call()
        samples.append(time.perf_counter() - started)
    return samples, result


def _timed_pair(call, repeats: int) -> tuple[list[float], str]:
    samples, result = _timed(call, repeats)
    return samples, _digest(result)


def _summarize(samples: list[float]) -> dict:
    return {
        "p50_ms": _ms(statistics.median(samples)),
        "p95_ms": _ms(_pct(samples, 0.95)),
        "min_ms": _ms(min(samples)),
        "max_ms": _ms(max(samples)),
        "n": len(samples),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--questions", type=int, default=5000)
    parser.add_argument("--repeats", type=int, default=20)
    parser.add_argument("--cold-repeats", type=int, default=3)
    parser.add_argument("--json", default="")
    parser.add_argument("--snapshot", action="store_true")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    tmp = tempfile.TemporaryDirectory(prefix="bank-bench-")
    base = Path(tmp.name)
    runtime.configure(
        plugin_dir=PLUGIN_ROOT, workspace_data_dir=base,
        workspace_id="bench", root_data_dir=base,
    )
    db_path = paths.engine_db_path()
    basket_path = base / "basket.toml"
    build_started = time.perf_counter()
    builder.build_engine(db_path=db_path)
    build_ms = _ms(time.perf_counter() - build_started)
    info = _populate(db_path, args.questions)
    if basket_path.exists():
        basket_path.unlink()

    from fastapi import HTTPException  # noqa: F401 - routes import 需要
    from backend import compat_routes

    filters = dict(
        grade="高一", difficulty="L3", question_type="single_choice",
        search="单调 最值", rules="stem~include~已知\nanswer~exclude~不存在",
        page=1, page_size=20,
    )
    results: dict[str, dict] = {}

    def reset_caches() -> None:
        compat_cache.invalidate()
        dict_cache.invalidate()

    def measure(name: str, call, extra_fn=None) -> object:
        cold_samples: list[float] = []
        result = None
        for _ in range(max(1, args.cold_repeats)):
            reset_caches()
            started = time.perf_counter()
            result = call()
            cold_samples.append(time.perf_counter() - started)
        digest = _result_digest(result)
        samples, _ = _timed(call, args.repeats)
        item = {"timing": _summarize(samples),
                "cold_ms": _ms(statistics.median(cold_samples)),
                "cold_min_ms": _ms(min(cold_samples)),
                "cold_samples_ms": [_ms(item) for item in cold_samples],
                "digest": digest}
        if extra_fn is not None:
            item.update(extra_fn(result))
        results[name] = item
        return result

    # 1) 复杂筛选（grade + difficulty + type + 多词 + 规则）
    measure(
        "complex_filter",
        lambda: compat_api.list_questions(**filters),
        lambda r: {"total": r[1], "returned": len(r[0])},
    )
    # 2) 教材章节级联筛选 / 模块筛选 / #题号筛选
    for name, extra_filters in (
        ("chapter_filter", dict(chapter=str(info["chapter_id"]), page=1, page_size=20)),
        ("module_filter", dict(module_id=3, difficulty="L3", page=1, page_size=20)),
        ("hash_number_search", dict(search="#1", page=1, page_size=20)),
    ):
        measure(
            name,
            lambda f=extra_filters: compat_api.list_questions(**f),
            lambda r: {"total": r[1], "returned": len(r[0])},
        )
    # 3) 级联目录
    measure(
        "paper_catalog",
        compat_catalog.paper_catalog,
        lambda r: {"textbooks": len(r["textbooks"]), "chapters": len(r["chapters"]),
                   "knowledge": len(r["knowledge"])},
    )
    # 4) 翻页：固定难度 + 第 5 页
    page_filters = dict(difficulty="L2", page=5, page_size=20)
    measure(
        "pagination_page5",
        lambda: compat_api.list_questions(**page_filters),
        lambda r: {"total": r[1], "returned": len(r[0])},
    )
    # 5) 单题详情 / 批量详情
    qid0 = f"q_b{0:010d}"
    measure("get_question", lambda: compat_api.get_question(qid0),
            lambda r: {"id": qid0})
    batch_ids = [f"q_b{i:010d}" for i in range(0, 40, 2)]
    measure("get_many_20", lambda: compat_api.get_many(batch_ids),
            lambda r: {"returned": len(r)})

    # 6) 题篮添加：冷 = 清缓存后第一题；热 = 后续每题（每轮 20 题后清空）
    basket_ids = [f"q_b{(i * 37) % args.questions:010d}" for i in range(20)]
    add_cold_samples: list[float] = []
    for _ in range(max(1, args.cold_repeats)):
        compat_state.clear()
        reset_caches()
        started = time.perf_counter()
        compat_routes.add_basket_item(
            {"question_id": basket_ids[0], "plugin_id": "org.jiuzhang.bank-engine"})
        add_cold_samples.append(time.perf_counter() - started)
    add_cold = statistics.median(add_cold_samples)
    add_samples: list[float] = []
    add_total = 1
    for _ in range(max(3, args.repeats // 4)):
        compat_state.clear()
        for qid in basket_ids:
            started = time.perf_counter()
            payload = compat_routes.add_basket_item(
                {"question_id": qid, "plugin_id": "org.jiuzhang.bank-engine"})
            add_samples.append(time.perf_counter() - started)
            add_total = payload["total"]
    add_digest = _digest([i["question_id"] for i in compat_state.list_items()])
    results["basket_add_each"] = {
        "timing": _summarize(add_samples), "cold_ms": _ms(add_cold),
        "cold_min_ms": _ms(min(add_cold_samples)),
        "cold_samples_ms": [_ms(item) for item in add_cold_samples],
        "digest": add_digest, "last_total": add_total,
        "items_per_round": len(basket_ids),
    }

    # 7) 题篮读取（含展开全文）
    compat_state.clear()
    for qid in basket_ids[:10]:
        compat_routes.add_basket_item({"question_id": qid, "plugin_id": "org.jiuzhang.bank-engine"})
    measure("basket_read_expand", lambda: compat_routes.read_basket(expand=True),
            lambda r: {"total": r["total"]})

    if args.snapshot:
        measure(
            "bank_rows_snapshot",
            compat_api.bank_rows_snapshot,
            lambda r: {"rows": len(r)},
        )

    summary = {
        "python": platform.python_version(),
        "questions": args.questions,
        "build_ms": build_ms,
        "seed_rows": info,
        "results": results,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.json:
        Path(args.json).write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    if not args.keep:
        tmp.cleanup()
    else:
        print("kept:", tmp.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
