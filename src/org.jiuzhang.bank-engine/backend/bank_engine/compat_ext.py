"""契约 extensions ⇄ ``question_extensions`` 行的编解码。

每个反向域名命名空间是一组行；对象按键展开、数组按下标展开、空容器留一行标记，
因此任意嵌套都能无 JSON 文本列地原样往返。内部命名空间（答案/来源/分类快照）
由兼容层专用，读取题目 ``extensions`` 时不外泄给调用方。
"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable

EXT_GRADE_KEY = "org.jiuzhang.core-bank.grade"
EXT_TAXONOMY_KEY = "org.jiuzhang.core-bank.taxonomy"
EXT_IMAGES_KEY = "org.jiuzhang.core-bank.images"
EXT_TAGS_KEY = "org.jiuzhang.core-bank.tags"
EXT_MIGRATION_KEY = "org.jiuzhang.core-bank.migration"
# 录题插件的私有命名空间：模块 / 卷别等题干级字段在 v18 有独立列之前先落这里。
EXT_EDITOR_KEY = "org.jiuzhang.editor"

ANSWER_NS = "org.jiuzhang.bank-engine.answer"
SOURCE_NS = "org.jiuzhang.bank-engine.source"
SOURCES_NS = "org.jiuzhang.bank-engine.sources"
TAXONOMY_NS = "org.jiuzhang.bank-engine.taxonomy"
# 读侧派生元信息（模块 / 卷别 / 引用次数 / 题源）：根部只放契约白名单字段，
# 这些放扩展里回显；内部命名空间保证它们不会被回写进 question_extensions。
ENGINE_NS = "org.jiuzhang.bank-engine"
INTERNAL_NAMESPACES = frozenset(
    {ANSWER_NS, SOURCE_NS, SOURCES_NS, TAXONOMY_NS, ENGINE_NS}
)

REVIEW_FLAGS = (
    "answer_absent",
    "answer_region_empty",
    "type_manual_review",
    "structure_conflict",
    "topic_unmapped",
    "needs_conclusion",
    "solution_absent",
)

EXTENSION_LABELS = {
    EXT_GRADE_KEY: "年级",
    EXT_TAXONOMY_KEY: "教材章节",
    EXT_IMAGES_KEY: "配图",
    EXT_TAGS_KEY: "知识点标签",
    EXT_MIGRATION_KEY: "迁移标记",
    EXT_EDITOR_KEY: "录题插件私有数据",
    ENGINE_NS: "引擎派生元信息",
    "org.jiuzhang.legacy": "旧库还原数据",
}


def _escape(key: str) -> str:
    return str(key).replace("\\", "\\\\").replace(".", "\\.")


def _split(path: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    escaped = False
    for char in path:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ".":
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    parts.append("".join(current))
    return parts


def flatten(value: Any, prefix: str = "") -> list[tuple[str, str, str]]:
    """把一个扩展值展开成 (点分键, 类型, 文本值) 行。"""
    rows: list[tuple[str, str, str]] = []

    def walk(item: Any, path: str) -> None:
        if isinstance(item, dict):
            if not item:
                rows.append((path, "dict", ""))
            for key in sorted(item):
                child = f"{path}.{_escape(key)}" if path else _escape(key)
                walk(item[key], child)
        elif isinstance(item, (list, tuple)):
            if not item:
                rows.append((path, "list", ""))
            for index, child_item in enumerate(item):
                child = f"{path}.{index}" if path else str(index)
                walk(child_item, child)
        elif isinstance(item, bool):
            rows.append((path, "bool", "1" if item else "0"))
        elif isinstance(item, int):
            rows.append((path, "int", str(item)))
        elif isinstance(item, float):
            rows.append((path, "float", repr(item)))
        elif item is None:
            rows.append((path, "null", ""))
        else:
            rows.append((path, "str", str(item)))

    walk(value, prefix)
    return rows


def _scalar(kind: str, text: str | None) -> Any:
    if kind == "bool":
        return text == "1"
    if kind == "int":
        return int(text or 0)
    if kind == "float":
        return float(text or 0)
    if kind == "null":
        return None
    return text if text is not None else ""


def unflatten(rows: Iterable[tuple[str, str, str]]) -> Any:
    """把行还原成对象/数组；根级单值用空键表示。

    行按 ``ext_key`` 字典序取回，数组下标因此可能是乱序的：叶子落位前先把
    列表补齐，绝不让 ``choice_keys.10`` 撞出越界。
    """
    items = list(rows)
    if not items:
        return {}
    if len(items) == 1 and items[0][0] == "":
        kind = items[0][1]
        return {} if kind == "dict" else [] if kind == "list" else _scalar(kind, items[0][2])
    paths = [_split(path) for path, _, _ in items if path]
    root: Any = [] if paths and paths[0][0].isdigit() else {}
    for (path, kind, text), parts in zip(
        (item for item in items if item[0]), paths
    ):
        if path == "":
            continue
        node = root
        for index, part in enumerate(parts):
            last = index == len(parts) - 1
            if isinstance(node, list):
                key = int(part) if part.isdigit() else part
                if isinstance(key, int):
                    while len(node) <= key:
                        node.append(None)
            else:
                key = part
            if last:
                node[key] = ({} if kind == "dict" else []) if kind in ("dict", "list")                     else _scalar(kind, text)
                break
            next_is_index = parts[index + 1].isdigit()
            if isinstance(node, dict):
                if key not in node or not isinstance(node[key], (dict, list)):
                    node[key] = [] if next_is_index else {}
                node = node[key]
            else:
                child = node[key]
                if not isinstance(child, (dict, list)):
                    node[key] = [] if next_is_index else {}
                node = node[key]
    return root


def replace_namespace(conn: sqlite3.Connection, question_id: str, namespace: str, value: Any) -> None:
    conn.execute(
        "DELETE FROM question_extensions WHERE question_id = ? AND namespace = ?",
        (question_id, namespace),
    )
    rows = [(question_id, namespace, key, kind, text) for key, kind, text in flatten(value)]
    if rows:
        conn.executemany(
            "INSERT INTO question_extensions "
            "(question_id, namespace, ext_key, ext_type, ext_value) VALUES (?, ?, ?, ?, ?)",
            rows,
        )


def drop_namespace(conn: sqlite3.Connection, question_id: str, namespace: str) -> None:
    conn.execute(
        "DELETE FROM question_extensions WHERE question_id = ? AND namespace = ?",
        (question_id, namespace),
    )


def replace_client_extensions(conn: sqlite3.Connection, question_id: str, extensions: Any) -> None:
    """整组替换调用方扩展；内部命名空间不动。"""
    marks = ",".join("?" for _ in INTERNAL_NAMESPACES)
    conn.execute(
        "DELETE FROM question_extensions WHERE question_id = ? AND namespace NOT IN (" + marks + ")",
        (question_id, *sorted(INTERNAL_NAMESPACES)),
    )
    if not isinstance(extensions, dict):
        return
    for namespace, value in extensions.items():
        if namespace in INTERNAL_NAMESPACES:
            continue
        replace_namespace(conn, question_id, str(namespace), value)


def load_extensions(
    conn: sqlite3.Connection, question_id: str, *, include_internal: bool = False
) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT namespace, ext_key, ext_type, ext_value FROM question_extensions "
        "WHERE question_id = ? ORDER BY namespace, ext_key",
        (question_id,),
    ).fetchall()
    grouped: dict[str, list[tuple[str, str, str]]] = {}
    for row in rows:
        namespace = str(row["namespace"])
        if not include_internal and namespace in INTERNAL_NAMESPACES:
            continue
        grouped.setdefault(namespace, []).append(
            (str(row["ext_key"]), str(row["ext_type"]), str(row["ext_value"] or ""))
        )
    return {namespace: unflatten(items) for namespace, items in grouped.items()}


def namespace_value(conn: sqlite3.Connection, question_id: str, namespace: str) -> Any:
    rows = conn.execute(
        "SELECT ext_key, ext_type, ext_value FROM question_extensions "
        "WHERE question_id = ? AND namespace = ? ORDER BY ext_key",
        (question_id, namespace),
    ).fetchall()
    if not rows:
        return None
    return unflatten([(str(row["ext_key"]), str(row["ext_type"]), str(row["ext_value"] or ""))
                      for row in rows])


def volume_code_of(extensions: Any) -> str:
    """卷别没有独立列：录题插件把卷别落在自己的扩展命名空间里，读回时取回。"""
    if not isinstance(extensions, dict):
        return ""
    editor = extensions.get(EXT_EDITOR_KEY)
    if isinstance(editor, dict):
        value = str(editor.get("volume_code") or "").strip()
        if value:
            return value[:64]
    for value in extensions.values():
        if isinstance(value, dict) and value.get("volume_code"):
            return str(value["volume_code"]).strip()[:64]
    return ""


def put_engine_meta(extensions: dict[str, Any], *, module_name: str = "",
                    module_code: str = "", module_id: Any = None,
                    volume_code: str = "", usage_count: int = 0,
                    source_kind: str = "") -> None:
    """模块 / 卷别 / 引用次数 / 题源：契约根部不收，放 ENGINE_NS 扩展里回显（不落库）。"""
    meta: dict[str, Any] = {"module": module_name, "module_code": module_code,
                            "volume_code": volume_code,
                            "usage_count": int(usage_count), "source_kind": source_kind}
    if module_id is not None:
        meta["module_id"] = int(module_id)
    extensions[ENGINE_NS] = meta
    # 录题插件仍从自己的命名空间回显模块 / 卷别：缺哪项补哪项，绝不覆盖原值。
    editor = extensions.get(EXT_EDITOR_KEY)
    editor = dict(editor) if isinstance(editor, dict) else {}
    for key, value in (("module_code", module_code), ("volume_code", volume_code)):
        if value and not editor.get(key):
            editor[key] = value
    if editor:
        extensions[EXT_EDITOR_KEY] = editor


def flags_of(conn: sqlite3.Connection, question_id: str) -> list[str]:
    value = namespace_value(conn, question_id, EXT_MIGRATION_KEY)
    if not isinstance(value, dict):
        return []
    flags = value.get("flags")
    return [str(item) for item in flags] if isinstance(flags, list) else []


__all__ = [
    "ANSWER_NS",
    "ENGINE_NS",
    "EXTENSION_LABELS",
    "EXT_EDITOR_KEY",
    "EXT_GRADE_KEY",
    "EXT_IMAGES_KEY",
    "EXT_MIGRATION_KEY",
    "EXT_TAGS_KEY",
    "EXT_TAXONOMY_KEY",
    "INTERNAL_NAMESPACES",
    "REVIEW_FLAGS",
    "SOURCE_NS",
    "SOURCES_NS",
    "TAXONOMY_NS",
    "drop_namespace",
    "flags_of",
    "flatten",
    "load_extensions",
    "namespace_value",
    "put_engine_meta",
    "replace_client_extensions",
    "replace_namespace",
    "unflatten",
    "volume_code_of",
]
