"""发行包一致性门禁测试：tools/check_release_zips.py 的等价用例。

运行方式（仓库根目录）：
    python -m unittest tests.test_release_zip_consistency -v
    python -m unittest discover -s tests -p "test_release_zip_consistency.py" -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import check_release_zips  # noqa: E402

DEMO_ID = "org.example.demo"
BANK_ID = "org.jiuzhang.bank-engine"


def _manifest(plugin_id: str, version: str) -> str:
    return (
        'schema_version = "1.0"\n'
        f'id = "{plugin_id}"\n'
        'name = "测试插件"\n'
        f'version = "{version}"\n'
        'api_version = "1.0"\n'
        'kind = "tool"\n'
    )


def _write_repo(
    root: Path,
    *,
    plugin_id: str = DEMO_ID,
    version: str = "1.0.0",
    index_version: str | None = None,
    source_files: dict[str, bytes | str] | None = None,
    zip_files: dict[str, bytes | str] | None = None,
) -> Path:
    """在 root 下造一个最小插件仓（src/ + plugins/ + plugins.json）。"""
    source_files = source_files or {}
    src_dir = root / "src" / plugin_id
    src_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, bytes] = {"plugin.toml": _manifest(plugin_id, version).encode("utf-8")}
    for relative, content in source_files.items():
        payload[relative] = content.encode("utf-8") if isinstance(content, str) else content
    for relative, content in payload.items():
        path = src_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    if zip_files is None:
        zip_payload = dict(payload)
    else:
        zip_payload = {
            relative: (content.encode("utf-8") if isinstance(content, str) else content)
            for relative, content in zip_files.items()
        }

    plugins_dir = root / "plugins"
    plugins_dir.mkdir(parents=True, exist_ok=True)
    zip_path = plugins_dir / f"{plugin_id}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for relative, content in zip_payload.items():
            archive.writestr(f"{plugin_id}/{relative}", content)

    index = {
        "index_version": "1.0",
        "entries": [{
            "id": plugin_id,
            "name": "测试插件",
            "version": index_version if index_version is not None else version,
            "zip_url": f"https://example.com/{plugin_id}.zip",
        }],
    }
    (root / "plugins.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return zip_path


class ReleaseZipCheckerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="release-zip-check-")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _check(self):
        reports, global_errors = check_release_zips.check_repo(self.root)
        self.assertEqual(global_errors, [], global_errors)
        self.assertEqual(len(reports), 1)
        return reports[0]

    def test_real_repository_is_consistent(self) -> None:
        reports, global_errors = check_release_zips.check_repo(REPO_ROOT)
        self.assertEqual(global_errors, [], global_errors)
        by_id = {report.plugin_id: report for report in reports}
        self.assertEqual(
            set(by_id),
            {"org.jiuzhang.bank-engine", "org.jiuzhang.editor", "org.jiuzhang.paper-gen",
             "org.jiuzhang.lecture"},
        )
        for plugin_id, report in by_id.items():
            with self.subTest(plugin_id=plugin_id):
                self.assertEqual(report.errors, [])
                self.assertEqual(report.missing, 0)
                self.assertEqual(report.extra, 0)
                self.assertEqual(report.differing, 0)
                self.assertGreater(report.zip_files, 0)
                self.assertEqual(report.zip_files, report.source_files)
        bank = by_id[BANK_ID]
        self.assertIsNotNone(bank.schema_tables)
        self.assertIsNotNone(bank.schema_user_version)
        self.assertGreater(bank.schema_tables or 0, 0)
        self.assertGreater(bank.schema_user_version or 0, 0)

    def test_matching_zip_and_source_passes(self) -> None:
        _write_repo(
            self.root,
            source_files={"backend/app.py": "print('ok')\n", "dist/plugin.js": "let a = 1;\n"},
        )
        report = self._check()
        self.assertEqual(report.errors, [])
        self.assertEqual(report.zip_files, 3)
        self.assertEqual(report.source_files, 3)

    def test_crlf_and_lf_are_equivalent(self) -> None:
        _write_repo(
            self.root,
            source_files={"backend/app.py": b"line1\r\nline2\r\n"},
            zip_files={
                "plugin.toml": _manifest(DEMO_ID, "1.0.0").replace("\n", "\r\n").encode(),
                "backend/app.py": b"line1\nline2\n",
            },
        )
        report = self._check()
        self.assertEqual(report.errors, [])

    def test_detects_missing_extra_and_different_files(self) -> None:
        source = {
            "a.py": "print(1)\n",
            "b.py": "print(2)\n",
            "c.py": "print(3)\n",
        }
        zip_files = {
            "plugin.toml": _manifest(DEMO_ID, "1.0.0"),
            "a.py": "print(9)\n",
            "b.py": "print(2)\n",
            "d.py": "print(4)\n",
        }
        _write_repo(self.root, source_files=source, zip_files=zip_files)
        report = self._check()
        self.assertEqual(report.missing, 1)
        self.assertEqual(report.extra, 1)
        self.assertEqual(report.differing, 1)
        joined = "\n".join(report.errors)
        self.assertIn("c.py", joined)
        self.assertIn("d.py", joined)
        self.assertIn("a.py", joined)

    def test_rejects_forbidden_payload(self) -> None:
        base = {
            "plugin.toml": _manifest(DEMO_ID, "1.0.0"),
            "backend/app.py": "print('ok')\n",
        }
        forbidden = [
            "backend/__pycache__/app.cpython-314.pyc",
            "backend/app.pyc",
            "models/model.onnx",
            "dev/fixtures.toml",
            ".tmp-cache",
            "data/engine.v2.db.part",
            "model_prefs.toml",
            "bank/assets/image.png",
        ]
        for relative in forbidden:
            with self.subTest(relative=relative):
                with tempfile.TemporaryDirectory(prefix="release-zip-forbidden-") as tmp:
                    root = Path(tmp)
                    _write_repo(
                        root,
                        source_files={"backend/app.py": "print('ok')\n"},
                        zip_files={**base, relative: b"forbidden"},
                    )
                    reports, global_errors = check_release_zips.check_repo(root)
                    self.assertEqual(global_errors, [])
                    joined = "\n".join(reports[0].errors)
                    self.assertIn("zip 含禁止内容", joined)
                    self.assertIn(relative, joined)

    def test_rejects_index_version_mismatch(self) -> None:
        _write_repo(self.root, version="1.0.0", index_version="1.0.1")
        report = self._check()
        joined = "\n".join(report.errors)
        self.assertIn("plugins.json version='1.0.1'", joined)
        self.assertIn("version='1.0.0'", joined)

    def test_rejects_zip_manifest_different_from_source(self) -> None:
        _write_repo(
            self.root,
            version="1.0.0",
            zip_files={
                "plugin.toml": _manifest(DEMO_ID, "1.0.0").replace("测试插件", "被改过的名字"),
            },
        )
        report = self._check()
        joined = "\n".join(report.errors)
        self.assertIn("zip 内 plugin.toml 与源码不一致", joined)

    def test_rejects_wrong_top_level_directory(self) -> None:
        zip_path = _write_repo(self.root, source_files={"a.py": "print(1)\n"})
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("other.plugin/plugin.toml", _manifest(DEMO_ID, "1.0.0"))
            archive.writestr("other.plugin/a.py", "print(1)\n")
        report = self._check()
        joined = "\n".join(report.errors)
        self.assertIn("zip 条目顶层目录不是", joined)
        self.assertEqual(report.missing, 2)

    def test_schema_stats_matching_source_passes(self) -> None:
        schema = (
            "-- test schema\n"
            "CREATE TABLE alpha (id INTEGER);\n"
            "CREATE TABLE beta (id INTEGER);\n"
            "PRAGMA user_version = 18;\n"
        )
        _write_repo(
            self.root,
            plugin_id=BANK_ID,
            source_files={"bank/schema.sql": schema},
        )
        report = self._check()
        self.assertEqual(report.errors, [])
        self.assertEqual(report.schema_tables, 2)
        self.assertEqual(report.schema_user_version, 18)

    def test_schema_table_count_or_user_version_mismatch_fails(self) -> None:
        source_schema = (
            "CREATE TABLE alpha (id INTEGER);\n"
            "CREATE TABLE beta (id INTEGER);\n"
            "PRAGMA user_version = 18;\n"
        )
        cases = {
            "table-count": (
                "CREATE TABLE alpha (id INTEGER);\n"
                "PRAGMA user_version = 18;\n",
                "CREATE TABLE 数量不一致",
            ),
            "user-version": (
                "CREATE TABLE alpha (id INTEGER);\n"
                "CREATE TABLE beta (id INTEGER);\n"
                "PRAGMA user_version = 19;\n",
                "user_version 不一致",
            ),
        }
        for label, (zip_schema, expected_error) in cases.items():
            with self.subTest(label=label):
                with tempfile.TemporaryDirectory(prefix="release-zip-schema-") as tmp:
                    root = Path(tmp)
                    _write_repo(
                        root,
                        plugin_id=BANK_ID,
                        source_files={"bank/schema.sql": source_schema},
                        zip_files={
                            "plugin.toml": _manifest(BANK_ID, "1.0.0"),
                            "bank/schema.sql": zip_schema,
                        },
                    )
                    reports, global_errors = check_release_zips.check_repo(root)
                    self.assertEqual(global_errors, [])
                    joined = "\n".join(reports[0].errors)
                    self.assertIn(expected_error, joined)


if __name__ == "__main__":
    unittest.main()
