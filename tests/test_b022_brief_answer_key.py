# -*- coding: utf-8 -*-
r"""B-022 类型试卷回归：答案页标题带月份前缀时正确截断，简明答案页只填答案。

病象：
1. 整卷 Markdown 的答案区标题是「## 10月月考答案」，旧 ``_ANSWER_TITLE_RE``
   用 ``(?!\d)`` 把带数字前缀的标题挡掉，答案区整段被并进第 20 题题干；
2. 答案区没有【解析】【详解】标记，解答题 17～20 的简明答案被当成无标记解析
   或被丢弃，回填不了答案。

这里钉住：答案区从标题处截断、第 20 题题干不再吞答案；17～20 的简明答案落
answer（answer_only=True）、不伪造解析；选择题/填空题速查表照常解析。
只读内存文本，不读不写生产库。
"""

from __future__ import annotations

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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-b022-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.recognize import mineru_whole  # noqa: E402
from jzo_editor_backend.ingest.intake import solutions  # noqa: E402

B022_MARKDOWN = """## 第Ⅱ卷

20. 已知定义域为 R 的函数 f(x) 满足 f(x+1)=x^2+2(1-a)x-3a+2.
(Ⅰ) 求函数 f(x) 的解析式；
(II) 若对任意的 a ∈ [-3,-2]，都有 f(x) < 0 恒成立，求实数 x 的取值范围。

## 10月月考答案

1.C 2.B 3.A 4.C 5.D 6.A 7.C

8.B

9.AC 10.BD 11.ABD 12.BC

13.1 14. m<-1/3

17. (1) [5, 11/2] [4,7) (2) (3,4)∪(4,+∞)

18. (1) [1, +∞) (2) [0, 1]

![](images/qr.jpg)

19.略

20. (1) f(x)=x^2-2ax+a+1 (2) (-3,-1) (3) (-∞,-1)∪[0,+∞)
"""


class BriefAnswerKeyTest(unittest.TestCase):
    def test_title_with_month_prefix_cuts_tail(self) -> None:
        parsed, tail = mineru_whole.split_with_tail_kinds(B022_MARKDOWN)
        self.assertEqual([number for number, _text, _kind in parsed], [20])
        stem = parsed[0][1]
        self.assertNotIn("10月月考答案", stem)
        self.assertNotIn("1.C 2.B", stem)
        self.assertIn("## 10月月考答案", tail)

    def test_brief_answers_are_answers_not_solutions(self) -> None:
        parsed, tail = mineru_whole.split_with_tail_kinds(B022_MARKDOWN)
        kinds = {20: "solution"}
        entries = solutions.parse(tail, detailed=True, conflicts=[], max_no=20,
                                  kinds=kinds)
        self.assertEqual(entries[1].answer, "C")
        self.assertEqual(entries[9].kind, "choice")
        self.assertEqual(entries[9].answer, "AC")
        self.assertEqual(entries[13].answer, "1")
        for number in (17, 18, 19, 20):
            with self.subTest(number=number):
                entry = entries[number]
                self.assertTrue(entry.answer, "简明答案页必须落答案原文")
                self.assertEqual(entry.solution, "", "简明答案页没有解析，不能伪造解析")
                self.assertTrue(entry.answer_only)
        self.assertIn("(3,4)", entries[17].answer)
        self.assertNotIn("images/qr.jpg", entries[18].answer, "图片行不算答案正文")


if __name__ == "__main__":
    unittest.main()
