"""卷首「注意事项」编号列表防误判回归（B-030）。

B-030 真实塌方链路：
1. ``mineru_whole.split_with_tail_kinds`` 把「注意事项：1.…5.」当成 1～5 题，
   真正第 1～5 题因题号重复被并进第 5 块；
2. 本地切题门禁 ``guards._line_evidence`` 把说明第 5 条当成题号 5，把
   previous_max 顶到 5，下一页真正的第 5～11 题被误判「题号回跳」整页清空。

这里钉住：说明区编号不参与整卷拆题、也不参与跨页题号链。
只读临时数据目录：不读、不写生产库，不联网。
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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-b030-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ingest.recognize import guards  # noqa: E402
from jzo_editor_backend.ingest.recognize import mineru_whole  # noqa: E402

B030_MARKDOWN = """# 数学试卷

注意事项：

1. 答题前，考生先将自己的姓名、准考证号填写清楚.

2. 选择题必须使用 2B 铅笔填涂.

3. 请按照题号顺序在各题目的答题区域内作答.

4. 作图可先使用铅笔画出.

5. 保持卡面清洁，不要折叠，不要弄破、弄皱.

## 一、单项选择题（本题共8小题）

1. 设 $A=\\{1,2\\}$ ，则 $A\\cup B = (\\quad)$ A. $\\{1\\}$ B. $\\{2\\}$

2. 已知命题 $p$ ，则 $\\neg p$ 为（） A. 甲 B. 乙

3. 对于函数 $y=f(x)$ ，则 $f(f(1))$ 值为（） A. 1 B. 2

4. 下列不等式恒成立的是（） A. 甲 B. 乙

5. 下列函数表示同一函数的是（） A. 甲 B. 乙

6. 已知 $x\\in\\mathbf{R}$ ，则（） A. 甲 B. 乙

## 二、多项选择题（本题共3小题）

9. 下列选项中正确的是（） A. 23 B. 38
"""


class InstructionsNotQuestionsTest(unittest.TestCase):
    def test_mineru_split_skips_instructions_numbers(self) -> None:
        parsed, _tail = mineru_whole.split_with_tail_kinds(B030_MARKDOWN)
        numbers = [number for number, _text, _kind in parsed]
        self.assertEqual(numbers, [1, 2, 3, 4, 5, 6, 9])
        first = next(text for number, text, _kind in parsed if number == 1)
        self.assertNotIn("答题前", first)
        self.assertIn("设 $A=", first)
        second = next(text for number, text, _kind in parsed if number == 2)
        self.assertNotIn("选择题必须使用", second)
        self.assertIn("已知命题", second)
        fifth = next(text for number, text, _kind in parsed if number == 5)
        self.assertNotIn("保持卡面清洁", fifth)
        self.assertIn("表示同一函数", fifth)

    def test_guards_ignore_instruction_lines_before_section(self) -> None:
        lines = [
            {"text": "注意事项："},
            {"text": "1. 答题前，考生先将自己的姓名填写清楚."},
            {"text": "2. 选择题必须使用 2B 铅笔填涂."},
            {"text": "5. 保持卡面清洁，不要折叠."},
            {"text": "一、单项选择题（本题共8小题）"},
            {"text": "1. 设 $A=\\{1,2\\}$."},
            {"text": "2. 已知命题 $p$."},
        ]
        starts, heads, bad = guards._line_evidence({1: lines}, 1)
        self.assertNotIn(5, starts)
        self.assertNotIn(5, heads)
        self.assertEqual(sorted(set(starts)), [1, 2])

        pages = [
            {"page": 1, "regions": [{"no": 1, "label": "1. 设", "text": "1. 设"},
                                    {"no": 2, "label": "2. 已知", "text": "2. 已知"}]},
            {"page": 2, "regions": [{"no": 5, "label": "5. 下列", "text": "5. 下列"},
                                    {"no": 6, "label": "6. 已知", "text": "6. 已知"}]},
        ]
        lines_by_page = {
            1: lines,
            2: [{"text": "5. 下列"}, {"text": "6. 已知"}],
        }
        ledger = {"failures": [], "progress": []}
        stats: dict = {}
        guards.apply_chain_guards(pages, lines_by_page, ledger=ledger,
                                  file="B-030", stats=stats)
        self.assertEqual([r["no"] for r in pages[0]["regions"]], [1, 2])
        self.assertEqual([r["no"] for r in pages[1]["regions"]], [5, 6],
                         "说明编号不能把题号链顶高，下一页 5/6 题不应被回跳误杀")


if __name__ == "__main__":
    unittest.main(verbosity=2)
