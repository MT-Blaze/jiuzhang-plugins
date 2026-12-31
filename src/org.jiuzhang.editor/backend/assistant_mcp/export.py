"""MCP export_paper → 九章组卷排版插件导出链（不写正式试卷记录）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
参考 ``mathbank/mcp_export.py`` 的「按选定题目导出、默认学生卷、不保存试卷」语义，
底层改为调用本机 ``org.jiuzhang.paper-gen`` 的 ``/api/paper-gen/export``，
产物落在当前工作区 ``mcp_exports/<id>/`` 私有目录。
"""

from __future__ import annotations

import copy
import os
import secrets
from typing import Any, Callable
from urllib.parse import unquote

from . import client, papers, paths, schemas
from .reader import BankReader, ReadError

MAX_SCORE = 1000
TARGET_LABELS = {
    "student_pdf": "学生版 PDF", "inplace_pdf": "答案原位版 PDF", "answers_pdf": "集中答案版 PDF",
    "word": "学生版 Word", "word_answers": "解析版 Word", "tex": "TeX 源码包",
    "bundle": "全套归档",
}


def _paper_question(doc: dict[str, Any]) -> dict[str, Any]:
    images = []
    for asset in doc.get("assets") or []:
        belongs = str(asset.get("belongs_to") or "stem")
        if belongs == "option":
            role = "option"
        elif belongs in ("answer", "solution"):
            role = "solution"
        else:
            role = "stem"
        entry: dict[str, Any] = {"id": asset["id"], "role": role, "uri": asset["url"]}
        if role == "option" and asset.get("option_key"):
            entry["option_key"] = asset["option_key"]
        images.append(entry)
    qtype = str(doc.get("question_type") or "solution")
    answer: dict[str, Any] | None = None
    if qtype in ("single_choice", "multiple_choice"):
        keys = [str(key) for key in doc.get("choice_keys") or []]
        if keys:
            answer = {"kind": "choice", "choice_keys": keys, "final": ",".join(keys)}
    elif str(doc.get("answer") or "").strip():
        kind = doc.get("answer_kind") if doc.get("answer_kind") in ("text", "expression", "proof") else "text"
        content = str(doc["answer"])
        answer = {"kind": kind, "content": content, "final": content[:2000]}
    question: dict[str, Any] = {
        "id": doc["id"], "type": qtype, "stem": str(doc.get("content") or ""),
        "difficulty": doc.get("difficulty") or "L1",
        "solution": str(doc.get("solution") or ""),
        "images": images,
    }
    if qtype in ("single_choice", "multiple_choice"):
        question["options"] = [{"key": item["key"], "content": item["content"]}
                               for item in doc.get("options") or []]
    if answer is not None:
        question["answer"] = answer
    solutions = [{"title": item.get("title"), "content": item.get("content"),
                  "is_primary": bool(item.get("is_primary"))}
                 for item in doc.get("solutions") or [] if str(item.get("content") or "").strip()]
    if solutions:
        question["solutions"] = solutions
    return question


def _target(args: schemas.ExportPaper) -> tuple[str, str]:
    fmt, edition = args.format, args.edition
    if fmt == "tex":
        return "tex", "九章组卷的 TeX 包同时包含学生版与解析版源码。"
    if fmt == "bundle":
        return "bundle", "全套归档含学生/解析 PDF、两份 Word 与 TeX 源码。"
    if fmt == "pdf":
        if edition == "both":
            return "bundle", "两份 PDF 会打进全套归档 ZIP。"
        return {"student": "student_pdf", "teacher": "inplace_pdf",
                "answers_only": "answers_pdf"}[edition], ""
    if edition == "both":
        return "bundle", "两份 Word 会随全套归档 ZIP 一并产出。"
    return ("word" if edition == "student" else "word_answers"), ""


def export_paper(reader: BankReader, args: schemas.ExportPaper, *,
                 cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    if args.draft_id:
        raise ReadError("九章暂无助手暂存选题（draft_id）；请直接给 ids 或 seq_nums 导出。")
    if not args.title:
        raise ReadError("请提供试卷标题。")
    ordered, missing, _requested, _label = reader.resolve_ids(
        ids=args.ids, seq_nums=args.seq_nums, maximum=100)
    if missing:
        raise ReadError("所选题目已删除或不存在，请重新核对。")
    count = len(ordered)
    if args.scores is not None and len(args.scores) != count:
        raise ReadError("分值应与题目数量一致。")
    scores = args.scores if args.scores is not None else [5] * count
    if any(isinstance(score, bool) or not 0 <= score <= MAX_SCORE for score in scores):
        raise ReadError(f"每题分值应为 0 到 {MAX_SCORE} 的整数。")
    if args.solution_space_lines is not None and len(args.solution_space_lines) != count:
        raise ReadError("留白行数应与题目数量一致。")
    if args.revision_sha256 is not None and len(args.revision_sha256) != count:
        raise ReadError("修订校验值应与题目数量一致。")
    docs = reader.items_by_ids(ordered, profile="evidence")
    if len(docs) != count:
        raise ReadError("所选题目已删除或不存在，请重新核对。")
    if args.revision_sha256 and args.revision_sha256 != [doc["revision_sha256"] for doc in docs]:
        raise ReadError("所选题目的内容已变动，请重新取题核对。")
    if args.selection_sha256 and args.selection_sha256 != papers.selection_hash(docs, scores):
        raise ReadError("所选题目的内容、顺序或分值已变动，请重新取题核对。")
    items = []
    for index, (doc, score) in enumerate(zip(docs, scores)):
        if cancelled():
            raise ReadError("已取消导出。")
        entry: dict[str, Any] = {"question": _paper_question(doc), "score": score}
        if args.solution_space_lines is not None:
            entry["solution_space_lines"] = args.solution_space_lines[index]
        items.append(entry)
    config_doc = client.papergen_config()
    current = config_doc.get("current") if isinstance(config_doc, dict) else None
    config = copy.deepcopy(current) if isinstance(current, dict) else {}
    config["paper_type"] = args.paper_type
    config["title"] = args.title
    config["subtitle"] = args.subtitle
    payload = {"title": args.title, "subtitle": args.subtitle, "config": config, "questions": items}
    target, note = _target(args)
    blob, meta = client.papergen_export(payload, target)
    header_name = unquote(meta.get("X-Export-Filename") or "")
    filename = client.sanitize_filename(header_name or f"{args.title}_{target}.bin")
    export_id = secrets.token_hex(16)
    folder = paths.mcp_exports_dir() / export_id
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / filename
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(destination, flags, 0o600), "wb") as stream:
        stream.write(blob)
    result: dict[str, Any] = {
        "export_id": export_id, "title": args.title, "paper_type": args.paper_type,
        "format": args.format, "edition": args.edition, "target": target,
        "target_label": TARGET_LABELS.get(target, target), "count": count,
        "total_score": sum(scores), "seq_nums": [doc.get("seq_num") for doc in docs],
        "filename": filename, "bytes": len(blob), "local_path": str(destination),
        "next": "请在本地打开 local_path 获取导出文件；不保存正式试卷记录，不改当前卷面。",
    }
    if note:
        result["note"] = note
    warning = unquote(meta.get("X-Export-Warning") or "")
    warnings = unquote(meta.get("X-Export-Warnings") or "")
    if warning:
        result["warning"] = warning
    if warnings:
        result["warnings"] = warnings
    return result


__all__ = ["export_paper"]
