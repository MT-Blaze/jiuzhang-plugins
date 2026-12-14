"""打回 → 重录往返：文件名必须带回正确后缀，未知类型必须在建批前拒绝。

背景（2026-12-14 事故）：``_remember_names`` 把 ``batches.source_name`` 写成去后缀
的展示名，打回时又拿这一列当回送文件名；重录时 ``classify`` 按后缀分拣得到
``unknown``，于是 0 题、0.3 秒、静默落一条「待识别」占位题。本用例钉住：

- 打回优先用 ``meta.source_name`` 底档；底档丢了后缀就按字节魔数补回来；
- PDF / DOCX 打回后重录仍走原卷大图 / Word 链路；
- 认不出的文件在**建批前**抛 ``IngestError``，不落占位题；
- 无后缀的图片（粘贴截图的极端情况）仍按图片链路走，不误伤。

只读写临时数据目录，不碰生产库、不联网。
"""

from __future__ import annotations

import base64
import importlib
import io
import sys
import tempfile
import types
import unittest
import zipfile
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

from jzo_plugin_sdk.config import settings  # noqa: E402

ingest_service = importlib.import_module("jzo_editor_backend.ingest.service")
service = importlib.import_module("jzo_editor_backend.pending.service")
return_batch_mod = importlib.import_module("jzo_editor_backend.pending.return_batch")
text_mod = importlib.import_module("jzo_editor_backend.ingest.intake.text")

PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
TITLE = "【数学】东北师范大学附属中学2024-2025学年高一上学期1月期末考试试题(含答案解析）"


def _docx_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml",
                         "<w:document><w:body><w:p><w:r><w:t>1. 测试题</w:t>"
                         "</w:r></w:p></w:body></w:document>")
    return buffer.getvalue()


def _zip_bytes() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "不是 Word")
    return buffer.getvalue()


def _data_url(data: bytes) -> str:
    return "data:application/octet-stream;base64," + base64.b64encode(data).decode("ascii")


class _TempDataCase(unittest.TestCase):
    """每个用例一份临时 data/：settings 绑定可复原，连生产库一个字节都不碰。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="jzo-editor-return-")
        self._prev_workspace = settings._workspace
        self._prev_root = settings._root
        settings.bind(Path(self._tmp.name), None)

    def tearDown(self) -> None:
        settings._workspace = self._prev_workspace
        settings._root = self._prev_root
        self._tmp.cleanup()

    def _make_batch(self, source_name: str, data: bytes) -> str:
        backup = service.store_source_backup(source_name or "原卷", data)
        created = service.create_batch(source_backup=backup,
                                       source_name=source_name,
                                       scan=True)
        return str(created["batch_id"])

    def _return(self, batch_id: str) -> dict:
        return return_batch_mod.return_batch(batch_id)


class ReturnReimportTest(_TempDataCase):
    def test_pdf_without_suffix_is_restored_and_reimported_as_scan(self):
        batch_id = self._make_batch(TITLE, PDF)
        result = self._return(batch_id)

        self.assertEqual(len(result["files"]), 1)
        name = result["files"][0]["name"]
        self.assertTrue(name.endswith(".pdf"), name)
        # 底档也补回真后缀，下一次打回不再从无后缀重新猜。
        self.assertEqual(result["meta"].get("source_name"), name)

        staged = ingest_service.stage_ingest([{
            "name": name,
            "data_url": result["files"][0]["data_url"],
            "meta": result["meta"],
        }])
        self.assertEqual(staged["kinds"], ["pdf"])
        self.assertTrue(staged["batches"][0]["page_only"])
        self.assertEqual(staged["batches"][0]["batch"]["source_name"], TITLE)

    def test_docx_without_suffix_is_restored_and_reimported_as_docx(self):
        batch_id = self._make_batch(TITLE, _docx_bytes())
        result = self._return(batch_id)

        name = result["files"][0]["name"]
        self.assertTrue(name.endswith(".docx"), name)
        staged = ingest_service.stage_ingest([{
            "name": name,
            "data_url": result["files"][0]["data_url"],
        }])
        self.assertEqual(staged["kinds"], ["docx"])
        self.assertFalse(staged["batches"][0]["page_only"])
        self.assertTrue(staged["jobs"])

    def test_meta_source_name_with_suffix_wins_over_backup_name(self):
        backup = service.store_source_backup("原始卷名", PDF)
        created = service.create_batch(source_backup=backup,
                                       source_name="原始卷名.pdf", scan=True)
        result = self._return(str(created["batch_id"]))
        self.assertEqual(result["files"][0]["name"], "原始卷名.pdf")

    def test_empty_meta_falls_back_to_backup_name_then_magic(self):
        backup = service.store_source_backup("匿名卷", PDF)
        created = service.create_batch(source_backup=backup, source_name="", scan=True)
        result = self._return(str(created["batch_id"]))
        self.assertEqual(result["files"][0]["name"], "匿名卷.pdf")

    def test_backup_name_with_suffix_is_used_when_meta_empty(self):
        backup = service.store_source_backup("原始卷.pdf", PDF)
        created = service.create_batch(source_backup=backup, source_name="", scan=True)
        result = self._return(str(created["batch_id"]))
        self.assertEqual(result["files"][0]["name"], "原始卷.pdf")


class UnknownTypeGateTest(_TempDataCase):
    def test_unknown_bytes_are_rejected_before_any_batch(self):
        with self.assertRaises(text_mod.IngestError) as raised:
            ingest_service.stage_ingest([{
                "name": "神秘文件",
                "data_url": _data_url(b"not a document at all"),
            }])
        message = str(raised.exception)
        self.assertIn("神秘文件", message)
        self.assertIn(".pdf", message)
        self.assertIn(".docx", message)
        self.assertEqual(service.batch_list()["batches"], [])

    def test_plain_zip_is_not_mistaken_for_docx(self):
        with self.assertRaises(text_mod.IngestError) as raised:
            ingest_service.stage_ingest([{
                "name": "压缩包",
                "data_url": _data_url(_zip_bytes()),
            }])
        message = str(raised.exception)
        self.assertIn("压缩包", message)
        self.assertIn("不是 Word", message)
        self.assertEqual(service.batch_list()["batches"], [])

    def test_extensionless_png_still_goes_image_not_unknown(self):
        staged = ingest_service.stage_ingest([{
            "name": "粘贴的文件",
            "data_url": _data_url(PNG),
        }])
        self.assertEqual(staged["kinds"], ["image"])
        self.assertTrue(staged["jobs"])
        # 作业带的是补过后缀的真名；列表卡片仍显示去后缀的展示名。
        self.assertEqual(staged["jobs"][0]["jobs"][0]["name"], "粘贴的文件.png")
        self.assertEqual(service.batch_list()["batches"][0]["source_name"], "粘贴的文件")


if __name__ == "__main__":
    unittest.main()
