"""编辑插件 ``math_wrap``：并列点列拆逗号、裸坐标整段包。

模块在包内以相对名存在，但插件仓的 ``backend`` 已被题库引擎占用，
这里用文件路径独立加载，避免包名冲突。
"""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest

from tests._bootstrap import PLUGIN_SOURCE_DIR

_MODULE_PATH = (
    PLUGIN_SOURCE_DIR / "org.jiuzhang.editor" / "backend" / "ingest"
    / "intake" / "math_wrap.py"
)
# math_wrap 内部按包内相对导入 tables，独立加载时补一个最小父包，
# 既保留插件仓包名冲突规避，又让 ``from . import tables`` 能解析。
_INTAKE_PACKAGE = "editor_ingest_intake"
if _INTAKE_PACKAGE not in sys.modules:
    _pkg = types.ModuleType(_INTAKE_PACKAGE)
    _pkg.__path__ = [str(_MODULE_PATH.parent)]
    sys.modules[_INTAKE_PACKAGE] = _pkg
_SPEC = importlib.util.spec_from_file_location(
    _INTAKE_PACKAGE + ".math_wrap", _MODULE_PATH)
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
        # 纯数字区间也按公式包，逗号留在公式内。
        self.assertEqual(math_wrap.wrap_text("[0,1]"), "$[0,1]$")
        self.assertEqual(math_wrap.wrap_text("(x,y)"), "$(x,y)$")

    def test_intervals_are_wrapped(self) -> None:
        for text in ("(0,1]", "[0,1]", "[a,b)", "(-∞,+∞)", "（0，1]"):
            with self.subTest(text=text):
                wrapped = math_wrap.wrap_text(text)
                self.assertTrue(wrapped.startswith("$") and wrapped.endswith("$"),
                                wrapped)
        self.assertEqual(math_wrap.wrap_text("区间(0,1]上"), "区间$(0,1]$上")
        self.assertEqual(math_wrap.wrap_text("（0，1]"), "$(0,1]$")
        # 单个端点、中文端点、三个端点都不算区间，原样不动。
        for text in ("[1]", "(甲,乙)", "(0,1,2]"):
            with self.subTest(text=text):
                self.assertEqual(math_wrap.wrap_text(text), text)

    def test_set_relations_are_wrapped(self) -> None:
        self.assertEqual(math_wrap.wrap_text("若x∈A且y∈B"), "若$x∈A$且$y∈B$")
        self.assertEqual(math_wrap.wrap_text("集合M∩N中"), "集合$M∩N$中")
        self.assertEqual(math_wrap.wrap_text("当x∈(0,1]时"), "当$x∈(0,1]$时")
        self.assertEqual(math_wrap.wrap_text("集合M中的元素-1"),
                         "集合$M$中的元素-1")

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


class RelationWrapTest(unittest.TestCase):
    """哈师大附中卷（B-002）：MinerU 原文漏包的关系式与函数记号补包。"""

    def test_equation_and_inequality_chains_are_wrapped(self) -> None:
        self.assertEqual(math_wrap.wrap_text("解得 a=2 或 a=-2（舍），"),
                         "解得 $a=2$ 或 $a=-2$（舍），")
        self.assertEqual(math_wrap.wrap_text("解得-1<x<3，"),
                         "解得$-1<x<3$，")
        self.assertEqual(math_wrap.wrap_text("不妨设 m < n，∵ 函数"),
                         "不妨设 $m < n$，∵ 函数")
        self.assertEqual(math_wrap.wrap_text("得到 x > 12 - x > 0，即"),
                         "得到 $x > 12 - x > 0$，即")
        self.assertEqual(math_wrap.wrap_text("设a>0且a≠1，"),
                         "设$a>0$且$a≠1$，")

    def test_function_relation_next_to_chinese_is_wrapped(self) -> None:
        # 中文紧贴公式也算边界：``得出f(x)=...的图象`` 整条关系式成式。
        self.assertEqual(math_wrap.wrap_text("得出f(x)=x-[x]的图象"),
                         "得出$f(x)=x-[x]$的图象")
        self.assertEqual(
            math_wrap.wrap_text("当$x∈[-2,-1)$时，f(x)=x-[x]=x+2，"),
            "当$x∈[-2,-1)$时，$f(x)=x-[x]=x+2$，")

    def test_bare_function_calls_and_subscripts_are_wrapped(self) -> None:
        self.assertEqual(math_wrap.wrap_text("由图知，f(x)的值域"),
                         "由图知，$f(x)$的值域")
        self.assertEqual(math_wrap.wrap_text("求C_1与A_1的距离"),
                         "求$C_1$与$A_1$的距离")
        self.assertEqual(math_wrap.wrap_text("由sin(2x)的周期"),
                         "由$sin(2x)$的周期")

    def test_relation_wrap_is_idempotent(self) -> None:
        sample = ("【详解】当$x∈[-2,-1)$时，f(x)=x-[x]=x+2，"
                  "由图知，f(x)的值域为$[0,1)$，所以选项$A$正确.")
        once = math_wrap.wrap_text(sample)
        self.assertIn("$f(x)=x-[x]=x+2$", once)
        self.assertIn("$f(x)$的值域", once)
        self.assertNotIn("$$", once)
        self.assertEqual(math_wrap.wrap_text(once), once)

    def test_chinese_narrative_is_not_wrapped(self) -> None:
        for text in (
            "利用“高斯函数”的定义，对各个选项分析判断，即可求解.",
            "函数的定义域为全体实数，值域为全体实数.",
            "详见附录(第3页)，答案见说明.",
            "这个单词是apple，不是fruit.",
        ):
            with self.subTest(text=text):
                self.assertEqual(math_wrap.wrap_text(text), text)

    def test_bare_lowercase_variable_is_wrapped(self) -> None:
        """B-010 Q19：中文叙述里孤立的小写变量也要成式（求 m 的取值范围）。"""
        self.assertEqual(
            math_wrap.wrap_text("是真命题，求 m 的取值范围；"),
            "是真命题，求 $m$ 的取值范围；")
        self.assertEqual(math_wrap.wrap_text("（1）求 a 的值及函数的定义域；"),
                         "（1）求 $a$ 的值及函数的定义域；")
        self.assertEqual(math_wrap.wrap_text("这个单词是apple，不是fruit."),
                         "这个单词是apple，不是fruit.", "英文单词里的字母不碰")

    def test_existing_math_spans_are_untouched(self) -> None:
        for text in (r"$f(x) = x - [x]$", r"$x∈[-2,-1)$",
                     r"$a^{2}=4$", r"$\log_{a}(1+x)$"):
            with self.subTest(text=text):
                self.assertEqual(math_wrap.wrap_text(text), text)

    def test_image_blocks_are_never_wrapped(self) -> None:
        r"""题干图块不是公式：Markdown 图片 / 占位 / <img> 一个字符都不许包。"""
        for text in (
            r"@@JZOIMG0@@\paren",
            "![](/static/pending/pimg_x.jpg)",
            r"@@JZOIMG1@@" + "\n\n" + r"![](/static/pending/pimg_y.jpg)\paren",
            "如图 <img src=\"/static/pending/pimg_z.jpg\">",
        ):
            with self.subTest(text=text):
                self.assertEqual(math_wrap.wrap_text(text), text)

    def test_wrapped_image_math_is_unwrapped(self) -> None:
        r"""旧链路误包 ``$![](path)$``：入库前剥掉定界符，按图块交给渲染层。"""
        self.assertEqual(
            math_wrap.wrap_text(r"$![](/static/pending/pimg_x.jpg)$"),
            "![](/static/pending/pimg_x.jpg)")
        self.assertEqual(
            math_wrap.wrap_text(r"$![](/static/pending/pimg_x.jpg)$\paren"),
            r"![](/static/pending/pimg_x.jpg)\paren")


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

    def test_solution_is_wrapped(self) -> None:
        document = {
            "stem": "已知集合",
            "options": [],
            "solution": "集合M中的元素-1在集合N中没有对应，所以 x∈(0,1] 上恒成立。",
        }
        changed = dict(document)
        math_wrap.apply_document(document)
        self.assertNotEqual(document["solution"], changed["solution"])
        self.assertIn("$M$", document["solution"])
        self.assertIn("$N$", document["solution"])
        self.assertIn("$x∈(0,1]$", document["solution"])
        # 已有公式段不重复包。
        math_wrap.apply_document(document)
        self.assertEqual(document["solution"], math_wrap.wrap_text(document["solution"]))

    def test_answer_and_solution_commands_are_wrapped(self) -> None:
        """答案栏与解析是公式清单：裸 ``\\frac`` / ``\\tan`` 也必须成式。"""
        document = {
            "stem": "已知函数",
            "answer": {"kind": "text", "content": r"\frac{1}{2}",
                       "final": r"\frac{1}{2}"},
            "solution": r"(1) m=\frac{4}{5},\tan\alpha=\frac{3}{4} "
                        r"(2) \sin2\alpha=\frac{24}{25},\cos2\alpha=\frac{7}{25}",
        }
        math_wrap.apply_document(document)
        self.assertEqual(document["answer"]["content"], r"$\frac{1}{2}$")
        self.assertEqual(document["answer"]["final"], r"$\frac{1}{2}$")
        self.assertEqual(
            document["solution"],
            r"(1) $m=\frac{4}{5},\tan\alpha=\frac{3}{4}$ "
            r"(2) $\sin2\alpha=\frac{24}{25},\cos2\alpha=\frac{7}{25}$")
        # 第二次必须逐字不变；已有公式段不许再包一层。
        once = dict(document)
        math_wrap.apply_document(document)
        self.assertEqual(document["answer"], once["answer"])
        self.assertEqual(document["solution"], once["solution"])

    def test_solution_commands_next_to_chinese_are_wrapped(self) -> None:
        text = (r"(1) f(x)=2\sin(2x+\frac{\pi}{6}) "
                r"(2) 周期\pi，\left[-\frac{\pi}{3}+k\pi,\frac{\pi}{6}+k\pi\right],k\in Z "
                r"(3) 最大值2")
        self.assertEqual(
            math_wrap.wrap_math_text(text),
            r"(1) $f(x)=2\sin(2x+\frac{\pi}{6})$ "
            r"(2) 周期$\pi$，$\left[-\frac{\pi}{3}+k\pi,\frac{\pi}{6}+k\pi\right],k\in Z$ "
            r"(3) 最大值2")

    def test_choice_answer_and_protected_slots_are_left_alone(self) -> None:
        document = {
            "answer": {"kind": "choice", "choice_keys": ["A"], "final": "A"},
            "solution": r"作答位 \paren 与 \fillin 不是公式",
        }
        math_wrap.apply_document(document)
        self.assertEqual(document["answer"]["final"], "A")
        self.assertEqual(document["solution"],
                         r"作答位 \paren 与 \fillin 不是公式")

    def test_math_field_keeps_image_and_slot_tokens(self) -> None:
        self.assertEqual(
            math_wrap.wrap_math_text(r"![](/static/pending/a.jpg)\paren"),
            r"![](/static/pending/a.jpg)\paren")
        self.assertEqual(
            math_wrap.wrap_math_text(r"$![](/static/pending/a.jpg)$\paren"),
            r"![](/static/pending/a.jpg)\paren")

    def test_unbalanced_text_command_is_left_alone(self) -> None:
        # ``\text{中文}`` 被中文边界切开，半块花括号不配平，宁可原样也不包坏。
        text = r"所以 \text{当且仅当} 成立"
        self.assertEqual(math_wrap.wrap_math_text(text), text)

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

    def test_stray_dollar_does_not_double_following_inline_math(self) -> None:
        """B-010 Q19：落单 ``$`` 不得把后续行内公式的定界符错配成 ``$$…$$``。"""
        text = (
            "结合上问可知$:\n\n"
            "$-2 < 2m < 1$ 或 $-2 < m + 1 < 1$，\n\n"
            "所以 $-1 \\lt m \\lt \\dfrac{1}{2}$ 或 $-3 \\lt m \\lt 0$"
        )
        out = math_wrap.wrap_math_text(text)
        self.assertNotIn("$$-2", out, "行内公式不许被错包成块公式：" + out)
        self.assertNotIn("$$-1", out, "行内公式不许被错包成块公式：" + out)
        self.assertIn("$-2 < 2m < 1$ 或 $-2 < m + 1 < 1$", out)
        self.assertEqual(math_wrap.wrap_math_text(out), out, "必须幂等")

    def test_punctuation_around_existing_math_stays_outside_dollars(self) -> None:
        """B-082 Q21：已有公式之间的「，DB = 3，」句读不能被包进 $...$。

        旧行为包成 ``$CD = \\frac{3}{5}$ $，DB = 3，$``，``$ $，`` 被后续定界修补
        误合并后少一个 ``$``，后面整句公式错位。
        """
        raw = ("已知点 C, D 为线段 AB 上的点，点 P 为 A, B 所在平面内任意一点，"
               "AC = 1， $CD = \\frac{3}{5}$ ，DB = 3， $\\angle APC = \\angle DPB$")
        out = math_wrap.wrap_text(raw)
        self.assertIn("$DB = 3$", out, "DB = 3 必须成对包进 $...$：" + out)
        self.assertNotIn("$，DB", out, "全角逗号不能被包进公式：" + out)
        self.assertNotIn("$ $，", out, "不能拼出相邻的 $ $，让定界修补配错：" + out)
        self.assertEqual(out.count("$") % 2, 0, "$ 必须成对：" + out)
        # 第二遍把紧贴公式的 ASCII 逗号折成全角，之后稳定。
        out = math_wrap.wrap_text(out)
        self.assertIn("$CD = \\frac{3}{5}$ ，$DB = 3$， $\\angle APC = \\angle DPB$", out)
        self.assertEqual(math_wrap.wrap_text(out), out, "二遍后必须幂等")

    def test_math_field_wrap_never_crosses_newline(self) -> None:
        """原始 MinerU 文本里裸式子逐行出现：行内 $ 绝不跨行包，不能造出落单 $。"""
        raw = ("结合上问可知:\n\n"
               "-2 < 2m < 1 或 -2 < m + 1 < 1，\n\n"
               "所以 $-1 \\lt m \\lt \\frac{1}{2}$ 或 $-3 \\lt m \\lt 0$")
        out = math_wrap.wrap_math_text(raw)
        self.assertIn("结合上问可知:\n\n$-2 < 2m < 1$ 或 $-2 < m + 1 < 1$，", out)
        self.assertNotIn("$:", out, "冒号不许被卷进跨行公式：" + out)
        for line in out.splitlines():
            if line.strip() and "$$" not in line:
                self.assertEqual(line.count("$") % 2, 0, "每行 $ 必须成对：" + line)
        self.assertEqual(math_wrap.wrap_math_text(out), out, "必须幂等")

    def test_two_rt_triangle_mentions_never_form_double_dollar_or_swallow_lines(self) -> None:
        """两处 ``Rt$\\triangle`` 不得拼出相邻 ``$$``，也不能被二次配对吞掉中间行。"""
        raw = ("在 Rt$\\triangle ADE$ 中，设 $x=1$。\n\n"
               "在 Rt$\\triangle ABH$ 中，设 $y=2$。")
        out = math_wrap.wrap_math_text(raw)
        self.assertNotIn("$$", out, out)
        self.assertNotIn("$Rt$\\triangle", out, "不能留下三个 $ 的断公式：" + out)
        self.assertEqual(out.count("\n"), raw.count("\n"), "段落换行不能被吞：" + out)
        self.assertIn("$\\triangle ADE$", out)
        self.assertIn("$\\triangle ABH$", out)
        for line in out.splitlines():
            if line.strip():
                self.assertEqual(line.count("$") % 2, 0, "每行 $ 必须成对：" + line)
        self.assertEqual(math_wrap.wrap_math_text(out), out, "必须幂等")

    def test_single_rt_triangle_does_not_form_adjacent_double_dollar(self) -> None:
        out = math_wrap.wrap_math_text("在 Rt$\\triangle PBE$ 中， $PE=\\sqrt{1-x^{2}}$ ，")
        self.assertNotIn("$$", out, out)
        self.assertNotIn("$Rt$\\triangle", out, out)
        self.assertEqual(out.count("$") % 2, 0, out)
        self.assertEqual(math_wrap.wrap_math_text(out), out, "必须幂等")

    def test_normalized_roman_labels_are_not_wrapped_back_into_math(self) -> None:
        """已归一的小问标号 ``（Ⅰ）`` 是纯正文，段落包裹与解析包裹都不许再包回 $...$。"""
        cases = {
            "（Ⅰ）A = 2": "（Ⅰ）$A = 2$",
            "（Ⅰ）若 A = 2": "（Ⅰ）若 $A = 2$",
            "（Ⅰ）A, B": "（Ⅰ）$A$，$B$",
            "（Ⅰ）求角 $A$": "（Ⅰ）求角 $A$",
            "（Ⅰ） 5 （Ⅱ）": "（Ⅰ） 5 （Ⅱ）",
            "（Ⅰ） $\\dfrac{4}{5}$ （Ⅱ） $\\dfrac{2}{5}$":
                "（Ⅰ） $\\dfrac{4}{5}$ （Ⅱ） $\\dfrac{2}{5}$",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                wrapped = math_wrap.wrap_text(source)
                self.assertEqual(wrapped, expected)
                self.assertNotIn("$（Ⅰ）", wrapped)
                self.assertNotIn("$（Ⅱ）", wrapped)
                self.assertEqual(math_wrap.wrap_math_text(source), expected)
                self.assertEqual(math_wrap.wrap_text(expected), expected)
                self.assertEqual(math_wrap.wrap_math_text(expected), expected)


if __name__ == "__main__":
    unittest.main()
