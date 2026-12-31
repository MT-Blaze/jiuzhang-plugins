"""九章题库 v2 的只读快照读取器（stdio MCP 与测试共用，不写库）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
参照参考项目 ``mathbank/agent_reads.py`` 的「只读事务 + 投影 + 稳定修订哈希」
思路重写，数据源改为九章 ``org.jiuzhang.bank-engine.v2.db`` 的纯关系表
（stems/questions/stem_options/question_answers/question_solutions/
question_images/question_knowledge_map/...）；没有主/辅考点角色，任何关联即算；
没有 seq_num 网页题号，改用稳定 ``q_`` id 与按入库时间倒序的列表序号。
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from . import paths

PROFILES = ("candidate", "teaching", "evidence")
MAX_BATCH_SIZE = 10
IMAGE_ROLE_BELONGS = {
    "content": ("stem", "option"),
    "answer": ("answer", "solution"),
    "review": (),
}
EMBEDDED_IMAGE = re.compile(r"(/static/uploads/[A-Za-z0-9_.-]{1,120})")


from .reader_base import EMBEDDED_IMAGE, ReadError, _hash_text, _revision, _text, _int

class ProjectMixin:
    # ------------------------------------------------------------------ 投影
    def _rows_by_id(self, ids: list[str]) -> list[sqlite3.Row]:
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        rows = self._execute(
            "SELECT q.id AS q_id, q.stem_id, q.ordinal, q.prompt, q.difficulty_id, q.quality_id,"
            " q.usage_count, q.created_at, q.updated_at, q.status, q.revision, q.author,"
            " q.schema_version, s.stem, s.format_id, s.subject_id, s.module_id, s.created_at AS s_created"
            " FROM questions q JOIN stems s ON s.id = q.stem_id"
            " WHERE q.id IN (" + marks + ") AND q.deleted_at IS NULL AND s.deleted_at IS NULL", ids).fetchall()
        by_id = {str(row["q_id"]): row for row in rows}
        return [by_id[qid] for qid in ids if qid in by_id]

    def _load_parts(self, ids: list[str]) -> dict[str, Any]:
        if not ids:
            return {"options": {}, "answers": {}, "solutions": {}, "images": {}, "points": {},
                    "remarks": {}, "extensions": {}, "exams": {}}
        marks = ",".join("?" for _ in ids)
        rows = self._rows_by_id(ids)
        stem_ids = [str(row["stem_id"]) for row in rows]
        stem_marks = ",".join("?" for _ in stem_ids)
        options: dict[str, list[Any]] = {}
        for row in self._execute(
                "SELECT * FROM stem_options WHERE stem_id IN (" + stem_marks + ")"
                " ORDER BY stem_id, sort_order, id", stem_ids):
            options.setdefault(str(row["stem_id"]), []).append(row)
        answers: dict[str, list[Any]] = {}
        for row in self._execute(
                "SELECT * FROM question_answers WHERE question_id IN (" + marks + ")"
                " ORDER BY question_id, is_primary DESC, sort_order, id", ids):
            answers.setdefault(str(row["question_id"]), []).append(row)
        solutions: dict[str, list[Any]] = {}
        for row in self._execute(
                "SELECT * FROM question_solutions WHERE question_id IN (" + marks + ")"
                " ORDER BY question_id, sort_order, id", ids):
            solutions.setdefault(str(row["question_id"]), []).append(row)
        images: dict[str, list[Any]] = {}
        for row in self._execute(
                "SELECT * FROM question_images WHERE stem_id IN (" + stem_marks + ")"
                " OR question_id IN (" + marks + ") ORDER BY sort_order, id",
                [*stem_ids, *ids]):
            owner = str(row["question_id"]) if row["question_id"] else None
            if owner is None:
                owner = next((str(q["q_id"]) for q in rows if str(q["stem_id"]) == str(row["stem_id"])), None)
            if owner:
                images.setdefault(owner, []).append(row)
        points: dict[str, list[dict[str, str]]] = {}
        for row in self._execute(
                "SELECT m.question_id, k.code, k.name FROM question_knowledge_map m"
                " JOIN dim_knowledge_points k ON k.id = m.knowledge_point_id"
                " WHERE m.question_id IN (" + marks + ") ORDER BY k.code", ids):
            points.setdefault(str(row["question_id"]), []).append(
                {"code": str(row["code"]), "name": str(row["name"])})
        remarks: dict[str, str] = {}
        for row in self._execute(
                "SELECT question_id, remark FROM question_remarks WHERE question_id IN (" + marks + ")", ids):
            remarks[str(row["question_id"])] = str(row["remark"] or "")
        extensions: dict[str, list[Any]] = {}
        for row in self._execute(
                "SELECT * FROM question_extensions WHERE question_id IN (" + marks + ")"
                " ORDER BY question_id, namespace, ext_key", ids):
            extensions.setdefault(str(row["question_id"]), []).append(row)
        exams: dict[str, list[Any]] = {}
        for row in self._execute(
                "SELECT se.stem_id, se.exam_id, se.question_no FROM stem_exams se"
                " WHERE se.stem_id IN (" + stem_marks + ") ORDER BY se.exam_id", stem_ids):
            exams.setdefault(str(row["stem_id"]), []).append(row)
        return {"rows": rows, "options": options, "answers": answers, "solutions": solutions,
                "images": images, "points": points, "remarks": remarks,
                "extensions": extensions, "exams": exams}

    def _ext_map(self, rows: list[Any]) -> dict[str, dict[str, list[Any]]]:
        result: dict[str, dict[str, list[Any]]] = {}
        for row in rows:
            slot = result.setdefault(str(row["namespace"]), {})
            slot.setdefault(str(row["ext_key"]), []).append(self._ext_value(row))
        return result

    @staticmethod
    def _ext_value(row: Any) -> Any:
        kind = str(row["ext_type"] or "str")
        raw = row["ext_value"]
        if raw is None:
            return None
        if kind == "bool":
            return str(raw).lower() in ("1", "true")
        if kind == "int":
            try:
                return int(raw)
            except (TypeError, ValueError):
                return raw
        if kind == "float":
            try:
                return float(raw)
            except (TypeError, ValueError):
                return raw
        return raw

    def _source_data(self, stem_id: str, links: list[Any]) -> tuple[str, dict[str, Any]]:
        if not links:
            return "", {}
        cache = self._source_cache()
        first = links[0]
        exam_id = int(first["exam_id"])
        exam = cache.get(exam_id)
        if not exam:
            return "", {}
        row = exam["row"]
        maps = self._dict_maps()
        orgs = {int(r["id"]): str(r["name"]) for r in self._execute("SELECT id,name FROM dict_exam_orgs")}
        types = {int(r["id"]): str(r["name"]) for r in self._execute("SELECT id,name FROM dict_exam_types")}
        regions = {int(r["id"]): str(r["name"]) for r in self._execute("SELECT id,name FROM dim_regions")}
        title = str(row["name"] or row["file_name"] or "").strip()
        data: dict[str, Any] = {}
        if title:
            data["paper_title"] = title
        if first["question_no"]:
            data["question_no"] = str(first["question_no"])
        if row["year"]:
            data["year"] = int(row["year"])
        if row["exam_type_id"]:
            data["exam_type"] = types.get(int(row["exam_type_id"]), "")
        if row["exam_org_id"]:
            data["exam_org_name"] = orgs.get(int(row["exam_org_id"]), "")
        if row["region_id"]:
            data["region"] = regions.get(int(row["region_id"]), "")
        if row["grade_id"]:
            data["grade"] = maps["grade"].get(int(row["grade_id"]), "")
        pieces = []
        if data.get("year"):
            pieces.append(str(data["year"]))
        if data.get("exam_org_name"):
            pieces.append(data["exam_org_name"])
        if title:
            pieces.append(title)
        if data.get("question_no"):
            pieces.append("第" + data["question_no"] + "题")
        data["sources_count"] = len(links)
        return " ".join(pieces), {k: v for k, v in data.items() if v not in ("", None)}

    def _project(self, row: Any, parts: dict[str, Any], profile: str) -> dict[str, Any]:
        maps = self._dict_maps()
        qid = str(row["q_id"])
        stem_id = str(row["stem_id"])
        stem = str(row["stem"] or "")
        options_rows = parts["options"].get(stem_id, [])
        options = [{"key": str(o["option_label"]), "content": str(o["content"]),
                    "is_correct": bool(o["is_correct"])} for o in options_rows]
        answer_rows = parts["answers"].get(qid, [])
        solution_rows = parts["solutions"].get(qid, [])
        answer_row = answer_rows[0] if answer_rows else None
        qtype = maps["type_by_id"].get(int(row["format_id"]), "solution")
        difficulty = maps["diff_by_id"].get(int(row["difficulty_id"]), "L1")
        knowledge = parts["points"].get(qid, [])
        ext = self._ext_map(parts["extensions"].get(qid, []))
        source_text, source_data = self._source_data(stem_id, parts["exams"].get(stem_id, []))
        mcp_ext = (ext.get("org.jiuzhang.mcp") or {})
        review = str(parts["remarks"].get(qid) or (mcp_ext.get("review") or [""])[0] or "")
        tags = []
        for namespace, keys in ext.items():
            if "tags" in namespace or namespace == "标签":
                for values in keys.values():
                    tags.extend(str(value) for value in values if value is not None)
        for values in (mcp_ext.get("tags") or []):
            if isinstance(values, list):
                tags.extend(str(v) for v in values)
        if not source_text and mcp_ext.get("source_text"):
            source_text = str(mcp_ext["source_text"][0] or "")
        answer_kind = str(answer_row["answer_kind"]) if answer_row else ""
        answer_content = str(answer_row["answer_content"] or "") if answer_row else ""
        choice_keys = [option["key"] for option in options if option["is_correct"]]
        if answer_kind == "choice" and not choice_keys and answer_content:
            choice_keys = [key for key in re.split(r"[\s,，]+", answer_content) if key]
        solution_contents = [str(s["content"]) for s in solution_rows if str(s["content"]).strip()]
        primary_solution = solution_contents[0] if solution_contents else ""
        answer_markdown = ""
        if answer_content:
            answer_markdown = answer_content
        if primary_solution and primary_solution != answer_markdown:
            answer_markdown = (answer_markdown + "\n\n" + primary_solution).strip()
        image_rows = parts["images"].get(qid, [])
        inline_images = EMBEDDED_IMAGE.findall(stem + "\n" + primary_solution)
        has_images = bool(image_rows or inline_images)
        created = str(row["created_at"] or "")
        payload = {
            "id": qid, "stem": stem, "type": qtype, "difficulty": difficulty,
            "options": options, "answer": answer_content, "solutions": solution_contents,
            "knowledge": [p["code"] for p in knowledge], "source": source_text,
            "images": [str(i["path"]) for i in image_rows] + list(dict.fromkeys(inline_images)),
            "created_at": created, "revision": row["revision"],
        }
        item: dict[str, Any] = {
            "id": qid,
            "seq_num": self._ordinal_map().get(qid),
            "question_type": qtype,
            "question_type_label": maps["type_label"].get(int(row["format_id"]), ""),
            "difficulty": difficulty,
            "difficulty_label": maps["diff_label"].get(int(row["difficulty_id"]), ""),
            "source": source_text,
            "knowledge_points": knowledge,
            "tags": list(dict.fromkeys(t for t in tags if t)),
            "module": (maps["module"].get(int(row["module_id"])) or ("", ""))[1]
            if row["module_id"] else "",
            "subject": maps["subject"].get(int(row["subject_id"]), ""),
            "grade": (ext.get("org.jiuzhang.core-bank.grade") or {}).get("grade", [""])[0],
            "created_at": created,
            "content_sha256": _hash_text(stem),
            "revision_sha256": _revision(payload),
            "has_answer": bool(answer_markdown.strip() or choice_keys),
            "has_review": bool(review.strip()),
            "has_images": has_images,
            "image_count": len(image_rows) + len(inline_images),
            "quality": {"content_verification": "unknown", "answer_verification": "unknown"},
        }
        if profile == "candidate":
            preview = " ".join(stem.split())
            item["content_preview"] = preview[:320] + ("…" if len(preview) > 320 else "")
            item["content_truncated"] = len(preview) > 320
            return item
        assets = self._assets(qid, image_rows, inline_images)
        item.update({
            "content": stem, "stem": stem, "prompt": str(row["prompt"] or ""),
            "ordinal": int(row["ordinal"]), "options": options,
            "answer": answer_content, "answer_kind": answer_kind,
            "choice_keys": choice_keys, "answer_markdown": answer_markdown,
            "solution": primary_solution, "solutions": [
                {"content": str(s["content"]), "title": s["title"] or None,
                 "is_primary": bool(s["is_primary"])} for s in solution_rows],
            "review": review, "assets": assets,
            "image_paths": [asset["url"] for asset in assets if asset.get("url")],
            "source_data": source_data,
            "version_code": "jiuzhang",
            "active_version_code": "jiuzhang",
        })
        if profile == "evidence":
            item["extensions"] = {
                namespace: {key: (values[0] if len(values) == 1 else values)
                            for key, values in keys.items()}
                for namespace, keys in ext.items()
            }
        return item

    def _assets(self, qid: str, image_rows: list[Any], inline_images: list[str]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        seen: dict[str, int] = {}
        role_index: dict[str, int] = {"content": 0, "answer": 0, "review": 0}

        def add(url: str, role: str, belongs: str, option_key: str | None = None) -> None:
            if not url:
                return
            key = "/" + url.lstrip("/") if url.lstrip("/").startswith("static/") else url
            if key in seen:
                return
            status, size, media, width, height = self._probe_image(key)
            seen[key] = len(result)
            role_index[role] = role_index.get(role, 0) + 1
            result.append({
                "id": f"img_{qid[2:]}_{len(result) + 1}", "url": key,
                "roles": [role], "belongs_to": belongs, "option_key": option_key,
                "status": status, "size_bytes": size, "media_type": media,
                "width": width, "height": height, "role_indices": {role: role_index[role]},
            })

        for row in image_rows:
            belongs = str(row["belongs_to"])
            role = "content" if belongs in ("stem", "option") else "answer"
            label = None
            if belongs == "option" and row["option_id"] is not None:
                opt = self._execute("SELECT option_label FROM stem_options WHERE id = ?",
                                    (int(row["option_id"]),)).fetchone()
                label = str(opt[0]) if opt else None
            add(str(row["path"] or ""), role, belongs, label)
        for path in inline_images:
            add(path, "content", "inline")
        return result

    def _probe_image(self, url: str) -> tuple[str, int | None, str | None, int | None, int | None]:
        prefix = "/static/uploads/"
        if not url.startswith(prefix):
            return "invalid_reference", None, None, None, None
        name = url[len(prefix):]
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,120}", name) or ".." in name:
            return "invalid_reference", None, None, None, None
        root = self.uploads_dir.resolve()
        target = self.uploads_dir / name
        try:
            if target.is_symlink():
                return "invalid_reference", None, None, None, None
            resolved = target.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            return "invalid_reference", None, None, None, None
        if not target.is_file():
            return "missing", None, None, None, None
        try:
            size = target.stat().st_size
            media = None
            width = height = None
            try:
                from PIL import Image
                with Image.open(target) as image:
                    width, height = image.size
                    media = Image.MIME.get(image.format)
            except Exception:  # noqa: BLE001 - 坏图只是状态，不阻断列表
                return "invalid_image", size, None, None, None
            return "available", size, media, width, height
        except OSError:
            return "unreadable", None, None, None, None

    # ------------------------------------------------------------------ 查询入口


__all__ = ["ProjectMixin"]
