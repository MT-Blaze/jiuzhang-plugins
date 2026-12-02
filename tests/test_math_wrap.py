"""编辑插件 ``math_wrap``：并列点列拆逗号、裸坐标整段包。

模块在包内以相对名存在，但插件仓的 ``backend`` 已被题库引擎占用，
这里用文件路径独立加载，避免包名冲突。
"""

from __future__ import annotations

import importlib.util
import sys
import unittest

from tests._bootstrap import PLUGIN_SOURCE_DIR

_MODULE_PATH = (
    PLUGIN_SOURCE_DIR / "org.jiuzhang.editor" / "backend" / "ingest"
    / "intake" / "math_wrap.py"
)
_SPEC = importlib.util.spec_from_file_location("editor_math_wrap", _MODULE_PATH)
assert _SPEC and _SPEC.loader
math_wrap = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = math_wrap
_SPEC.loader.exec_module(math_wrap)

_EXAM_ZH_PATH = (
    PLUGIN_SOURCE_DIR / "org.jiuzhang.editor" / "backend" / "ingest"
    / "intake" / "exam_zh.py"
)
_EXAM_SPEC = importlib.util.spec_from_file_location("editor_exam_zh", _EXAM_ZH_PATH)
assert _EXAM_SPEC and _EXAM_SPEC.loader
exam_zh = importlib.util.module_from_spec(_EXAM_SPEC)
sys.modules[_EXAM_SPEC.name] = exam_zh
_EXAM_SPEC.loader.exec_module(exam_zh)


class WrapTextTest(unittest.TestCase):
    def test_point_list_splits_top_level_commas(self) -> None:
        self.assertEqual(math_wrap.wrap_text("A, C, C_1, A_1"),
                         "$A$，$C$，$C_1$，$A_1$")
        self.assertEqual(math_wrap.wrap_text("C_1, M, O"),
                         "$C_1$，$M$，$O$")

    def test_bare_coordinates_are_wrapped_whole(self) -> None:
        for text in ("(1,2)", "(-1,3/2)", "(0,0)"):
            self.assertEqual(math_wrap.wrap_text(text), "$" + text + "$")

    def test_internal_commas_stay_inside_math(self) -> None:
        self.assertEqual(math_wrap.wrap_text("f(x,y)"), "$f(x,y)$")
        # 纯数字区间按保守口径留在正文，逗号同样不被拆开。
        self.assertEqual(math_wrap.wrap_text("[0,1]"), "[0,1]")
        self.assertEqual(math_wrap.wrap_text("(x,y)"), "$(x,y)$")

    def test_fullwidth_coordinate_source_folds_to_ascii(self) -> None:
        self.assertEqual(math_wrap.wrap_text("（1，2）"), "$(1,2)$")
        self.assertEqual(math_wrap.wrap_text("(1，2)"), "$(1,2)$")
        self.assertEqual(math_wrap.wrap_text("点（1，2）处"), "点$(1,2)$处")
        self.assertEqual(math_wrap.wrap_text("$（1，2）$"), "$(1,2)$")
        self.assertEqual(math_wrap.wrap_text("$x，y$"), "$x,y$")
        self.assertEqual(math_wrap.wrap_text(r"$\text{甲，乙}$"),
                         r"$\text{甲，乙}$")

    def test_sentence_punctuation_stays_outside_math(self) -> None:
        """公式收尾的句读移出公式并用全角；公式内逗号不被全角化。"""
        self.assertEqual(math_wrap.wrap_text("x=1."), "$x=1$。")
        self.assertEqual(math_wrap.wrap_text("x=1,"), "$x=1$，")
        self.assertEqual(math_wrap.wrap_text("$x=1$."), "$x=1$。")
        self.assertEqual(math_wrap.wrap_text("已知 $x=1$, 求 $y=2$"),
                         "已知 $x=1$， 求 $y=2$")
        self.assertEqual(math_wrap.wrap_text("$A, C, C_1, A_1$"),
                         "$A$，$C$，$C_1$，$A_1$")
        # 小写变量并列是公式本体语义，入库阶段不拆。
        self.assertEqual(math_wrap.wrap_text("$a, b$"), "$a, b$")

    def test_cjk_segment_wraps_coordinate_only(self) -> None:
        self.assertEqual(math_wrap.wrap_text("点(1,2)处"), "点$(1,2)$处")
        self.assertEqual(math_wrap.wrap_text("过点A和点B"), "过点$A$和点$B$")

    def test_adjacent_math_never_forms_double_dollar(self) -> None:
        for text in ("$a$(1,2)", "(1,2)$a$"):
            with self.subTest(text=text):
                self.assertNotIn("$$", math_wrap.wrap_text(text))

    def test_plain_prose_is_untouched(self) -> None:
        self.assertEqual(math_wrap.wrap_text("Hello, World"), "$Hello, World$")
        self.assertEqual(math_wrap.wrap_text("无公式"), "无公式")


class ApplyDocumentTest(unittest.TestCase):
    def test_stem_and_options_are_wrapped(self) -> None:
        document = {
            "stem": "已知点(1,2)",
            "options": [
                {"key": "A", "content": "A, C, C_1, A_1"},
                {"key": "B", "content": "(1,2)"},
            ],
        }
        math_wrap.apply_document(document)
        self.assertEqual(document["stem"], "已知点$(1,2)$")
        self.assertEqual(document["options"][0]["content"],
                         "$A$，$C$，$C_1$，$A_1$")
        self.assertEqual(document["options"][1]["content"], "$(1,2)$")

    def test_exam_zh_item_coordinate_option(self) -> None:
        """第2题 D 选项源码 ``\\item (1,2)``：剥 item 后整段包进 math。"""
        _stem, choices = exam_zh.choices_of(
            "题面\n\\begin{choices}\n"
            "\\item $A, C, C_1, A_1$\n"
            "\\item $C_1, M, O$\n"
            "\\item $f(x,y)$\n"
            "\\item (1,2)\n"
            "\\end{choices}")
        self.assertEqual(choices[-1], "(1,2)")
        self.assertEqual(math_wrap.wrap_text(choices[-1]), "$(1,2)$")


if __name__ == "__main__":
    unittest.main()
