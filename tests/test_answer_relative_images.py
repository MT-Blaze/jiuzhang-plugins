"""答案页回填残留相对图片引用清理（B-040 Q1 回归）。

MinerU 整卷 Markdown 的答案区会带 ``![](images/<hash>.jpg)``；答案页回填只拿得到
Markdown 原文、拿不到结果包图片字节，这类相对路径不能落盘，必须从解析正文里摘掉，
否则前端会渲染成「（配图未落盘）」。已托管地址（/static、asset://）与外链保留。

运行：.venv/Scripts/python.exe -m unittest tests.test_answer_relative_images
"""

from __future__ import annotations

import importlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EDITOR_BACKEND = REPO_ROOT / "src" / "org.jiuzhang.editor" / "backend"
OPERATOR_ROOT = REPO_ROOT.parent / "jiuzhang-operator"
for _path in (OPERATOR_ROOT,):
    if str(_path) not in sys.path:
        sys.path.append(str(_path))
if "jzo_editor_backend" not in sys.modules:
    _pkg = types.ModuleType("jzo_editor_backend")
    _pkg.__path__ = [str(EDITOR_BACKEND)]
    sys.modules["jzo_editor_backend"] = _pkg

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-answer-relimg-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

answer_join = importlib.import_module("jzo_editor_backend.ingest.answer_join")


def _item(number: int, kind: str = "solution") -> dict:
    document = {"stem": "题干 %d" % number, "type": kind,
                "source": {"question_no": str(number)}}
    return {"id": "p%d" % number, "page_no": 1, "origin": "ingest.auto_split",
            "assets": [], "question": document}


class AnswerRelativeImageTest(unittest.TestCase):
    def test_strip_removes_relative_markdown_and_html_images(self) -> None:
        text = "正文\n![](images/a.jpg)\n<img src='images/b.jpg'> 尾"
        cleaned = answer_join.strip_relative_images(text)
        self.assertNotIn("images/", cleaned)
        self.assertIn("正文", cleaned)
        self.assertIn("尾", cleaned)

    def test_strip_keeps_landed_and_external_refs(self) -> None:
        text = ("解析 ![](/static/pending/pimg_01.png) 与 "
                "![](asset://img_sol_1_0) 以及 ![](https://example.com/a.png)")
        self.assertEqual(answer_join.strip_relative_images(text), text)

    def test_answer_backfill_drops_unlanded_image_from_solution(self) -> None:
        items = [_item(1)]
        solution = ("根据存在量词命题的否定是全称量词命题判断即可。\n\n"
                    "![](images/fb815e4d43d38fdf8118fce9e85739c017847db1b42d3f03cb087b2b488efd6b.jpg)\n\n"
                    "故选：D.")
        plan = answer_join.plan(items, [{"no": 1, "solution": solution}], [])
        answer_join.apply(items, plan, [])
        written = items[0]["question"]["solution"]
        self.assertIn("存在量词命题", written)
        self.assertNotIn("images/", written)
        self.assertNotIn("fb815e4d", written)


if __name__ == "__main__":
    unittest.main()
