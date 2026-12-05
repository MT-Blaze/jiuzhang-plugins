"""批次公共元数据的「字典主键」口径：解析、留痕与题目文档里的落脚点。

从 ``rules.py`` 拆出的同目录兄弟文件（AGENTS §9 的 550 行红线）：
rules.py 管「元数据怎么拼」，这里只管「字典 ID 怎么收、往哪放」。

两句口径：
- **ID 只收正整数**：录题端选中字典行时带上主键，带了不合规就当场拦下，绝不猜；
- **source 放不下的 ID 走 extensions**：契约的 ``source`` 字段集是封闭的，
  多一个键整题就「同步后不合契约」被静默跳过；字典主键与考试层级一律落进
  契约明文允许的 ``extensions["org.jiuzhang.editor"]``，一个字都不丢。
"""

from __future__ import annotations

from typing import Any

from ..db import PendingError

# 公共元数据里的整数字典主键：录题端选中字典行时把主键一并带来，后端优先认它。
# 老草稿只带名字（没有这些键），走 rules.normalize_batch_meta 里的名字回退。
# 学校 ID 是 ``sch_xxx`` 字符串（与题目文档同一个号），所以不在这张整数表里。
META_ID_FIELDS = (
    "region_id", "exam_level_id", "exam_type_id",
    "subject_id", "grade_id", "exam_org_id",
)
META_ID_LABELS = {
    "region_id": "参考地区编号",
    "exam_level_id": "考试层级编号",
    "exam_type_id": "考试类型编号",
    "subject_id": "学科编号",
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
