"""答案 / 解析分环境（exam-zh 源码）回归（B-029）。

新源码格式用两个环境区分：
    \\begin{answer}...\\end{answer}
    \\begin{analysis}...\\end{analysis}
旧 ``\\begin{solution}\\n答案：...\\n解析...`` 继续兼容读入。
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

_TMP_DATA = tempfile.TemporaryDirectory(prefix="jzo-answer-env-")
os.environ["JZO_DATA_DIR"] = _TMP_DATA.name

from jzo_editor_backend.ai.recognition import exam_source  # noqa: E402
from jzo_editor_backend.ingest.intake import exam_zh  # noqa: E402
from jzo_editor_backend.ingest.intake import text as intake_text  # noqa: E402


class AnswerAnalysisEnvTest(unittest.TestCase):
    def test_backend_build_uses_answer_and_analysis_envs(self) -> None:
        source = exam_source.build_exam_source({
            "type": "single_choice",
            "stem": "已知 $x=1$",
            "options": [{"key": "A", "content": "0"}, {"key": "B", "content": "$1$"}],
            "answer": "B",
            "solution": "代入即可",
        })
        self.assertIn("\\begin{answer}\n$B$\n\\end{answer}", source)
        self.assertIn("\\begin{analysis}\n代入即可\n\\end{analysis}", source)
        self.assertNotIn("\\begin{solution}", source)
        documents, _warnings = intake_text.build_documents(source)
        self.assertEqual(documents[0]["answer"]["choice_keys"], ["B"])
        self.assertEqual(documents[0]["answer"]["final"], "B")

    def test_exam_zh_split_and_build_documents_parse_new_envs(self) -> None:
        source = exam_source.build_exam_source({
            "type": "fill_blank",
            "stem": "集合 $A\\cup B$ 为 \\fillin",
            "answer": "$\\{1,2\\}$",
            "solution": "由并集定义可得 $\\{1,2\\}$。",
        })
        blocks = exam_zh.split_exam_zh(source)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["answer"].strip(), "$\\{1,2\\}$")
        self.assertEqual(blocks[0]["analysis"].strip(), "由并集定义可得 $\\{1,2\\}$。")
        documents, warnings = intake_text.build_documents(source)
        self.assertEqual(len(documents), 1)
        document = documents[0]
        self.assertEqual(document["answer"]["final"], "$\\{1,2\\}$")
        self.assertEqual(document["solution"], "由并集定义可得 $\\{1,2\\}$。")
        self.assertFalse([w for w in warnings if "没拆出" in w])

    def test_environment_spacing_rule(self) -> None:
        """不同环境 end/begin 之间不留空行；空环境 begin/end 之间留一个空行。"""
        source = exam_source.build_exam_source({
            "type": "fill_blank", "stem": "空题 \fillin", "answer": "", "solution": "",
        })
        self.assertIn("\\end{question}\n\\begin{answer}\n\n\\end{answer}", source)
        self.assertIn("\\end{answer}\n\\begin{analysis}\n\n\\end{analysis}", source)
        self.assertNotIn("\\end{question}\n\n\\begin{answer}", source)
        self.assertNotIn("\\end{answer}\n\n\\begin{analysis}", source)
        filled = exam_source.build_exam_source({
            "type": "fill_blank", "stem": "有内容 \fillin",
            "answer": "$2$", "solution": "所以 $x=2$。",
        })
        self.assertIn("\\end{question}\n\\begin{answer}\n$2$\n\\end{answer}\n"
                      "\\begin{analysis}\n所以 $x=2$。\n\\end{analysis}", filled)

    def test_legacy_solution_env_still_parsed(self) -> None:
        legacy = (
            "\\begin{problem}\n求证 $a=b$\n\\end{problem}\n\n"
            "\\begin{solution}\n答案：略\n证明过程。\n\\end{solution}\n"
        )
        blocks = exam_zh.split_exam_zh(legacy)
        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["answer"], "")
        documents, _warnings = intake_text.build_documents(legacy)
        self.assertEqual(documents[0]["answer"]["final"], "略")
        self.assertEqual(documents[0]["solution"], "证明过程。")


if __name__ == "__main__":
    unittest.main(verbosity=2)
