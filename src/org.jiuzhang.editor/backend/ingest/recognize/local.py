"""纯本地识别：自动切图给每个题块落一道显性占位壳。

PDF 一律按原卷扫描，正文由切图识别回填；这里不取文本层正文、不猜公式，
只负责留一道可对照题图补录的待审题。
"""

from __future__ import annotations

from typing import Any


def build_document(page_no: int, number: Any, asset_id: str, title: str) -> dict[str, Any]:
    """自动切图生成的一道待审题：显性占位，正文交切图识别填。"""
    from ..service import DEFAULT_DIFFICULTY

    label = str(number or "")
    return {
        "schema_version": "2.0",
        "type": "solution",
        "stem": "（自动切题：原卷第 %d 页第 %s 题，请对照题图录入题干与答案）"
                % (page_no, label or "?"),
        "difficulty": DEFAULT_DIFFICULTY,
        "source": {"question_no": label, "paper_title": title},
        "images": [{
            "id": asset_id,
            "role": "stem",
            "uri": "/static/uploads/" + asset_id + ".png",
        }],
    }
