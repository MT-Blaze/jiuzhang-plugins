"""录题链路本地基准（合成题/合成 PDF/Mock 模型，不联网、不碰生产 data/）。

覆盖用户点名的录题主链路各段：
  intake       入队分拣 / 文本切题
  math_wrap    公式包覆
  tables       表格转换
  solutions    答案解析（速查表/逐题块）+ 回填计划
  backfill     AI 整卷回填分块与校验（Mock 模型，外部等待单列）
  meta         AI 知识元数据本地候选/预填
  dedupe       查重扫描（候选初查纯函数）
  evidence     证据复核本地规则
  mineru       MinerU 结果解析 + 校验 + 配图裁剪（合成结果包）
  pdf          原卷渲染 / 文本层体检 / 整卷判定（真实 pypdfium2 子进程）
  blacklist    图片黑名单匹配（合成图）
  db           SQLite 连接与批量落池（临时库）

用法：
  python tools/bench/editor_ingest_bench.py                # 全量
  python tools/bench/editor_ingest_bench.py --only pdf,backfill
  python tools/bench/editor_ingest_bench.py --json out.json

口径：每项报冷（首次）/热（重复）P50/P95；含子进程或 Mock 的明确标注；
外部等待（Mock 模型延迟、子进程启动）单列，不与本地算法时间混算。
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import editor_bench_util as util  # noqa: E402


def _record(name: str, payload: dict) -> dict:
    """把 measure 结果里的 result 摘掉（可能很大），只留纯数据摘要。"""
    out = {key: value for key, value in payload.items() if key != "result"}
    out["scenario"] = name
    return out


# ------------------------------------------------------------------ 场景


def bench_intake() -> list[dict]:
    util.reset_temp_data()
    intake_text = util.backend("ingest.intake.text")
    text = util.synthetic_exam_text(27)
    docs, notes = intake_text.build_documents(text)
    classify_rounds = util.measure(
        lambda: [intake_text.classify(name) for name in (
            "卷.pdf", "卷.docx", "卷.tex", "卷.md", "卷.zip", "图.png")],
        repeat=20, warmup=5, label="classify")
    build_rounds = util.measure(
        lambda: intake_text.build_documents(text), repeat=10, warmup=2,
        label="build_documents")
    # 冷口径：只跑一次单笔（含首次 import/缓存初始化）
    return [
        {**_record("intake.build_documents", build_rounds),
         "input": {"chars": len(text), "questions": len(docs)}, "cold_note": "首跑即预热"},
        _record("intake.classify", classify_rounds),
    ]


def bench_math_wrap() -> list[dict]:
    math_wrap = util.backend("ingest.intake.math_wrap")
    docs, _ = util.backend("ingest.intake.text").build_documents(util.synthetic_exam_text(27))
    def run():
        out = []
        for doc in docs:
            math_wrap.apply_document(doc)
            out.append(doc)
        return out
    rounds = util.measure(run, repeat=10, warmup=2, label="apply_document x27")
    return [{**_record("math_wrap.apply_document", rounds),
             "input": {"documents": len(docs)}}]


def bench_tables() -> list[dict]:
    tables = util.backend("ingest.intake.tables")
    html = "".join(
        "<table><tr><td>题号</td><td>%d</td><td>%d</td></tr>"
        "<tr><td>答案</td><td>A</td><td>B</td></tr></table>\n" % (i, i + 1)
        for i in range(1, 21))
    md = "".join(
        "| 题号 | %d | %d |\n| --- | --- | --- |\n| 答案 | A | B |\n\n" % (i, i + 1)
        for i in range(1, 21))
    payload = "前言\n" + html + "\n中间\n" + md + "结束"
    rounds = util.measure(lambda: tables.convert_tables(payload),
                          repeat=10, warmup=2, label="convert_tables x40")
    out = tables.convert_tables(payload)
    return [{**_record("tables.convert_tables", rounds),
             "input": {"tables": 40, "chars": len(payload)},
             "check": {"tabular_blocks": out.count("tabular")}}]


def bench_solutions() -> list[dict]:
    solutions = util.backend("ingest.intake.solutions")
    answer_join = util.backend("ingest.answer_join")
    answer_text = util.synthetic_answer_text(27)
    entries = solutions.parse(answer_text, detailed=True)
    items = []
    for no in range(1, 28):
        kind = "single_choice" if no <= 8 else ("fill_blank" if no <= 24 else "solution")
        document = {"stem": "题干 %d" % no, "type": kind,
                    "source": {"question_no": str(no)}}
        if kind == "single_choice":
            document["options"] = [{"key": key, "content": key.lower()} for key in "ABCD"]
        items.append({"id": "p%d" % no, "page_no": 1, "assets": [], "question": document})
    records = [{"no": no, "answer": getattr(entry, "answer", ""),
                "solution": getattr(entry, "solution", "")}
               for no, entry in entries.items()]
    parse_rounds = util.measure(lambda: solutions.parse(answer_text, detailed=True),
                                repeat=10, warmup=2, label="solutions.parse")

    def join_run():
        local_items = [dict(item, question=json.loads(json.dumps(item["question"])))
                       for item in items]
        warns: list[str] = []
        plan = answer_join.plan(local_items, records, warns)
        answer_join.apply(local_items, plan, warns)
        return plan

    join_rounds = util.measure(join_run, repeat=10, warmup=2, label="answer_join.plan+apply")
    plan = join_run()
    return [
        {**_record("solutions.parse", parse_rounds),
         "input": {"chars": len(answer_text), "entries": len(entries)}},
        {**_record("answer_join.plan_apply", join_rounds),
         "input": {"items": len(items), "records": len(records)},
         "check": {"writes": len(plan.get("writes") or []),
                   "rejected": len(plan.get("rejected") or [])}},
    ]


def _long_markdown(count: int) -> tuple[str, dict[int, dict]]:
    paper = ["# 测试中学 2026 年秋季学期期中考试", "# 数学",
             "## 一、选择题：本题共 %d 小题" % min(count, 10)]
    answer = ["# 参考答案与解析", "## 一、选择题"]
    records: dict[int, dict] = {}
    for number in range(1, count + 1):
        stem = "第 %d 题：已知集合 A={1,2}，B={2,3}，求 A 与 B 的交集。" % number
        opts = ["A.1", "B.2", "C.3", "D.4"]
        if number == min(count, 10) + 1:
            paper.append("## 二、填空题：本题共 16 小题")
            paper.append("")
        paper.append("%d. %s（ ）" % (number, stem))
        paper.append(" ".join(opts))
        paper.append("")
        answer.append("%d. 【答案】B" % number)
        answer.append("【解析】由交集定义可得 %s。" % stem)
        answer.append("")
        records[number] = {
            "question_no": number, "type": "single_choice", "stem": stem,
            "options": [{"key": "A", "content": "1"}, {"key": "B", "content": "2"},
                        {"key": "C", "content": "3"}, {"key": "D", "content": "4"}],
            "answer": "B", "answer_keys": ["B"],
            "solution": "由交集定义可得 %s。" % stem,
            "difficulty": "L2", "module_code": "set_logic",
        }
    return "\n".join(paper + answer), records


async def _run_backfill_async() -> dict:
    util.reset_temp_data()
    ai_backfill = util.backend("ingest.recognize.ai_backfill")
    ai_chunk = util.backend("ingest.recognize.ai_backfill_chunk")
    catalog = {
        "modules": [{"code": "set_logic", "name": "集合与常用逻辑用语"},
                    {"code": "function_derivative", "name": "函数与导数"}],
        "knowledge_points": [
            {"id": "kp_1", "code": "kp_1", "name": "集合的交并补运算",
             "module_codes": ["set_logic"]}],
        "difficulties": [{"code": "L%d" % i, "name": "档%d" % i, "description": "",
                          "ai_prompt": ""} for i in range(1, 6)],
    }
    markdown, records = _long_markdown(33)
    ext_calls: list[float] = []

    async def fake_call(binding, system, user, spot, semaphore):
        ext_calls.append(0.0)
        if spot.startswith("知识点"):
            payload = json.loads(user.split("\n", 1)[1])
            rows = []
            for item in payload.get("questions") or []:
                cands = item.get("knowledge_candidates") or []
                rows.append({"question_no": item.get("question_no"),
                             "knowledge_points": [cands[0]["id"]] if cands else []})
            return {"content": json.dumps({"questions": rows}, ensure_ascii=False),
                    "finish_reason": "stop",
                    "usage": {"prompt_tokens": 200, "completion_tokens": 50},
                    "cache": {"hit_tokens": 40, "miss_tokens": 160}, "model": "mock"}
        import re
        match = re.search(r"本次只输出以下题号.*?：([0-9、]+)。", user)
        wanted = ([int(token) for token in match.group(1).split("、")]
                  if match else sorted(records))
        return {"content": json.dumps({"questions": [records[n] for n in wanted]},
                                      ensure_ascii=False),
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 1000, "completion_tokens": 2000},
                "cache": {"hit_tokens": 200, "miss_tokens": 800}, "model": "mock"}

    binding = SimpleNamespace(api_key="k", base_url="https://ai.test/v1",
                              model="mock-model", name="Mock", reasoning_effort="",
                              task="solve", is_configured=True)
    route: dict = {}

    async def run_extract() -> dict:
        with mock.patch.object(ai_backfill, "_resolve_binding", return_value=binding), \
                mock.patch.object(ai_backfill, "_call_model", side_effect=fake_call):
            return await ai_backfill.extract(
                markdown, expected_numbers=list(range(1, 34)),
                route=route, label="B-BENCH", catalog=catalog)

    # 冷：一次真实提取（含 5 块 + 知识点调用，全部本地 Mock 即时返回）
    start = time.perf_counter()
    result = await run_extract()
    cold_ms = (time.perf_counter() - start) * 1000.0
    # 热：重复提取（模块缓存/编译后）
    samples = []
    for _ in range(4):
        start = time.perf_counter()
        await run_extract()
        samples.append((time.perf_counter() - start) * 1000.0)

    def pure_chunks() -> dict:
        md, info = ai_chunk.normalize_markdown(markdown)
        paper, answer = ai_chunk.split_paper_answer(md)
        nums = ai_chunk.expected_range(list(range(1, 34)), paper, answer)
        ranges = ai_chunk.build_ranges(nums, 8)
        snippets = [ai_chunk.chunk_snippet(paper, answer, group, md) for group in ranges]
        return {"ranges": len(ranges), "chars": sum(len(s) for s in snippets)}

    pure = util.measure(pure_chunks, repeat=10, warmup=2, label="chunk/normalize")
    return {
        "scenario": "ai_backfill.extract",
        "input": {"markdown_chars": len(markdown), "questions": 33, "chunks": result["chunks"]},
        "cold_ms": round(cold_ms, 3),
        "warm": {"p50_ms": round(util.pct(samples, 0.5), 3),
                 "p95_ms": round(util.pct(samples, 0.95), 3), "n": len(samples)},
        "external_wait": {
            "model_calls": len(ext_calls),
            "note": "Mock 模型立即返回；真实云端等待单列、不计入以上本地时间",
        },
        "check": {"accepted": len(result["records"]), "rejected": len(result["rejected"]),
                  "knowledge_filled": result["knowledge_filled"]},
        "pure_chunk": _record("ai_backfill.chunk_pure", pure),
    }


def bench_backfill() -> list[dict]:
    return [asyncio.run(_run_backfill_async())]


def bench_meta() -> list[dict]:
    autofill = util.backend("pending.meta.autofill")
    rules = util.backend("pending.meta.rules")
    catalog = util.backend("ai.recognition.catalog")
    meta_catalog = util.backend("pending.meta.catalog") if False else None  # noqa: F841
    names = [
        "2026年秋季学期高一年级期中考试数学试卷.pdf",
        "2025-2026学年第一学期高二10月月考数学试题.docx",
        "2024年高考全国甲卷理科数学真题.pdf",
        "哈三中2026届高三第一次模拟考试数学.pdf",
    ]
    dict_names = {"schools": ["哈尔滨市第三中学校", "哈尔滨师范大学附属中学"],
                  "exam_types": ["期中考试", "月考", "模拟考试", "高考"]}
    parse_rounds = util.measure(
        lambda: [autofill.parse_source_name(name, dict_names=dict_names)
                 for name in names], repeat=20, warmup=5, label="parse_source_name x4")
    points = [{"id": "kp_%d" % index, "code": "kp_%d" % index,
               "name": name, "module_codes": ["set_logic"]}
              for index, name in enumerate(
                  ["集合的交并补运算", "充分条件与必要条件", "函数单调性", "数列通项",
                   "导数与不等式", "平面向量数量积"], start=1)]
    haystack = ("已知集合 $A=\\{x|x^2-3x+2<0\\}$，集合 $B=\\{x|\\log_2 x>0\\}$，"
                "则 $A\\cap B=$，并判断充分条件与必要条件。" * 4)
    select_rounds = util.measure(
        lambda: catalog.select_knowledge(haystack, points, 8),
        repeat=30, warmup=5, label="select_knowledge x6")
    payload = {"school_ids": [], "year": 2026, "grade": "高一", "exam_type": "期中考试",
               "subject": "数学"}
    norm_rounds = util.measure(
        lambda: rules.normalize_batch_meta(payload, {}),
        repeat=30, warmup=5, label="normalize_batch_meta")
    parsed = autofill.parse_source_name(names[0], dict_names=dict_names)
    parsed_fields = parsed.get("fields") if isinstance(parsed, dict) else {}
    picked = catalog.select_knowledge(haystack, points, 8)
    return [
        {**_record("meta.parse_source_name", parse_rounds),
         "check": {"year": (parsed_fields.get("year") or {}).get("value"),
                   "exam_type": (parsed_fields.get("exam_type") or {}).get("value")}},
        {**_record("meta.select_knowledge", select_rounds),
         "input": {"knowledge_points": len(points)}, "check": {"picked": len(picked)}},
        {**_record("meta.normalize_batch_meta", norm_rounds)},
    ]


def _doc_for_dedupe(stem: str, answer: str = "A") -> dict:
    return {
        "type": "single_choice",
        "stem_key": "s_" + str(abs(hash(stem)) % 10**12),
        "prompt": "",
        "stem": stem,
        "difficulty": "L2",
        "options": [{"key": "A", "content": "$2$"}, {"key": "B", "content": "$4$"},
                    {"key": "C", "content": "$8$"}, {"key": "D", "content": "$16$"}],
        "answer": {"kind": "choice", "choice_keys": [answer], "final": answer},
    }


def bench_dedupe() -> list[dict]:
    engine = util.backend("pending.dedupe.engine")
    groups = util.backend("pending.dedupe.groups")
    wire = util.backend("ai.platform.center")  # noqa: F841 - 只为确认包可导
    from jzo_plugin_sdk import wire as sdk_wire

    pool_rows = []
    for index in range(1, 13):
        stem = ("第 %d 题：已知向量 $\\vec{a}=(1,2)$，$\\vec{b}=(x,4)$，若 "
                "$\\vec{a}\\parallel\\vec{b}$，则 $x=$（　　）。" % index)
        pool_rows.append({
            "id": "p_%03d" % index,
            "doc_json": sdk_wire.dumps(_doc_for_dedupe(stem), ensure_ascii=False),
            "assets_json": "[]", "seq": index,
        })
    main_rows = []
    for index in range(1, 61):
        if index in (10, 50):
            stem = ("第 %d 题：已知向量 $\\vec{a}=(1,2)$，$\\vec{b}=(x,4)$，若 "
                    "$\\vec{a}\\parallel\\vec{b}$，则 $x=$（　　）。" % index)
        elif index in (20, 40):
            stem = ("某工厂第三季度产值为 $a$ 万元，第四季度比第三季度增长 $10\\%$，"
                    "则第四季度产值为（　　）。")
        else:
            stem = ("第 %d 题：已知集合 $A=\\{x|x^2-3x+2<0\\}$，$B=\\{x|\\log_2 x>0\\}$，"
                    "则 $A\\cap B=$（　　）。" % index)
        main_rows.append({
            "id": "q_%04d" % index, "type": "single_choice", "stem": stem,
            "options": sdk_wire.dumps([{"key": "A", "content": "$2$"},
                                       {"key": "B", "content": "$4$"},
                                       {"key": "C", "content": "$8$"},
                                       {"key": "D", "content": "$16$"}],
                                      ensure_ascii=False),
            "extensions": "[]", "answer": "A",
        })
    compare_mod = util.backend("pending.dedupe.compare")
    clear = getattr(compare_mod, "clear_dedupe_caches", None)
    if callable(clear):
        clear()
    start = time.perf_counter()
    cold_found = engine.collect_candidates(pool_rows, main_rows)
    cold_ms = (time.perf_counter() - start) * 1000.0
    rounds = util.measure(lambda: engine.collect_candidates(pool_rows, main_rows),
                          repeat=5, warmup=1, label="collect_candidates 12x60")
    if callable(clear):
        clear()
    start = time.perf_counter()
    groups.group_duplicates(pool_rows, main_rows)
    group_cold_ms = (time.perf_counter() - start) * 1000.0
    group_rounds = util.measure(lambda: groups.group_duplicates(pool_rows, main_rows),
                                repeat=5, warmup=1, label="group_duplicates 12x60")
    return [
        {**_record("dedupe.collect_candidates", rounds),
         "cold_ms": round(cold_ms, 3),
         "input": {"pool": len(pool_rows), "main": len(main_rows)},
         "check": {"candidates": len(cold_found["candidates"]),
                   "compared": cold_found["compared"],
                   "truncated": cold_found["truncated"]}},
        {**_record("dedupe.group_duplicates", group_rounds),
         "cold_ms": round(group_cold_ms, 3),
         "input": {"pool": len(pool_rows), "main": len(main_rows)}},
    ]


def bench_evidence() -> list[dict]:
    findings = util.backend("ingest.evidence.findings")
    formula = util.backend("ingest.evidence.formula_rules")
    items = []
    for number in range(1, 41):
        document = {
            "type": "single_choice", "stem_key": "s_%d" % number, "prompt": "",
            "stem": ("第 %d 题：已知 $\\frac{1}{2}$ 与 $\\dfrac{}{2}$、$\\frac{1}$ 及 "
                     "$\\left( x$ 求值。" % number),
            "difficulty": "L2",
            "options": [{"key": "A", "content": "1"}, {"key": "B", "content": ""},
                        {"key": "C", "content": "3"}, {"key": "D", "content": ""}],
            "answer": {"kind": "choice", "choice_keys": ["E"], "final": "E"},
            "solution": "解析 $\\frac{1}{2}$ 与 $\\left( x$。",
            "source": {"question_no": str(number)},
        }
        items.append({"id": "p_%d" % number, "page_no": (number // 10) + 1,
                      "question": document})
    route = {"failures": [{"page_no": 3, "step": "自动切题", "code": "guard_chain",
                           "reason": "题号回跳，已跳过"}],
             "missing_question_nos": [], "mineru_pages_rejected": []}
    found = findings.detect_batch(items, route)
    rounds = util.measure(lambda: findings.detect_batch(items, route),
                          repeat=10, warmup=2, label="detect_batch x40")
    text = r"$\frac{1}{}$、$\dfrac{}{2}$、$\frac{1}$、$\left( x$ " * 20
    f_rounds = util.measure(lambda: (formula.fraction_problems(text),
                                     formula.unbalanced_math(text)),
                            repeat=20, warmup=5, label="formula_rules")
    kinds = sorted({row["kind"] for row in found})
    return [
        {**_record("evidence.detect_batch", rounds),
         "input": {"items": len(items)}, "check": {"findings": len(found), "kinds": kinds}},
        {**_record("evidence.formula_rules", f_rounds),
         "input": {"chars": len(text)}},
    ]


def bench_mineru() -> list[dict]:
    util.reset_temp_data()
    mineru_whole = util.backend("ingest.recognize.mineru_whole")
    chunks = util.backend("ingest.recognize.ai_backfill_chunk")
    whole_anchor = util.backend("ingest.recognize.whole_anchor")
    split_mod = util.backend("ingest.recognize.mineru_split")
    blocks = util.backend("ingest.recognize.mineru_blocks")
    figures = util.backend("ingest.recognize.mineru_figures")
    figures_ai = util.backend("ai.recognition.figures")

    markdown = util.synthetic_mineru_markdown(20)
    split_rounds = util.measure(
        lambda: split_mod.split_with_tail_kinds(markdown), repeat=10, warmup=2,
        label="split_with_tail_kinds")
    blocks_out, tail = split_mod.split_with_tail_kinds(markdown)

    page_png = util.synthetic_png_bytes(1000, 1400, dark=True)
    figure_png = util.synthetic_png_bytes(240, 180, dark=True)
    package = {"images/fig_%d.jpg" % no: figure_png for no in range(13, 21)}
    layout = [{"page_idx": 0, "bbox": [0.1, 0.1, 0.4, 0.3], "type": "image",
               "img_path": "images/fig_%d.jpg" % no} for no in range(13, 21)]
    anchors = {number: "锚点%d" % number for number in range(1, 21)}

    def parse_run():
        docs = []
        imgs = 0
        for number, body, kind in blocks_out:
            doc, option_refs, stem_refs = whole_anchor.document_of_with_images(
                body, number, kind, include_stem=True)
            attach = whole_anchor.attach_stem_images(
                doc, stem_refs, package, layout=layout, page_no=1,
                pages=[page_png]) if stem_refs else []
            assets = whole_anchor.attach_option_images(doc, option_refs, package)
            sol_assets = whole_anchor.attach_solution_images(doc, package)
            imgs += len(attach) + len(assets) + len(sol_assets)
            docs.append(doc)
        repaired, notes = mineru_whole.repair_with_kinds(
            [(number, body, kind) for number, body, kind in blocks_out],
            list(range(1, 21)), anchors)
        return {"docs": len(docs), "images": imgs, "repaired": len(repaired)}

    parse_rounds = util.measure(parse_run, repeat=5, warmup=1, label="parse+validate+crop x20")
    crop_rounds = util.measure(
        lambda: [figures_ai._crop_png(
            __import__("PIL.Image", fromlist=["Image"]).open(io.BytesIO(page_png)),
            (300, 300, 600, 700)) for _ in range(8)],
        repeat=3, warmup=1, label="crop figure x8")
    layout_payload = {"pdf_info": [{"page_idx": 0, "para_blocks": [
        {"type": "text", "bbox": [100, 100, 900, 200], "lines": [{"spans": [
            {"type": "text", "content": "1. 已知集合 $A=\\{1,2\\}$，求交集。"}]}]},
        {"type": "image", "bbox": [100, 300, 400, 500],
         "image_body": {"lines": [{"spans": [{"type": "image", "image_path": "images/fig_1.jpg"}]}]}},
    ]}]}
    inspect_rounds = util.measure(
        lambda: (blocks.inspect_layout(layout_payload), figures.figure_slots(layout_payload)),
        repeat=20, warmup=5, label="mineru_blocks+figures")
    norm_rounds = util.measure(
        lambda: chunks.normalize_markdown(markdown), repeat=10, warmup=2,
        label="normalize_markdown")
    return [
        {**_record("mineru.split_with_tail_kinds", split_rounds),
         "input": {"markdown_chars": len(markdown)}, "check": {"blocks": len(blocks_out)}},
        {**_record("mineru.parse_validate_crop", parse_rounds),
         "input": {"blocks": len(blocks_out), "package_images": len(package)},
         "check": parse_run()},
        {**_record("mineru.crop_figure", crop_rounds), "input": {"crops": 8}},
        {**_record("mineru.layout_inspect", inspect_rounds)},
        {**_record("mineru.normalize_markdown", norm_rounds)},
    ]


def bench_pdf() -> list[dict]:
    util.reset_temp_data()
    render = util.backend("ingest.render.service")
    min_whole = util.backend("ingest.recognize.mineru_whole")
    text_pdf = util.synthetic_text_pdf(3)  # 3 页、每页 30 行文本
    image_pdf = util.synthetic_image_pdf(3)  # 3 页、无文本层
    rows: list[dict] = []

    # --- 冷路径：每步都是真实 pypdfium2 子进程
    def cold_build(pdf_bytes: bytes) -> dict:
        start = time.perf_counter()
        entries, doc_pages, warnings = render.build_pages("样卷.pdf", "pdf", pdf_bytes,
                                                          "", [], None)
        render_ms = (time.perf_counter() - start) * 1000.0
        start = time.perf_counter()
        health = render.pdf_text_health(pdf_bytes)
        health_ms = (time.perf_counter() - start) * 1000.0
        start = time.perf_counter()
        decision = min_whole.decide_pdf("样卷.pdf", pdf_bytes)
        decide_ms = (time.perf_counter() - start) * 1000.0
        return {"render_ms": round(render_ms, 3), "health_ms": round(health_ms, 3),
                "decide_ms": round(decide_ms, 3), "pages": len(entries),
                "health": health, "decision": {k: decision.get(k) for k in (
                    "ok", "pages", "bytes", "chunked", "normalized_ocr")},
                "warnings": warnings}

    # --- 热路径：同进程重复调用（当前实现每次仍起子进程；优化后应命中缓存）
    def warm_build(pdf_bytes: bytes) -> tuple[float, float, float]:
        start = time.perf_counter()
        render.build_pages("样卷.pdf", "pdf", pdf_bytes, "", [], None)
        r = (time.perf_counter() - start) * 1000.0
        start = time.perf_counter()
        render.pdf_text_health(pdf_bytes)
        h = (time.perf_counter() - start) * 1000.0
        start = time.perf_counter()
        min_whole.decide_pdf("样卷.pdf", pdf_bytes)
        d = (time.perf_counter() - start) * 1000.0
        return r, h, d

    for label, data in (("text_pdf", text_pdf), ("image_pdf", image_pdf)):
        util.reset_temp_data()
        cold = cold_build(data)
        warm_samples = []
        for _ in range(2):
            warm_samples.append(warm_build(data))
        rows.append({
            "scenario": "pdf." + label,
            "input": {"pages": 3, "bytes": len(data), "kind": label},
            "cold": cold,
            "warm": [{"render_ms": round(v[0], 3), "health_ms": round(v[1], 3),
                      "decide_ms": round(v[2], 3)} for v in warm_samples],
            "external_wait_note": "每项均为一次 pdfium 子进程（含解释器启动），单列",
        })

    # --- 纯算法：题块区域定位（合成行坐标，不碰子进程）
    regions = util.backend("ingest.render.regions")
    lines = []
    for page in range(3):
        for number in range(1, 9):
            top = 60 + (number - 1) * 95
            lines.append({"text": "%d. 已知集合 A={1,2}，求交集。" % (page * 8 + number),
                          "left": 50.0, "right": 545.0, "top": float(top),
                          "bottom": float(top + 22), "missing": 0})
            lines.append({"text": "A.1 B.2 C.3 D.4", "left": 60.0, "right": 545.0,
                          "top": float(top + 26), "bottom": float(top + 46), "missing": 0})
    reg_rounds = util.measure(
        lambda: regions._question_regions(lines, 595.0, 842.0, 1190, 1684,
                                          first_page=True),
        repeat=10, warmup=2, label="_question_regions 24 blocks")
    found = regions._question_regions(lines, 595.0, 842.0, 1190, 1684, first_page=True)
    rows.append({**_record("pdf.regions_question_detect", reg_rounds),
                 "input": {"lines": len(lines)}, "check": {"regions": len(found)}})
    return rows


def bench_blacklist() -> list[dict]:
    util.reset_temp_data()
    blacklist = util.backend("pending.image_blacklist")
    root = util.temp_data_dir()
    image = util.synthetic_png_bytes(360, 240, dark=True)
    hit_image = util.synthetic_png_bytes(360, 240, dark=True, seed=3)
    blacklist.add(sha256=__import__("hashlib").sha256(hit_image).hexdigest(),
                  note="bench", root=root)
    # 冷：首次 match（读黑名单 + 算 pHash），热：重复 match（应命中缓存）
    start = time.perf_counter()
    first = blacklist.match_bytes(image, root)
    cold_ms = (time.perf_counter() - start) * 1000.0
    rounds = util.measure(lambda: blacklist.match_bytes(image, root),
                          repeat=10, warmup=1, label="match_bytes")
    other = util.synthetic_png_bytes(320, 200, dark=True, seed=9)
    other_rounds = util.measure(lambda: blacklist.match_bytes(other, root),
                                repeat=10, warmup=1, label="match_bytes new image")
    empty_root = util.temp_data_dir() / "empty_blacklist"
    empty_root.mkdir(parents=True, exist_ok=True)
    empty_rounds = util.measure(lambda: blacklist.match_bytes(other, empty_root),
                                repeat=5, warmup=1, label="match_bytes empty blacklist")
    return [
        {"scenario": "blacklist.match_bytes",
         "input": {"image_bytes": len(image), "entries": 1},
         "cold_ms": round(cold_ms, 3),
         "warm": _record("blacklist.match_bytes_warm", rounds),
         "new_image": _record("blacklist.match_bytes_new", other_rounds),
         "empty_blacklist": _record("blacklist.match_bytes_empty", empty_rounds),
         "check": {"first_hit": first.reason or "none"}},
    ]


def bench_db() -> list[dict]:
    util.reset_temp_data()
    service = util.backend("pending.service")
    created = service.create_batch(source_backup="", source_name="基准卷.pdf",
                                   scan=False, file_time=None, source_sha256="")
    batch_id = created["batch_id"]

    def one_by_one() -> int:
        saved = 0
        for index in range(20):
            result = service.save_draft(
                [{"question": {"stem": "第 %d 题：求 $x+1=2$ 的解。" % index,
                               "type": "solution", "difficulty": "L2",
                               "answer": {"kind": "text", "content": "1"},
                               "solution": "由 $x+1=2$ 得 $x=1$。",
                               "source": {"question_no": str(index + 1)}},
                  "page_no": 1}],
                batch_id=batch_id, origin="bench", queue_dedupe=False)
            saved += len(result.get("saved_ids") or [])
        return saved

    rounds = util.measure(one_by_one, repeat=3, warmup=1, label="save_draft x20 single")
    list_rounds = util.measure(lambda: service.list_batch_questions(batch_id),
                               repeat=20, warmup=5, label="list_batch_questions")
    return [
        {**_record("db.save_draft_single_x20", rounds),
         "check": {"saved": one_by_one()}},
        _record("db.list_batch_questions", list_rounds),
    ]


SCENARIOS = {
    "intake": bench_intake,
    "math_wrap": bench_math_wrap,
    "tables": bench_tables,
    "solutions": bench_solutions,
    "backfill": bench_backfill,
    "meta": bench_meta,
    "dedupe": bench_dedupe,
    "evidence": bench_evidence,
    "mineru": bench_mineru,
    "pdf": bench_pdf,
    "blacklist": bench_blacklist,
    "db": bench_db,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", default="", help="逗号分隔的场景名")
    parser.add_argument("--json", default="", help="把结果写到文件")
    args = parser.parse_args(argv)
    util.bootstrap()
    names = [name.strip() for name in args.only.split(",") if name.strip()] or list(SCENARIOS)
    report: dict = {"python": sys.version.split()[0], "scenarios": []}
    for name in names:
        fn = SCENARIOS.get(name)
        if fn is None:
            print("未知场景：%s" % name, file=sys.stderr)
            return 2
        start = time.perf_counter()
        try:
            rows = fn()
        except Exception as exc:  # noqa: BLE001
            import traceback

            rows = [{"scenario": name, "error": "%s: %s" % (type(exc).__name__, exc),
                     "traceback": traceback.format_exc()}]
        elapsed = (time.perf_counter() - start) * 1000.0
        report["scenarios"].extend(rows)
        print("── %-10s %.0f ms" % (name, elapsed), file=sys.stderr)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                   encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
