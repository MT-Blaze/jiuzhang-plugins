"""组卷排版后端测试：配置/模板、LaTeX（exam-zh）、XeLaTeX 编译、答题卡、导出、Word 与记录。

运行（插件仓根目录，使用底座 .venv 解释器）：
    ../jiuzhang-operator/.venv/Scripts/python.exe -m unittest tests.test_paper_gen_backend
"""

from __future__ import annotations

import base64
import importlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests._bootstrap_paper import PAPER_ROOT, load_paper_backend, make_context

BACKEND = load_paper_backend()
PKG = "jzo_papergen_test_backend.papergen"


def pmod(name: str):
    return importlib.import_module(f"{PKG}.{name}")


normalize = pmod("normalize")
latex_gen = pmod("latex_gen")
answer_sheet = pmod("answer_sheet")
latex_compile = pmod("latex_compile")
preview_store = pmod("preview_store")
export_service = pmod("export_service")
config_store = pmod("config_store")
records_store = pmod("records_store")
word_export = pmod("word_export")
runtime = pmod("runtime")
latex_content = pmod("latex_content")
routes = pmod("routes")

# 1x1 透明 PNG：给配图收集/复制/编译冒烟用。
TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def question(qid: str, qtype: str, stem: str, **extra):
    document = {
        "schema_version": "3.2",
        "id": qid,
        "stem_key": "s_" + qid[2:],
        "prompt": "",
        "ordinal": 1,
        "type": qtype,
        "stem": stem,
        "difficulty": "L3",
        "meta": {"status": "published", "revision": 1},
    }
    document.update(extra)
    return document


def sample_questions():
    return [
        {"question": question(
            "q_00000001", "single_choice", "已知 $1+1=$，则结果为",
            options=[{"key": "A", "content": "1"}, {"key": "B", "content": "2"},
                     {"key": "C", "content": "3"}, {"key": "D", "content": "4"}],
            answer={"kind": "choice", "choice_keys": ["B"], "final": "B"},
            solution="因为 $1+1=2$，故选 B。",
        ), "score": 5},
        {"question": question(
            "q_00000002", "multiple_choice", "下列正确的是",
            options=[{"key": "A", "content": "$1>0$"}, {"key": "B", "content": "$2>0$"},
                     {"key": "C", "content": "$-1>0$"}, {"key": "D", "content": "$0>1$"}],
            answer={"kind": "choice", "choice_keys": ["A", "B"]},
            solution="A、B 显然成立。",
        ), "score": 5},
        {"question": question(
            "q_00000003", "fill_blank", "若 $x=2$，则 $2x=$\\fillin，且 $x^2=$\\fillin。",
            answer={"kind": "text", "content": "$4$；$4$"},
            solution="代入计算得 $4$ 与 $4$。",
        ), "score": 5},
        {"question": question(
            "q_00000004", "solution", "已知函数 $f(x)=x^2$，求 $f(2)$。",
            answer={"kind": "text", "content": "$4$"},
            solutions=[
                {"title": "代入法", "content": "直接代入 $x=2$ 得 $f(2)=4$。", "is_primary": False},
                {"title": "定义法", "content": "按函数定义计算得 $f(2)=2^2=4$。", "is_primary": True},
            ],
        ), "score": 12},
        {"question": question(
            "q_00000005", "proof", "证明：若 $a>b$，则 $a-b>0$。",
            answer={"kind": "proof", "content": "由实数序公理即得。"},
            solution="由定义 $a>b \\iff a-b>0$。",
        ), "score": 12},
    ]


class PaperBackendBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        context = make_context("org.jiuzhang.paper-gen", PAPER_ROOT, self.data)
        runtime.configure(context)
        (self.data / "uploads").mkdir(parents=True, exist_ok=True)
        latex_compile.clear_cache()
        preview_store.clear()
        self.addCleanup(latex_compile.clear_cache)
        self.addCleanup(preview_store.clear)

    def payload(self, paper_type: str = "exam_19", questions=None, **overrides):
        config = normalize.normalize_config({"paper_type": paper_type, **overrides}, fallback_type=paper_type)
        return {
            "title": "自动化测试卷",
            "subtitle": "第一单元",
            "config": config,
            "questions": questions if questions is not None else sample_questions(),
        }


class DefaultsAndConfigTest(PaperBackendBase):
    def test_01_defaults_match_reference(self) -> None:
        config = normalize.normalize_config({}, fallback_type="exam")
        self.assertEqual(config["page"]["margin_top"], 2.54)
        self.assertEqual(config["page"]["margin_left"], 2.54)
        self.assertEqual(config["fonts"], {"latin": "times", "math": "stix", "cjk": "fandol"})
        self.assertEqual(config["typography"]["title_size"], 18.0)
        self.assertEqual(config["typography"]["title_leading"], 24.0)
        self.assertEqual(config["typography"]["subject_size"], 14.0)
        self.assertEqual(config["typography"]["section_size"], 11.0)
        self.assertEqual(config["typography"]["body_size"], 10.5)
        self.assertAlmostEqual(config["typography"]["body_leading"], 16.38, places=2)
        self.assertEqual(config["components"]["answer_area"]["solution_space_cm"], 7.0)
        exam19 = normalize.normalize_config({"paper_type": "exam_19"}, fallback_type="exam_19")
        self.assertEqual(exam19["components"]["answer_area"]["solution_space_cm"], 0.0)
        self.assertTrue(exam19["components"]["answer_sheet"]["enabled"])
        self.assertEqual(exam19["components"]["sections"]["number_mode"], "gaokao19")

    def test_02_config_document_roundtrip(self) -> None:
        config = normalize.normalize_config({"paper_type": "quiz", "title": "周测", "subtitle": "第一章"}, fallback_type="quiz")
        saved = config_store.save_document({
            "active_template_id": "tpl_mine",
            "templates": [{"id": "tpl_mine", "name": "我的小测", "config": config}],
            "current": config,
            "output": {"default_view": "pdf", "default_mode": "explain"},
        })
        self.assertTrue((self.data / "workspaces" / "default" / "paper_gen_config.toml").is_file())
        self.assertFalse((self.data / "workspaces" / "default" / "paper_gen_templates.toml").exists())
        self.assertTrue(saved["configured"])
        loaded = config_store.load_document()
        self.assertEqual(loaded["active_template_id"], "tpl_mine")
        self.assertEqual(loaded["templates"][0]["name"], "我的小测")
        self.assertEqual(loaded["current"]["paper_type"], "quiz")
        self.assertEqual(loaded["output"]["default_view"], "pdf")
        self.assertTrue(loaded["configured"])

    def test_03_config_rejects_bad_shapes(self) -> None:
        with self.assertRaises(ValueError):
            config_store.save_document({"templates": [{"id": "bad id!", "name": "x", "config": {}}]})
        with self.assertRaises(ValueError):
            config_store.save_document({"templates": [{"id": "tpl_a", "name": "a", "config": {}},
                                                      {"id": "tpl_a", "name": "b", "config": {}}]})


class LatexGenerationTest(PaperBackendBase):
    def test_01_student_exam19_structure(self) -> None:
        payload = self.payload("exam_19")
        tex = latex_gen.build_document(payload, mode="student", collector=export_service._collector())
        self.assertIn(r"\documentclass[fontset=fandol]{exam-zh}", tex)
        self.assertIn(r"\secret", tex)
        self.assertIn(r"\begin{notice}", tex)
        self.assertIn(r"\begin{choices}", tex)
        self.assertIn(r"\begin{problem}[points = 12]", tex)
        self.assertIn(r"\fillin", tex)
        self.assertIn(r"\paren", tex)
        for start in ("1", "9", "12", "15"):
            self.assertIn(rf"\int_gset:Nn \g__examzh_question_index_int {{{start}}}", tex)
        self.assertNotIn(r"\begin{solution}", tex)
        # exam_19 默认 0cm 留白，不输出留白盒
        self.assertNotIn(r"\mathbanksolutionspace{", tex)
        self.assertIn("page/foot-content", tex)

    def test_02_proof_merges_into_solution_section(self) -> None:
        payload = self.payload("exam_19")
        tex = latex_gen.build_document(payload, mode="student", collector=export_service._collector())
        self.assertEqual(tex.count(r"\int_gset:Nn \g__examzh_question_index_int {15}"), 1)
        self.assertNotIn("证明题：", tex)

    def test_03_regular_default_spaces_and_page_numbers(self) -> None:
        payload = self.payload("exam")
        tex = latex_gen.build_document(payload, mode="student", collector=export_service._collector())
        self.assertEqual(tex.count(r"\mathbanksolutionspace{7.00cm}"), 2)
        self.assertIn("数学  第 ; 页（共 ; 页）", tex)

    def test_04_multi_solution_primary_first_with_titles(self) -> None:
        payload = self.payload("exam")
        explain = latex_gen.build_document(payload, mode="explain", collector=export_service._collector())
        self.assertIn("定义法", explain)
        self.assertIn("代入法", explain)
        self.assertLess(explain.index("定义法"), explain.index("代入法"))
        self.assertIn(r"\begin{solution}", explain)
        self.assertIn("答案：", explain)

    def test_05_inplace_and_answers_and_append(self) -> None:
        payload = self.payload("exam", answer={"mode": "answers_only"})
        inplace = latex_gen.build_document(payload, mode="inplace", collector=export_service._collector())
        self.assertIn(r"\paren[AB]", inplace)
        self.assertIn(r"\paren[B]", inplace)
        self.assertIn(r"\fillin[$4$]", inplace)
        answers_only = latex_gen.build_document(payload, mode="answers", collector=export_service._collector())
        self.assertNotIn(r"\begin{question}", answers_only)
        self.assertIn("答案：", answers_only)
        self.assertIn("定义法", answers_only)
        payload_append = self.payload("exam", answer={"append_to_paper": True})
        student = latex_gen.build_document(payload_append, mode="student", collector=export_service._collector())
        self.assertIn("参考答案与解析", student)
        self.assertIn(r"\newpage", student)

    def test_06_images_are_collected_and_referenced(self) -> None:
        (self.data / "uploads" / "img_test.png").write_bytes(TINY_PNG)
        questions = [{"question": question(
            "q_img00001", "solution", "如图，求面积。\n![示意图](/static/uploads/img_test.png)",
            answer={"kind": "text", "content": "$4$"},
            solution="由图可知 $S=4$。",
            images=[{"id": "img_test", "role": "stem", "uri": "/static/uploads/img_test.png"}],
        ), "score": 12}]
        payload = self.payload("exam", questions=questions)
        collector = latex_content.FigureCollector(self.data / "uploads")
        tex = latex_gen.build_document(payload, mode="student", collector=collector)
        self.assertIn(r"\includegraphics", tex)
        self.assertIn("img_test.png", tex)
        self.assertEqual([path.name for path in collector.paths()], ["img_test.png"])

    def test_07_answer_sheet_a3_dynamic(self) -> None:
        payload = self.payload("exam_19")
        tex = answer_sheet.build_answer_sheet(payload, collector=export_service._collector())
        self.assertIn(r"\documentclass[UTF8,fontset=fandol,11pt,oneside]{ctexart}", tex)
        self.assertIn("a3paper", tex)
        self.assertIn("landscape", tex)
        self.assertIn("数学答题卡", tex)
        self.assertIn(r"\pageref{LastPage}", tex)
        self.assertIn("15.（12 分）", tex)
        self.assertIn("一、选择题（共 2 题）", tex)
        self.assertIn("12.", tex)

    def test_08_page_margins_fonts_typography_applied(self) -> None:
        payload = self.payload("exam", page={"margin_left": 1.5, "margin_top": 2.0},
                               fonts={"latin": "termes", "math": "xits", "cjk": "fandol"},
                               typography={"body_size": 12, "body_leading": 18})
        tex = latex_gen.build_document(payload, mode="student", collector=export_service._collector())
        self.assertIn("top=2.0cm", tex)
        self.assertIn("left=1.5cm", tex)
        self.assertIn("font      = termes", tex)
        self.assertIn("math-font = xits", tex)
        self.assertIn(r"\fontsize{12bp}{18bp}\selectfont", tex)


class CompileAndExportTest(PaperBackendBase):
    def test_01_real_xelatex_smoke_and_pdf_preview(self) -> None:
        (self.data / "uploads" / "img_test.png").write_bytes(TINY_PNG)
        questions = sample_questions()
        questions[3]["question"]["stem"] = "已知函数 $f(x)=x^2$，求 $f(2)$。\n![图](/static/uploads/img_test.png)"
        questions[3]["question"]["images"] = [
            {"id": "img_test", "role": "stem", "uri": "/static/uploads/img_test.png"}
        ]
        payload = self.payload("exam", questions=questions)
        result = export_service.compile_preview(payload, "student")
        self.assertGreaterEqual(result["page_count"], 1)
        self.assertEqual(len(result["pages"]), result["page_count"])
        pdf = preview_store.get_pdf(result["preview_id"])
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 1000)
        png = preview_store.render_page(result["preview_id"], 1)
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertGreater(len(png), 500)
        # 同样内容第二遍命中缓存
        collector = export_service._collector()
        tex = latex_gen.build_document(export_service.prepare_export(payload), mode="student", collector=collector)
        again = latex_compile.compile_tex(tex, collector.paths())
        self.assertTrue(again["ok"])
        self.assertTrue(again["cached"])

    def test_02_export_targets_and_bundle(self) -> None:
        payload = self.payload("exam_19")
        sheet = export_service.export_target(payload, "sheet_pdf")
        self.assertTrue(sheet["filename"].endswith("_答题卡.pdf"))
        self.assertTrue(sheet["data"].startswith(b"%PDF-"))
        tex_zip = export_service.export_target(payload, "tex")
        names = zipfile.ZipFile(io.BytesIO(tex_zip["data"])).namelist()
        self.assertIn("试卷正文.tex", names)
        self.assertIn("参考答案与解析.tex", names)
        self.assertIn("答题卡.tex", names)
        bundle = export_service.export_target(payload, "bundle")
        names = zipfile.ZipFile(io.BytesIO(bundle["data"])).namelist()
        for expected in ("试卷正文.pdf", "参考答案与解析.pdf", "答题卡.pdf", "学生版.docx", "解析版.docx"):
            self.assertIn(expected, names)

    def test_03_word_pandoc_and_fallback(self) -> None:
        payload = self.payload("exam")
        with_pandoc = export_service.export_target(payload, "word")
        self.assertTrue(with_pandoc["data"].startswith(b"PK"))
        if word_export.find_pandoc():
            self.assertEqual(with_pandoc["engine"], "pandoc")
        else:
            self.assertIn("pandoc", with_pandoc["notice"])
        with mock.patch.object(word_export, "find_pandoc", return_value=None):
            fallback = export_service.export_target(payload, "word_answers")
            self.assertIn("pandoc", fallback["notice"])
            self.assertIn("降级", fallback["notice"])
            self.assertTrue(fallback["data"].startswith(b"PK"))
            xml = zipfile.ZipFile(io.BytesIO(fallback["data"])).read("word/document.xml").decode("utf-8")
            self.assertIn("自动化测试卷", xml)
            self.assertIn("定义法", xml)

    def test_04_validation_errors(self) -> None:
        bad = {"title": "空卷", "config": {}, "questions": []}
        with self.assertRaises(export_service.ExportError):
            export_service.export_target(bad, "tex")
        duplicate = sample_questions()
        duplicate.append(dict(duplicate[0]))
        with self.assertRaises(export_service.ExportError):
            export_service.export_target(self.payload(questions=duplicate), "tex")
        with self.assertRaises(export_service.ExportError):
            export_service.export_target(self.payload(), "nope")


class RecordsAndRoutesTest(PaperBackendBase):
    def test_01_records_roundtrip_preserves_order_overrides_and_solutions(self) -> None:
        questions = sample_questions()
        record = records_store.save_record({
            "title": "已保存试卷",
            "subtitle": "备注",
            "template_id": "exam_19",
            "config": normalize.normalize_config({"paper_type": "exam_19"}, fallback_type="exam_19"),
            "questions": [{
                "question_id": item["question"]["id"],
                "score": item["score"],
                "question_snapshot": item["question"],
                "solution_space_cm": 3.5 if idx == 3 else None,
                "content_override": "本卷改文" if idx == 3 else None,
            } for idx, item in enumerate(questions)],
        })
        self.assertRegex(record["id"], r"^pr_[0-9a-f]{12}$")
        files = list((self.data / "workspaces" / "default").glob("paper_gen_record_*.toml"))
        self.assertEqual(len(files), 1)
        listed = records_store.list_records()
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["items"][0]["question_count"], 5)
        loaded = records_store.get_record(record["id"])
        self.assertEqual([row["question_id"] for row in loaded["questions"]],
                         [item["question"]["id"] for item in questions])
        self.assertEqual(loaded["questions"][3]["solution_space_cm"], 3.5)
        self.assertEqual(loaded["questions"][3]["content_override"], "本卷改文")
        snap_solutions = loaded["questions"][3]["question_snapshot"]["solutions"]
        self.assertEqual([row["title"] for row in snap_solutions], ["代入法", "定义法"])
        self.assertTrue(snap_solutions[1]["is_primary"])
        # 更新同一记录不产生新文件
        updated = records_store.save_record({
            "id": record["id"], "title": "改名后的试卷",
            "config": loaded["config"], "questions": loaded["questions"][:2],
        })
        self.assertEqual(updated["id"], record["id"])
        self.assertEqual(records_store.list_records()["total"], 1)
        self.assertTrue(records_store.delete_record(record["id"]))
        self.assertEqual(records_store.list_records()["total"], 0)

    def test_02_word_special_whitespace_preview_routes_registered(self) -> None:
        router = routes.build_router()
        paths = {route.path for route in router.routes}
        for path in ("/api/paper-gen/health", "/api/paper-gen/config",
                     "/api/paper-gen/records", "/api/paper-gen/records/{record_id}",
                     "/api/paper-gen/preview", "/api/paper-gen/preview/{preview_id}/pages/{number}",
                     "/api/paper-gen/export", "/api/paper-gen/pandoc/status"):
            self.assertIn(path, paths)


if __name__ == "__main__":
    unittest.main()
