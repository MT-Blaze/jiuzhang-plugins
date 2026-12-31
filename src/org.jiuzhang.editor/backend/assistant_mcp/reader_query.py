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


from .reader_base import ReadError, Selection, _int, _like, _text

class QueryMixin:
    def _selection(self, *, query: str = "", source: str = "", compulsory: str = "",
                   chapter: str = "", knowledge: str = "", qtype: str = "",
                   difficulty: str = "", knowledge_query: str = "",
                   knowledge_point_codes: list[str] | None = None,
                   knowledge_point_mode: str = "any", knowledge_point_role: str = "all",
                   knowledge_point_status: str = "all", search_rules: list[dict] | None = None,
                   has_answer: bool | None = None, has_review: bool | None = None,
                   has_content_images: bool | None = None, since: str | None = None,
                   until: str | None = None, unlabeled: bool = False,
                   exclude_ids: list[str] | None = None,
                   exclude_paper_ids: list[str] | None = None,
                   used_in_papers: bool | None = None, exclude_related: bool = False,
                   version_code: str | None = None) -> Selection:
        del exclude_related, version_code  # 九章无变式组/教材版本字段，不做相似题推断
        query = _text(query, "关键词", 500)
        source = _text(source, "来源", 500)
        knowledge_query = _text(knowledge_query, "知识点名称", 200)
        if knowledge_point_mode not in ("any", "all"):
            raise ReadError("知识点匹配方式必须是 any 或 all")
        if knowledge_point_role not in ("main", "auxiliary", "all"):
            raise ReadError("知识点角色必须是 main、auxiliary 或 all")
        if knowledge_point_status not in ("all", "confirmed", "suggested"):
            raise ReadError("知识点状态必须是 all、confirmed 或 suggested")
        clauses: list[str] = ["q.deleted_at IS NULL", "s.deleted_at IS NULL"]
        params: list[Any] = []
        notes: list[str] = []
        maps = self._dict_maps()
        for field, value, mapping in (("qtype", _text(qtype, "题型", 100), maps["type_id_by_code"]),
                                      ("difficulty", _text(difficulty, "难度", 100), maps["diff_id_by_code"])):
            if not value:
                continue
            if value not in mapping:
                raise ReadError(f"未知{'题型' if field == 'qtype' else '难度'}：{value}，请先查 get_capabilities")
            if field == "qtype":
                clauses.append("s.format_id = ?")
            else:
                clauses.append("q.difficulty_id = ?")
            params.append(mapping[value])
        if source:
            clause, values = self._source_exam_clause(source)
            clauses.append(clause)
            params.extend(values)
        for key, value in (("textbook", compulsory), ("chapter", chapter), ("section", knowledge)):
            text = _text(value, key, 100)
            if text:
                clauses.append(
                    "EXISTS (SELECT 1 FROM question_extensions x WHERE x.question_id = q.id"
                    " AND x.namespace = 'org.jiuzhang.bank-engine.taxonomy'"
                    " AND x.ext_key = ? AND x.ext_value = ?)")
                params.extend([key, text])
        if unlabeled and (knowledge_point_codes or knowledge_query or knowledge_point_status != "all"
                          or knowledge_point_role not in ("all", "main")):
            raise ReadError("未标注筛选不能同时指定知识点、角色或状态")
        resolved_points: list[dict[str, Any]] = []
        codes = list(dict.fromkeys(_text(code, "知识点编码", 100) for code in (knowledge_point_codes or []) if str(code).strip()))
        if codes or knowledge_query:
            resolved_points = self._resolve_points(codes, knowledge_query)
            if not resolved_points:
                clauses.append("0=1")
            else:
                if knowledge_point_status == "suggested":
                    clauses.append("0=1")
                else:
                    by_code = {item["code"]: item for item in resolved_points}
                    explicit = [code for code in codes]
                    resolved_codes = [item["code"] for item in resolved_points if item["code"] not in explicit]
                    groups: list[list[str]] = []
                    if explicit:
                        groups.extend([[c] for c in explicit] if knowledge_point_mode == "all" else [explicit])
                    if resolved_codes:
                        groups.append(resolved_codes)
                    for group in groups:
                        marks = ",".join("?" for _ in group)
                        clauses.append(
                            "EXISTS (SELECT 1 FROM question_knowledge_map m"
                            " JOIN dim_knowledge_points k ON k.id = m.knowledge_point_id"
                            " WHERE m.question_id = q.id AND k.code IN (" + marks + "))")
                        params.extend(group)
                    if knowledge_point_role in ("main", "auxiliary"):
                        notes.append("九章题库知识点无主辅角色，已按任一关联计算")
        if unlabeled:
            clauses.append("NOT EXISTS (SELECT 1 FROM question_knowledge_map m WHERE m.question_id = q.id)")
        answer_sql = ("(EXISTS (SELECT 1 FROM question_answers a WHERE a.question_id = q.id"
                      " AND trim(a.answer_content) <> '') OR EXISTS (SELECT 1 FROM stem_options o"
                      " WHERE o.stem_id = s.id AND o.is_correct = 1) OR EXISTS (SELECT 1 FROM"
                      " question_solutions so WHERE so.question_id = q.id AND trim(so.content) <> ''))")
        if has_answer is not None:
            if type(has_answer) is not bool:
                raise ReadError("答案筛选须为布尔值")
            clauses.append(answer_sql if has_answer else "NOT " + answer_sql)
        review_sql = ("(EXISTS (SELECT 1 FROM question_remarks r WHERE r.question_id = q.id"
                      " AND trim(r.remark) <> '') OR EXISTS (SELECT 1 FROM question_extensions x"
                      " WHERE x.question_id = q.id AND x.namespace = 'org.jiuzhang.mcp'"
                      " AND x.ext_key = 'review' AND trim(x.ext_value) <> ''))")
        if has_review is not None:
            if type(has_review) is not bool:
                raise ReadError("评析筛选须为布尔值")
            clauses.append(review_sql if has_review else "NOT " + review_sql)
        image_sql = ("(EXISTS (SELECT 1 FROM question_images i WHERE i.stem_id = s.id"
                     " AND i.belongs_to IN ('stem','option')) OR instr(s.stem, '/static/uploads/') > 0)")
        if has_content_images is not None:
            if type(has_content_images) is not bool:
                raise ReadError("配图筛选须为布尔值")
            clauses.append(image_sql if has_content_images else "NOT " + image_sql)
        self._apply_date_filters(clauses, params, since, until)
        for rule in search_rules or []:
            field = rule.get("field", "all")
            operator = rule.get("operator", "include")
            keyword = _text(rule.get("keyword"), "关键词", 64)
            if not keyword:
                raise ReadError("搜索规则关键词不能为空")
            match = self._rule_match(field, keyword, params)
            clauses.append(f"({match})" if operator == "include" else f"NOT ({match})")
        query_fields: list[str] = []
        if query:
            matches = self._query_match(query)
            clauses.append("(" + " OR ".join(match for match, _ in matches) + ")")
            for _match, fields in matches:
                params.extend(value for _name, value in fields)
                query_fields.extend(name for name, _ in fields)
        self._apply_paper_scope(clauses, params, exclude_ids, exclude_paper_ids, used_in_papers)
        return Selection(clauses, params, query, tuple(dict.fromkeys(query_fields)), source,
                         tuple(item["code"] for item in resolved_points), tuple(resolved_points),
                         tuple(notes))

    def _rule_match(self, field: str, keyword: str, params: list[Any]) -> str:
        pattern = _like(keyword)
        clauses: list[str] = []
        if field in ("all", "content"):
            clauses.append("s.stem LIKE ? ESCAPE '\\'")
            params.append(pattern)
            clauses.append("EXISTS (SELECT 1 FROM stem_options o WHERE o.stem_id = s.id"
                           " AND o.content LIKE ? ESCAPE '\\')")
            params.append(pattern)
        if field in ("all", "answer_markdown"):
            clauses.append("EXISTS (SELECT 1 FROM question_answers a WHERE a.question_id = q.id"
                           " AND a.answer_content LIKE ? ESCAPE '\\')")
            params.append(pattern)
            clauses.append("EXISTS (SELECT 1 FROM question_solutions so WHERE so.question_id = q.id"
                           " AND (so.content LIKE ? ESCAPE '\\' OR COALESCE(so.title,'') LIKE ? ESCAPE '\\'))")
            params.extend([pattern, pattern])
        if field in ("all", "review"):
            clauses.append("EXISTS (SELECT 1 FROM question_remarks r WHERE r.question_id = q.id"
                           " AND r.remark LIKE ? ESCAPE '\\')")
            params.append(pattern)
            clauses.append("EXISTS (SELECT 1 FROM question_extensions x WHERE x.question_id = q.id"
                           " AND x.namespace = 'org.jiuzhang.mcp' AND x.ext_key = 'review'"
                           " AND x.ext_value LIKE ? ESCAPE '\\')")
            params.append(pattern)
        if field in ("all", "source"):
            clause, ids = self._source_exam_clause(keyword)
            clauses.append(clause)
            params.extend(ids)
            clauses.append("EXISTS (SELECT 1 FROM question_extensions x WHERE x.question_id = q.id"
                           " AND x.ext_key LIKE 'source%' AND x.ext_value LIKE ? ESCAPE '\\')")
            params.append(pattern)
        if field in ("all", "tags"):
            clauses.append("EXISTS (SELECT 1 FROM question_extensions x WHERE x.question_id = q.id"
                           " AND x.ext_value LIKE ? ESCAPE '\\')")
            params.append(pattern)
            clauses.append("EXISTS (SELECT 1 FROM question_supplements sp WHERE sp.question_id = q.id"
                           " AND sp.field_value LIKE ? ESCAPE '\\')")
            params.append(pattern)
        return " OR ".join(clauses) or "0"

    def _query_match(self, query: str) -> list[tuple[str, list[tuple[str, Any]]]]:
        pattern = _like(query)
        out: list[tuple[str, list[tuple[str, Any]]]] = []
        out.append(("s.stem LIKE ? ESCAPE '\\'", [("content", pattern)]))
        out.append(("EXISTS (SELECT 1 FROM stem_options o WHERE o.stem_id = s.id"
                    " AND o.content LIKE ? ESCAPE '\\')", [("content", pattern)]))
        out.append(("EXISTS (SELECT 1 FROM question_answers a WHERE a.question_id = q.id"
                    " AND a.answer_content LIKE ? ESCAPE '\\')", [("answer_markdown", pattern)]))
        out.append(("EXISTS (SELECT 1 FROM question_solutions so WHERE so.question_id = q.id"
                    " AND so.content LIKE ? ESCAPE '\\')", [("answer_markdown", pattern)]))
        out.append(("EXISTS (SELECT 1 FROM question_extensions x WHERE x.question_id = q.id"
                    " AND x.ext_value LIKE ? ESCAPE '\\')", [("tags", pattern)]))
        clause, ids = self._source_exam_clause(query)
        out.append((clause, [("source", value) for value in ids]))
        return out

    def _apply_date_filters(self, clauses: list[str], params: list[Any],
                            since: str | None, until: str | None) -> None:
        if since is None and until is None:
            return
        try:
            first = date.fromisoformat(since) if since is not None else None
            last = date.fromisoformat(until) if until is not None else None
            if (first and first.isoformat() != since) or (last and last.isoformat() != until):
                raise ValueError
            if first and last and first > last:
                raise ValueError
        except (ValueError, TypeError) as exc:
            raise ReadError("入库日期须为 YYYY-MM-DD，开始日期不能晚于结束日期") from exc
        if first:
            clauses.append("date(q.created_at, '+8 hours') >= ?")
            params.append(first.isoformat())
        if last:
            clauses.append("date(q.created_at, '+8 hours') <= ?")
            params.append(last.isoformat())

    def _paper_membership(self) -> tuple[set[str], set[str]]:
        """读 paper-gen 的 TOML 记录：返回 (全部用题 id, 各记录用题)。"""
        from .papers import paper_records
        records = paper_records(self.workspace_storage_dir)
        used: set[str] = set()
        for record in records:
            for item in record.get("questions") or []:
                if isinstance(item, dict) and isinstance(item.get("question_id"), str):
                    used.add(item["question_id"])
        return used, set()

    def _apply_paper_scope(self, clauses: list[str], params: list[Any],
                           exclude_ids: list[str] | None, exclude_paper_ids: list[str] | None,
                           used_in_papers: bool | None) -> None:
        from .papers import paper_records
        records = paper_records(self.workspace_storage_dir) if (exclude_paper_ids or used_in_papers is not None or exclude_ids) else []
        excluded: set[str] = set()
        if exclude_ids:
            excluded.update(exclude_ids)
        if exclude_paper_ids:
            by_id = {record["id"]: record for record in records}
            if any(pid not in by_id for pid in exclude_paper_ids):
                raise ReadError("要排除的试卷记录不存在，请重新核对 paper_id")
            for pid in exclude_paper_ids:
                excluded.update(item["question_id"] for item in by_id[pid].get("questions") or []
                                if isinstance(item, dict) and isinstance(item.get("question_id"), str))
        if excluded:
            ordered = sorted(excluded)
            clauses.append("q.id NOT IN (" + ",".join("?" for _ in ordered) + ")")
            params.extend(ordered)
        if used_in_papers is not None:
            used = {item["question_id"] for record in records for item in record.get("questions") or []
                    if isinstance(item, dict) and isinstance(item.get("question_id"), str)}
            if used_in_papers:
                if not used:
                    clauses.append("0=1")
                else:
                    ordered = sorted(used)
                    clauses.append("q.id IN (" + ",".join("?" for _ in ordered) + ")")
                    params.extend(ordered)
            elif used:
                ordered = sorted(used)
                clauses.append("q.id NOT IN (" + ",".join("?" for _ in ordered) + ")")
                params.extend(ordered)

    def _where(self, selection: Selection) -> str:
        return " WHERE " + " AND ".join(selection.clauses) if selection.clauses else ""

    def search(self, *, page: int = 1, page_size: int = 10, sort: str = "desc",
               compact: bool = False, profile: str = "candidate", **filters: Any) -> dict[str, Any]:
        page = _int(page, "页码")
        page_size = _int(page_size, "每页条数", 1, 20)
        if sort not in ("asc", "desc"):
            raise ReadError("排序必须是 asc 或 desc")
        selection = self._selection(**filters)
        where = self._where(selection)
        total = int(self._execute(
            "SELECT COUNT(*) FROM questions q JOIN stems s ON s.id=q.stem_id" + where,
            selection.params).fetchone()[0])
        direction = "ASC" if sort == "asc" else "DESC"
        rows = self._execute(
            "SELECT q.id FROM questions q JOIN stems s ON s.id=q.stem_id" + where +
            f" ORDER BY q.created_at {direction}, q.id {direction} LIMIT ? OFFSET ?",
            [*selection.params, page_size, (page - 1) * page_size]).fetchall()
        ids = [str(row[0]) for row in rows]
        items = self._items(ids, profile="candidate")
        if compact:
            items = [brief_question(item) for item in items]
        result = {
            "items": items, "total": total, "page": page, "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size),
            "next_page": page + 1 if page * page_size < total else None,
            "truncated": page * page_size < total, "profile": "candidate",
            "compact": bool(compact), "version_code": "jiuzhang",
            "active_version_code": "jiuzhang",
            "resolved_knowledge_points": list(selection.resolved_points),
        }
        if selection.query or selection.source or selection.matched_codes:
            for item in result["items"]:
                item["match_reasons"] = self._match_reasons(item, selection)
        if selection.notes:
            result["notes"] = list(selection.notes)
        return result

    @staticmethod
    def _match_reasons(item: dict[str, Any], selection: Selection) -> list[dict[str, Any]]:
        reasons = []
        if selection.query:
            reasons.extend({"field": field, "query": selection.query} for field in selection.query_fields)
        if selection.source:
            reasons.append({"field": "source", "query": selection.source})
        matched = set(selection.matched_codes)
        reasons.extend({"field": "knowledge_points", "code": point["code"], "name": point["name"]}
                       for point in item.get("knowledge_points", []) if point["code"] in matched)
        return reasons

    def summarize(self, *, group_by: list[str] | None = None, page: int = 1, limit: int = 10,
                  **filters: Any) -> dict[str, Any]:
        page = _int(page, "页码")
        limit = _int(limit, "每页分组数", 1, 20)
        selection = self._selection(**filters)
        base = " FROM questions q JOIN stems s ON s.id=q.stem_id" + self._where(selection)
        if not group_by:
            total = self._execute("SELECT COUNT(*)" + base, selection.params).fetchone()[0]
            return {"total": int(total), "version_code": "jiuzhang",
                    "active_version_code": "jiuzhang",
                    "resolved_knowledge_points": list(selection.resolved_points)}
        allowed = ("type", "difficulty", "source", "compulsory", "chapter", "knowledge")
        if (not isinstance(group_by, list) or not 1 <= len(group_by) <= 2
                or any(key not in allowed for key in group_by)
                or len(set(group_by)) != len(group_by)):
            raise ReadError("请选择一到两个不同的分组字段")
        maps = self._dict_maps()
        expressions, expr_params = [], []
        for key in group_by:
            if key == "type":
                expressions.append("(SELECT code FROM dict_question_types WHERE id = s.format_id)")
            elif key == "difficulty":
                expressions.append("(SELECT code FROM dict_difficulties WHERE id = q.difficulty_id)")
            elif key == "source":
                expressions.append("(SELECT COALESCE(e.name, e.file_name, '') FROM stem_exams se"
                                   " JOIN exams e ON e.id = se.exam_id WHERE se.stem_id = s.id"
                                   " ORDER BY se.exam_id LIMIT 1)")
            else:
                ext_key = {"compulsory": "textbook", "chapter": "chapter", "knowledge": "section"}[key]
                expressions.append("(SELECT x.ext_value FROM question_extensions x WHERE x.question_id = q.id"
                                   " AND x.namespace = 'org.jiuzhang.bank-engine.taxonomy'"
                                   " AND x.ext_key = ? LIMIT 1)")
                expr_params.append(ext_key)
        positions = ",".join(str(i + 1) for i in range(len(expressions)))
        sql = ("SELECT " + ",".join("NULLIF(" + e + ",'')" for e in expressions) +
               ", COUNT(*)" + base + " GROUP BY " + positions + " ORDER BY COUNT(*) DESC," + positions)
        rows = self._execute(sql, [*expr_params, *selection.params]).fetchall()
        groups, total, group_count = [], 0, 0
        start = (page - 1) * limit
        for row in rows:
            if start <= group_count < start + limit:
                groups.append({**dict(zip(group_by, row[:len(group_by)])), "count": int(row[-1])})
            total += int(row[-1])
            group_count += 1
        pages = max(1, (group_count + limit - 1) // limit)
        return {"total": total, "group_by": list(group_by), "group_count": group_count,
                "groups": groups, "page": page, "page_size": limit,
                "total_pages": pages, "next_page": page + 1 if page < pages else None,
                "truncated": page < pages, "version_code": "jiuzhang",
                "active_version_code": "jiuzhang",
                "resolved_knowledge_points": list(selection.resolved_points)}

    def sample(self, *, sample_size: int, seed: str | None = None, compact: bool = False,
               **filters: Any) -> dict[str, Any]:
        sample_size = _int(sample_size, "抽题数量", 1, 20)
        if seed is not None and (not isinstance(seed, str) or not 1 <= len(seed) <= 128):
            raise ReadError("随机种子须为 1 至 128 个字符")
        if seed is None:
            seed = str(random.SystemRandom().getrandbits(64))
        selection = self._selection(**filters)
        rows = self._execute(
            "SELECT q.id FROM questions q JOIN stems s ON s.id=q.stem_id" +
            self._where(selection) + " ORDER BY q.id", selection.params).fetchall()
        ids = [str(row[0]) for row in rows]
        chosen = random.Random(seed).sample(ids, min(sample_size, len(ids)))
        items = self._items(chosen, profile="candidate")
        if compact:
            items = [brief_question(item) for item in items]
        return {"items": items, "total": len(ids), "sample_size": sample_size, "seed": seed,
                "profile": "candidate", "compact": bool(compact), "version_code": "jiuzhang",
                "active_version_code": "jiuzhang",
                "resolved_knowledge_points": list(selection.resolved_points)}

    def candidate_ids(self, *, limit: int = 100, seed: str | None = None, **filters: Any) -> tuple[list[str], int]:
        selection = self._selection(**filters)
        rows = self._execute(
            "SELECT q.id FROM questions q JOIN stems s ON s.id=q.stem_id" +
            self._where(selection) + " ORDER BY q.id", selection.params).fetchall()
        ids = [str(row[0]) for row in rows]
        rng = random.Random(seed or str(random.SystemRandom().getrandbits(64)))
        return rng.sample(ids, min(limit, len(ids))), len(ids)


__all__ = ["QueryMixin"]
