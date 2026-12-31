'批次公共元数据的「字典主键」口径：解析、留痕与题目文档里的落脚点。'
from __future__ import annotations
from typing import Any
from ..db import PendingError
META_ID_FIELDS = (
    "region_id", "exam_level_id", "exam_type_id",
    "grade_id", "exam_org_id",
)
META_ID_LABELS = {
    "region_id": "参考地区编号",
    "exam_level_id": "考试层级编号",
    "exam_type_id": "考试类型编号",
    "grade_id": "年级编号",
    "exam_org_id": "考试主体编号",
}
EDITOR_EXT_NAMESPACE = "org.jiuzhang.editor"
def meta_id(value: Any, label: str) -> int | None:
    """字典主键一律正整数；空串/None 表示没带（老草稿），带了不合规就当场拦下。"""
    text = str(value if value is not None else "").strip()
    if not text:
        return None
    if not text.isdigit():
        raise PendingError(f"{label}只能是数字")
    number = int(text)
    if number <= 0:
        raise PendingError(f"{label}必须是正整数")
    return number
def meta_id_of(meta: dict[str, Any], name: str) -> int | None:
    """读回已经规整过的 meta 里的主键：脏值当没填，绝不把比较炸掉。"""
    try:
        return int(meta.get(name)) if meta.get(name) not in (None, "") else None
    except (TypeError, ValueError):
        return None
def editor_slot(document: dict[str, Any]) -> dict[str, Any]:
    """录题插件在契约 extensions 里的私有格子（反向域名键，契约明文允许）。"""
    extensions = document.get("extensions")
    if not isinstance(extensions, dict):
        extensions = {}
        document["extensions"] = extensions
    slot = extensions.get(EDITOR_EXT_NAMESPACE)
    if not isinstance(slot, dict):
        slot = {}
        extensions[EDITOR_EXT_NAMESPACE] = slot
    return slot
__all__ = [
    "EDITOR_EXT_NAMESPACE",
    "META_ID_FIELDS",
    "META_ID_LABELS",
    "editor_slot",
    "meta_id",
    "meta_id_of",
]
