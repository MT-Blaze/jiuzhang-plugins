"""工作区级组卷配置与「我的模板」存储（``paper_gen_config.toml``）。"""

from __future__ import annotations

from typing import Any

from jzo_plugin_sdk import state as sdk_state

from . import runtime
from .normalize import normalize_config, normalize_config_document, normalize_template


def _empty_document() -> dict[str, Any]:
    return normalize_config_document({
        "active_template_id": "",
        "templates": [],
        "current": {},
        "output": {"default_view": "edit", "default_mode": "student"},
    })


def load_document() -> dict[str, Any]:
    path = runtime.config_path()
    configured = path.is_file()
    raw = sdk_state.load_table(path, {})
    if not isinstance(raw, dict) or not raw:
        document = _empty_document()
        document["configured"] = configured
        return document
    templates: list[dict[str, Any]] = []
    raw_templates = raw.get("templates")
    if isinstance(raw_templates, list):
        seen: set[str] = set()
        for item in raw_templates[:60]:
            try:
                template = normalize_template(item)
            except ValueError:
                continue
            if template["id"] in seen:
                continue
            seen.add(template["id"])
            templates.append(template)
    output_raw = raw.get("output") if isinstance(raw.get("output"), dict) else {}
    active = str(raw.get("active_template_id") or "").strip()[:64]
    try:
        current = normalize_config(raw.get("current"), fallback_type="exam")
    except Exception:  # noqa: BLE001 - 旧/坏文件回默认，不让组卷打不开
        current = normalize_config({}, fallback_type="exam")
    return {
        "version": 1,
        "configured": configured,
        "active_template_id": active,
        "templates": templates,
        "current": current,
        "output": {
            "default_view": output_raw.get("default_view") if output_raw.get(
                "default_view") in ("edit", "pdf") else "edit",
            "default_mode": output_raw.get("default_mode") if output_raw.get(
                "default_mode") in ("student", "inplace", "explain", "answers", "sheet")
            else "student",
        },
    }


def save_document(payload: Any) -> dict[str, Any]:
    document = normalize_config_document(payload)
    sdk_state.save(runtime.config_path(), document)
    return load_document()


__all__ = ["load_document", "save_document"]
