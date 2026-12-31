"""九章题库 v2 只读快照读取器入口（投影/查询拆在同包兄弟文件守红线）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改。
"""

from __future__ import annotations

import re
from typing import Any

from .reader_base import EMBEDDED_IMAGE, MAX_BATCH_SIZE, PROFILES, ReadError, Selection, _int, _qids, _revision, _text, ReaderBase
from .reader_project import ProjectMixin
from .reader_query import QueryMixin


class BankReader(ProjectMixin, QueryMixin, ReaderBase):
    """组合入口：只读 SQLite 快照的查询、投影与配图清单元数据。"""

    def _items(self, ids: list[str], *, profile: str, include_answers: bool = True) -> list[dict[str, Any]]:
        if not ids:
            return []
        parts = self._load_parts(ids)
        return [self._project(row, parts, profile) for row in parts["rows"]]

    def items_by_ids(self, ids: list[str], *, profile: str = "candidate") -> list[dict[str, Any]]:
        """内部批量投影（组卷/试卷详情用，不受详情 10 题上限约束）。"""
        ordered = [str(qid) for qid in ids if isinstance(qid, str)
                   and re.fullmatch(r"q_[A-Za-z0-9_-]{8,64}", qid)]
        return self._items(ordered, profile=profile)

    def resolve_ids(self, *, ids: list[str] | None = None, seq_nums: list[int] | None = None,
                    maximum: int = 100) -> tuple[list[str], list[Any], list[Any], str]:
        if (ids is None) == (seq_nums is None):
            raise ReadError("请提供 ids 或 seq_nums 中的一项")
        active = set(self._ordinal_map())
        if ids is not None:
            if not isinstance(ids, list) or not 1 <= len(ids) <= maximum:
                raise ReadError(f"ids 必须是 1 至 {maximum} 项的数组")
            if len(set(ids)) != len(ids):
                raise ReadError("ids 不能重复")
            ordered, missing = [], []
            for qid in ids:
                if isinstance(qid, str) and re.fullmatch(r"q_[A-Za-z0-9_-]{8,64}", qid) and qid in active:
                    ordered.append(qid)
                else:
                    missing.append(qid)
            return ordered, missing, list(ids), "ids"
        if not isinstance(seq_nums, list) or not 1 <= len(seq_nums) <= maximum:
            raise ReadError(f"seq_nums 必须是 1 至 {maximum} 项的数组")
        if len(set(seq_nums)) != len(seq_nums):
            raise ReadError("seq_nums 不能重复")
        reverse = {value: key for key, value in self._ordinal_map().items()}
        ordered, missing = [], []
        for number in seq_nums:
            qid = reverse.get(number)
            if qid:
                ordered.append(qid)
            else:
                missing.append(number)
        return ordered, missing, list(seq_nums), "seq_nums"

    def get_questions(self, *, ids: list[str] | None = None, seq_nums: list[int] | None = None,
                      profile: str = "teaching", include_answers: bool = True) -> dict[str, Any]:
        if profile not in (*PROFILES, "student"):
            raise ReadError("读取层次必须是 teaching、evidence 或 student")
        if (ids is None) == (seq_nums is None):
            raise ReadError("请提供 ids 或 seq_nums 中的一项")
        if ids is not None:
            requested = _qids(ids)
            mapping = {qid: qid for qid in requested}
            label = "ids"
        else:
            if not isinstance(seq_nums, list) or not 1 <= len(seq_nums) <= MAX_BATCH_SIZE:
                raise ReadError(f"seq_nums 必须是 1 至 {MAX_BATCH_SIZE} 项的数组")
            values = [_int(n, "列表序号") for n in seq_nums]
            if len(set(values)) != len(values):
                raise ReadError("seq_nums 不能重复")
            reverse = {number: qid for qid, number in self._ordinal_map().items()}
            mapping = {number: reverse.get(number) for number in values}
            label = "seq_nums"
        existing = set(self._ordinal_map())
        ordered: list[str] = []
        missing: list[Any] = []
        for key, target in mapping.items():
            if target and target in existing:
                ordered.append(target)
            else:
                missing.append(key)
        if profile == "student":
            items = self._student_items(ordered)
        else:
            items = self._items(ordered, profile=profile, include_answers=include_answers)
            for item in items:
                item["profile"] = profile
        return {"items": items, f"requested_{label}": list(mapping.keys()),
                f"missing_{label}": missing, "profile": profile,
                "version_code": "jiuzhang", "active_version_code": "jiuzhang"}

    def _student_items(self, ids: list[str]) -> list[dict[str, Any]]:
        parts = self._load_parts(ids)
        result = []
        for row in parts["rows"]:
            qid = str(row["q_id"])
            stem_id = str(row["stem_id"])
            stem = str(row["stem"] or "")
            image_rows = parts["images"].get(qid, [])
            stem_rows = [i for i in image_rows if str(i["belongs_to"]) in ("stem", "option")]
            inline = EMBEDDED_IMAGE.findall(stem)
            assets = self._assets(qid, stem_rows, inline)
            assets = [asset for asset in assets if "content" in asset["roles"]]
            maps = self._dict_maps()
            source_text, _ = self._source_data(stem_id, parts["exams"].get(stem_id, []))
            result.append({
                "id": qid, "seq_num": self._ordinal_map().get(qid),
                "content": stem, "source": source_text,
                "question_type": maps["type_by_id"].get(int(row["format_id"]), "solution"),
                "revision_sha256": _revision({"id": qid, "stem": stem,
                                              "images": [a["url"] for a in assets]}),
                "assets": assets, "image_count": len(assets), "has_images": bool(assets),
            })
        return result

    def assets_for(self, id: str | None = None, seq_num: int | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if (id is None) == (seq_num is None):
            raise ReadError("请提供 id 或 seq_num 中的一项")
        if id is not None:
            qid = _qids([id])[0]
        else:
            number = _int(seq_num, "列表序号")
            reverse = {value: key for key, value in self._ordinal_map().items()}
            qid = reverse.get(number)
            if qid is None:
                raise ReadError("没有找到该列表序号，请重新检索")
        if qid not in self._ordinal_map():
            raise ReadError("题目不存在，请重新检索")
        parts = self._load_parts([qid])
        if not parts["rows"]:
            raise ReadError("题目不存在，请重新检索")
        row = parts["rows"][0]
        stem = str(row["stem"] or "")
        image_rows = parts["images"].get(qid, [])
        inline = EMBEDDED_IMAGE.findall(stem)
        assets = self._assets(qid, image_rows, inline)
        return {"id": qid, "seq_num": self._ordinal_map().get(qid)}, assets


def brief_question(item: dict[str, Any]) -> dict[str, Any]:
    source = str(item.get("source") or "")
    preview = str(item.get("content_preview") or "")
    return {
        **{key: item.get(key) for key in (
            "id", "seq_num", "question_type", "difficulty", "has_answer", "has_images",
            "has_review", "revision_sha256")},
        "source": source[:180], "source_truncated": len(source) > 180,
        "content_preview": preview[:160],
        "content_truncated": bool(item.get("content_truncated")) or len(preview) > 160,
    }


__all__ = ["BankReader", "MAX_BATCH_SIZE", "PROFILES", "ReadError", "Selection", "brief_question"]
