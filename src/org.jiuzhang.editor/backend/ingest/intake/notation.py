"""回填链的记号标准清洗：**只读**，绝不把整卷回填变成字典的写来源。

记号标准字典（``app.core.content.latex_norm`` 的 ``clean``）在写路上会把认不得的
命令登记进开集（``record_unknown`` 落库、hit+1）。回填是批量读改写，不能顺手往字典里
灌候选，所以这里自己拼合并字典——闭集（或静态兜底）＋开集 confirmed，再按同一口径做
传递闭包，保证一遍收敛；关系不等号的字符写法（``>``/``≥``）另取同一组当前默认命令。
然后交 ``latex_style_dict.clean_for_write`` 按命令切词改写。
两把尺子里用的是**写库那把**（保守：不动 ``\\left``/``\\right``、原有正文空格不动）。

库没初始化（``rewrite_aliases()`` / ``glyph_aliases()`` 回 None）时回落到静态表
``SYMBOL_ALIASES`` / ``SYMBOL_GLYPHS``，新装也不断档；库读坏了同样回落，
绝不拖垮整卷回填。

合并字典按 ``latex_norm`` 的写代数缓存：老师改过默认变体，下一次回填立即生效。
"""

from __future__ import annotations

from typing import Any

from jzo_plugin_sdk.content import latex_norm, latex_style_dict

__all__ = ["aliases", "clean", "symbols"]

# 只缓存「代数 → 合并字典 / 字符写法」这一层；代数为空（读不到）时逐次现算，
# 绝不拿旧表充数。
_CACHE: dict[str, Any] = {"generation": None, "aliases": {},
                          "symbols_generation": None, "symbols": {}}


def _generation() -> int | None:
    """``latex_norm`` 的写代数：任何写口提交后 +1；取不到就放弃缓存。"""
    counter = getattr(latex_norm, "_GENERATION", None)
    if isinstance(counter, (list, tuple)) and counter:
        return int(counter[0])
    return None


def aliases() -> dict[str, str]:
    """闭集（或静态兜底）＋开集 confirmed 的合并字典，已做传递闭包。"""
    generation = _generation()
    if generation is not None and _CACHE["generation"] == generation:
        return _CACHE["aliases"]
    try:
        closed = latex_norm.rewrite_aliases()
        merged = dict(latex_style_dict.SYMBOL_ALIASES if closed is None else closed)
        merged.update(latex_norm.confirmed_corrections())
    except Exception:  # noqa: BLE001 - 字典库读坏了退回静态表，回填不能因此中断
        merged = dict(latex_style_dict.SYMBOL_ALIASES)
        generation = None
    for key in list(merged):
        seen, target = {key}, merged[key]
        while target in merged and target not in seen:
            seen.add(target)
            target = merged[target]
        merged[key] = target
    if generation is not None:
        _CACHE["generation"] = generation
        _CACHE["aliases"] = merged
    return merged


def symbols() -> dict[str, str]:
    """关系不等字符写法→闭集当前默认命令名；库空/读坏回落静态表。"""
    generation = _generation()
    cached = _CACHE.get("symbols")
    if (generation is not None and _CACHE.get("symbols_generation") == generation
            and cached is not None):
        return cached
    try:
        closed = latex_norm.glyph_aliases()
        glyphs = dict(closed or latex_style_dict.SYMBOL_GLYPHS)
    except Exception:  # noqa: BLE001 - 字典库读坏了退回静态表，回填不能因此中断
        glyphs = dict(latex_style_dict.SYMBOL_GLYPHS)
        generation = None
    if generation is not None:
        _CACHE["symbols_generation"] = generation
        _CACHE["symbols"] = glyphs
    return glyphs


def clean(text: Any) -> str:
    """洗一遍：只改数学段内的等价写法，正文与 ``\\text{}`` 里一个字不动。

    幂等（洗两遍与洗一遍逐字相同），不写库、不登记 unknown。
    """
    if not isinstance(text, str):
        return ""
    if not text:
        return text
    # 结构归一（分段函数 cases、数集粗体 mathbf）与底座同一口径；
    # 这里是纯函数，不读写字典库，回填链仍然只读。
    text = latex_norm.normalize_notation(text)
    return latex_style_dict.clean_for_write(text, aliases(), symbols())["text"]
