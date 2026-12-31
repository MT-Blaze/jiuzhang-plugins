"""MCP 助手录入链的端到端单测：临时数据目录/临时库/临时插件副本，不碰生产库、不联网。

覆盖：JSON-RPC 握手与错误、只读工具对临时题库的检索与统计、submit→preview→commit
幂等与查重拒绝、写令牌鉴权与轮换、客户端配置幂等可逆与宿主 setup 入口。

运行（在 jiuzhang-plugins 仓库根，用底座 venv 解释器）：
  ..\\jiuzhang-operator\\.venv\\Scripts\\python.exe -m unittest tests.test_mcp_assistant
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

try:
    from tests._bootstrap import OPERATOR_ROOT, PLUGIN_SOURCE_DIR
except ModuleNotFoundError:  # 直接按脚本路径运行时补仓库根
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tests._bootstrap import OPERATOR_ROOT, PLUGIN_SOURCE_DIR

PY = sys.executable
MCP_SCRIPT = OPERATOR_ROOT / "scripts" / "jiuzhang_mcp.py"
INITIAL_TOKEN = "jzo-mcp-test-initial-token"
TOKEN_HEADER = "X-JZO-Token"
FIXTURE_IDS = ("q_fixture0001", "q_fixture0002", "q_fixture0003")
KNOWLEDGE_CODE = "math.test.kp"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _fixture_docs() -> list[dict]:
    base_meta = {"created_at": "2026-12-01T00:00:00+08:00",
                 "updated_at": "2026-12-01T00:00:00+08:00", "revision": 1, "status": "published"}
    return [
        {
            "schema_version": "3.2", "id": "q_fixture0001", "type": "single_choice",
            "stem_key": "s_fixture0001", "prompt": "", "ordinal": 1,
            "stem": "已知函数 $f(x)=x^2$，求 $f(1)$ 的值。", "difficulty": "L2", "grade": "高一",
            "options": [{"key": "A", "content": "$0$"}, {"key": "B", "content": "$1$"},
                        {"key": "C", "content": "$2$"}],
            "answer": {"kind": "choice", "choice_keys": ["B"], "final": "B"},
            "solution": "代入得 $1$。",
            "taxonomy": {"knowledge_point_ids": [KNOWLEDGE_CODE],
                         "knowledge_names": {KNOWLEDGE_CODE: "测试函数"}},
            "source": {"paper_title": "2026测试卷", "exam_type": "月考", "year": 2026,
                       "question_no": "1"},
            "meta": dict(base_meta),
        },
        {
            "schema_version": "3.2", "id": "q_fixture0002", "type": "fill_blank",
            "stem_key": "s_fixture0002", "prompt": "", "ordinal": 1,
            "stem": "若 $x=2$，则 $x+1=$\\fillin。", "difficulty": "L1",
            "answer": {"kind": "text", "content": "3", "final": "3"},
            "solution": "$2+1=3$。",
            "images": [{"id": "img_fixture_fig1", "role": "stem",
                        "uri": "/static/uploads/img_fixture0001.png"}],
            "meta": dict(base_meta),
        },
        {
            "schema_version": "3.2", "id": "q_fixture0003", "type": "solution",
            "stem_key": "s_fixture0003", "prompt": "", "ordinal": 1,
            "stem": "证明：对任意实数 $x$，$x^2+1\\gt 0$。", "difficulty": "L4",
            "answer": {"kind": "proof", "content": "证明过程略。", "final": "证明过程略。"},
            "solution": "因为 $x^2\\ge 0$，所以 $x^2+1\\ge 1\\gt 0$。",
            "meta": dict(base_meta),
        },
    ]


class McpAssistantTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._old_env = dict(os.environ)
        cls.tmp = tempfile.TemporaryDirectory(prefix="jzo-mcp-test-")
        root = Path(cls.tmp.name)
        cls.root = root
        cls.data, cls.plugins, cls.home = root / "data", root / "plugins", root / "home"
        for folder in (cls.data, cls.plugins, cls.home / "Roaming", cls.home / "Local"):
            folder.mkdir(parents=True, exist_ok=True)
        for name in ("org.jiuzhang.bank-engine", "org.jiuzhang.editor", "org.jiuzhang.paper-gen"):
            shutil.copytree(
                PLUGIN_SOURCE_DIR / name, cls.plugins / name,
                ignore=shutil.ignore_patterns("__pycache__", "dev", "models", "*.pyc"))
        cls.token_file = cls.data / ".local_token"
        cls.token_file.write_text(INITIAL_TOKEN + "\n", encoding="utf-8")
        cls.port = _free_port()
        cls.env = dict(os.environ)
        cls.env.update({
            "JZO_DATA_DIR": str(cls.data), "JZO_PLUGINS_DIR": str(cls.plugins),
            "JZO_LOCAL_TOKEN": "", "JZO_PORT": str(cls.port),
            "JZO_OPERATOR_ROOT": str(OPERATOR_ROOT), "PYTHONUTF8": "1",
            "HOME": str(cls.home), "USERPROFILE": str(cls.home),
            "APPDATA": str(cls.home / "Roaming"), "LOCALAPPDATA": str(cls.home / "Local"),
        })
        os.environ.update({key: cls.env[key] for key in (
            "JZO_DATA_DIR", "JZO_PLUGINS_DIR", "JZO_LOCAL_TOKEN", "HOME", "USERPROFILE")})
        cls._build_bank()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.process = subprocess.Popen(
            [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(cls.port),
             "--log-level", "warning"],
            cwd=str(OPERATOR_ROOT), env=cls.env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            deadline = time.time() + 40
            while time.time() < deadline:
                if cls.process.poll() is not None:
                    output = (cls.process.stdout.read() or b"").decode("utf-8", "replace")
                    raise RuntimeError("宿主提前退出：\n" + output[-4000:])
                try:
                    with urllib.request.urlopen(cls.base + "/healthz", timeout=0.5) as response:
                        if response.status == 200:
                            break
                except (urllib.error.URLError, TimeoutError, ConnectionError):
                    time.sleep(0.1)
            else:
                raise RuntimeError("宿主未在 40 秒内就绪")
        except BaseException:
            cls._stop()
            cls._cleanup()
            raise

    @classmethod
    def _build_bank(cls) -> None:
        sys.path.insert(0, str(OPERATOR_ROOT))
        from jzo_plugin_sdk import PluginContext
        base = PLUGIN_SOURCE_DIR / "org.jiuzhang.bank-engine" / "backend"
        spec = importlib.util.spec_from_file_location(
            "jzo_mcp_test_bank", base / "__init__.py", submodule_search_locations=[str(base)])
        module = importlib.util.module_from_spec(spec)
        sys.modules["jzo_mcp_test_bank"] = module
        spec.loader.exec_module(module)
        context = PluginContext(
            plugin_id="org.jiuzhang.bank-engine", plugin_dir=base.parent,
            workspace_data_dir=cls.data, workspace_id="default", host_version="test",
            logger=logging.getLogger("test.mcp.bank"), root_data_dir=cls.data)
        service = module.create(context)
        service.start()
        db = cls.data / "banks" / "org.jiuzhang.bank-engine.v2.db"
        con = sqlite3.connect(db)
        try:
            con.execute(
                "INSERT INTO dim_knowledge_points (id, name, code, sort_order, subject_id, parent_id)"
                " VALUES (9001, '测试函数', ?, 1, 2, NULL)", (KNOWLEDGE_CODE,))
            con.commit()
        finally:
            con.close()
        for document in _fixture_docs():
            service.create_question(document)
        uploads = cls.data / "uploads"
        uploads.mkdir(parents=True, exist_ok=True)
        from PIL import Image
        Image.new("RGB", (12, 10), "red").save(uploads / "img_fixture0001.png")
        record_dir = cls.data / "workspaces" / "default"
        record_dir.mkdir(parents=True, exist_ok=True)
        (record_dir / "paper_gen_record_pr_000000000001.toml").write_text(
            'schema_version = 1\nid = "pr_000000000001"\ntitle = "测试周测"\nsubtitle = "函数"\n'
            'paper_type = "quiz"\ntemplate_id = ""\ncreated_at = "2026-12-20T10:00:00+08:00"\n'
            'updated_at = "2026-12-20T10:00:00+08:00"\ntotal_score = 5\nquestion_count = 1\n'
            '[[questions]]\nquestion_id = "q_fixture0001"\nscore = 5\n'
            '[questions.question_snapshot]\nid = "q_fixture0001"\nstem = "快照题干"\n',
            encoding="utf-8")

    @classmethod
    def _stop(cls) -> None:
        if getattr(cls, "process", None) is None:
            return
        cls.process.terminate()
        try:
            cls.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.process.kill()
            try:
                cls.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
        if cls.process.stdout is not None:
            cls.process.stdout.close()

    @classmethod
    def _cleanup(cls) -> None:
        deadline = time.time() + 5
        while True:
            try:
                cls.tmp.cleanup()
                break
            except (PermissionError, OSError):
                if time.time() >= deadline:
                    raise
                time.sleep(0.2)
        os.environ.clear()
        os.environ.update(cls._old_env)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop()
        cls._cleanup()

    # ------------------------------------------------------------------ 工具
    def _token(self) -> str:
        return self.token_file.read_text(encoding="utf-8").strip()

    def _mcp(self, messages: list[dict]) -> list[dict]:
        payload = "".join(json.dumps(message, ensure_ascii=False) + "\n" for message in messages)
        result = subprocess.run(
            [PY, "-IBu", str(MCP_SCRIPT)], input=payload.encode("utf-8"),
            capture_output=True, env=self.env, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace")[-2000:])
        return [json.loads(line) for line in result.stdout.decode("utf-8").splitlines() if line.strip()]

    def _call(self, name: str, arguments: dict) -> dict:
        replies = self._mcp([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
             "params": {"name": name, "arguments": arguments}},
        ])
        reply = next(item for item in replies if item.get("id") == 2)
        self.assertNotIn("error", reply, reply)
        return reply["result"]

    def _ok(self, name: str, arguments: dict) -> dict:
        result = self._call(name, arguments)
        self.assertFalse(result["isError"], result)
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        return result["structuredContent"]

    def _http(self, path: str, method: str = "GET", body: dict | None = None,
              token: str | None = None) -> tuple[int, dict | str]:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method)
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if token is not None:
            request.add_header(TOKEN_HEADER, token)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                raw = response.read().decode("utf-8")
                return response.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            exc.close()
            try:
                return exc.code, json.loads(raw)
            except ValueError:
                return exc.code, raw

    # ------------------------------------------------------------------ 用例
    def test_01_jsonrpc_handshake_and_errors(self) -> None:
        replies = self._mcp([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "prompts/list"},
            {"jsonrpc": "2.0", "id": 4, "method": "ping"},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call",
             "params": {"name": "no_such_tool", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call",
             "params": {"name": "get_questions", "arguments": {"ids": []}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
             "params": {"name": "get_questions", "arguments": {"ids": ["q_fixture0001"], "unknown": 1}}},
            {"jsonrpc": "2.0", "id": 8, "method": "nope"},
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
             "params": {"name": "get_related_questions", "arguments": {"id": "q_fixture0001"}}},
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call",
             "params": {"name": "get_shared_cart", "arguments": {"cart_id": "0" * 32}}},
            {"jsonrpc": "2.0", "id": 11, "method": "tools/call",
             "params": {"name": "get_paper", "arguments": {"paper_id": "pr_000000000001"}}},
        ])
        by_id = {item.get("id"): item for item in replies if "id" in item}
        self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-11-25")
        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "jiuzhang")
        tools = by_id[2]["result"]["tools"]
        names = [tool["name"] for tool in tools]
        for required in ("get_capabilities", "search_knowledge_points", "search_questions",
                         "get_questions", "get_question_images", "get_statistics",
                         "sample_questions", "submit_questions", "preview_import", "commit_import"):
            self.assertIn(required, names)
        self.assertEqual(len(names), 22)
        self.assertFalse(next(t for t in tools if t["name"] == "submit_questions")["annotations"]["readOnlyHint"])
        self.assertTrue(next(t for t in tools if t["name"] == "search_questions")["annotations"]["readOnlyHint"])
        self.assertEqual(len(by_id[3]["result"]["prompts"]), 5)
        self.assertEqual(by_id[4]["result"], {})
        self.assertEqual(by_id[5]["error"]["code"], -32602)
        self.assertTrue(by_id[6]["result"]["isError"])
        self.assertIn("请按工具说明检查参数", by_id[6]["result"]["content"][0]["text"])
        self.assertTrue(by_id[7]["result"]["isError"])
        self.assertEqual(by_id[8]["error"]["code"], -32601)
        self.assertTrue(by_id[9]["result"]["isError"])
        self.assertIn("变式组", by_id[9]["result"]["content"][0]["text"])
        self.assertTrue(by_id[10]["result"]["isError"])
        self.assertIn("选题篮", by_id[10]["result"]["content"][0]["text"])
        self.assertFalse(by_id[11]["result"]["isError"])

    def test_02_read_tools_against_temp_bank(self) -> None:
        caps = self._ok("get_capabilities", {})
        self.assertTrue(caps["query_read_only"] and caps["supports_question_creation"])
        self.assertEqual(caps["total_questions"], 3)
        self.assertEqual(caps["schema_version"], 30)
        self.assertTrue(caps["knowledge_points_available"])
        kps = self._ok("search_knowledge_points", {"query": "测试函数"})
        self.assertEqual(kps["items"][0]["code"], KNOWLEDGE_CODE)
        found = self._ok("search_questions", {"knowledge_point_codes": [KNOWLEDGE_CODE]})
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["items"][0]["id"], "q_fixture0001")
        self.assertNotIn("content", found["items"][0])
        source_hit = self._ok("search_questions", {"source": "2026测试卷"})
        self.assertEqual(source_hit["items"][0]["id"], "q_fixture0001")
        q = self._ok("search_questions", {"query": "x^2+1", "qtype": "solution",
                                          "difficulty": "L4", "has_answer": True})
        self.assertEqual([item["id"] for item in q["items"]], ["q_fixture0003"])
        images = self._ok("search_questions", {"has_content_images": True})
        self.assertEqual([item["id"] for item in images["items"]], ["q_fixture0002"])
        compact = self._ok("search_questions", {"query": "集合", "compact": True})
        self.assertTrue(compact["compact"])
        stats = self._ok("get_statistics", {"group_by": ["difficulty"]})
        self.assertEqual(sum(group["count"] for group in stats["groups"]), 3)
        self.assertIn({"difficulty": "L2", "count": 1}, stats["groups"])
        one = self._ok("sample_questions", {"sample_size": 1, "seed": "课堂"})
        again = self._ok("sample_questions", {"sample_size": 1, "seed": "课堂"})
        self.assertEqual(one, again)
        detail = self._ok("get_questions", {"ids": ["q_fixture0001", "q_fixture0002"]})
        self.assertEqual([item["id"] for item in detail["items"]],
                         ["q_fixture0001", "q_fixture0002"])
        first = detail["items"][0]
        self.assertEqual(first["answer_markdown"].splitlines()[0], "B")
        self.assertEqual(first["knowledge_points"][0]["code"], KNOWLEDGE_CODE)
        self.assertEqual(first["source_data"]["paper_title"], "2026测试卷")
        by_seq = self._ok("get_questions", {"seq_nums": [first["seq_num"]], "profile": "student"})
        self.assertEqual(by_seq["items"][0]["id"], "q_fixture0001")
        self.assertNotIn("answer", by_seq["items"][0])
        evidence = self._ok("get_questions", {"ids": ["q_fixture0001"], "profile": "evidence"})
        self.assertIn("org.jiuzhang.core-bank.grade", evidence["items"][0]["extensions"])
        self.assertTrue(self._call("get_questions", {"ids": ["q_missing00001"]})["structuredContent"]["missing_ids"])
        picture = self._call("get_question_images", {"id": "q_fixture0002"})
        self.assertFalse(picture["isError"])
        self.assertEqual(picture["structuredContent"]["width"], 12)
        self.assertEqual(picture["content"][1]["type"], "image")
        self.assertTrue(self._call("get_question_images", {"id": "q_fixture0002", "index": 2})["isError"])
        self.assertTrue(self._call("get_question_images",
                                   {"id": "q_fixture0002", "role": "review"})["isError"])
        self.assertTrue(self._call("get_questions", {"ids": ["q_fixture0001"], "seq_nums": [1]})["isError"])
        catalog = self._ok("get_import_catalog", {})
        self.assertEqual(catalog["version_code"], "jiuzhang")
        self.assertTrue(catalog["modules"])
        papers = self._ok("search_papers", {"query": "周测"})
        self.assertEqual(papers["items"][0]["paper_id"], "pr_000000000001")
        paper = self._ok("get_paper", {"paper_id": "pr_000000000001"})
        self.assertEqual(paper["items"][0]["id"], "q_fixture0001")
        planned = self._ok("plan_paper", {"groups": [
            {"count": 1, "score": 5, "qtype": "single_choice", "difficulty": "L2"}]})
        self.assertTrue(planned["complete"])
        self.assertEqual(planned["selection"]["ids"], ["q_fixture0001"])
        exported = self._ok("export_paper", {
            "title": "测试导出", "ids": ["q_fixture0001"], "paper_type": "quiz",
            "format": "tex", "edition": "student"})
        self.assertTrue(Path(exported["local_path"]).is_file())
        self.assertGreater(exported["bytes"], 100)

    def test_03_config_write_idempotent_and_reversible(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "jzo_mcp_cfg", PLUGIN_SOURCE_DIR / "org.jiuzhang.editor" / "backend" / "assistant_mcp" / "__init__.py",
            submodule_search_locations=[str(PLUGIN_SOURCE_DIR / "org.jiuzhang.editor" / "backend" / "assistant_mcp")])
        module = importlib.util.module_from_spec(spec)
        sys.modules["jzo_mcp_cfg"] = module
        spec.loader.exec_module(module)
        config = importlib.import_module("jzo_mcp_cfg.config")
        paths_module = importlib.import_module("jzo_mcp_cfg.paths")
        home = Path(self.tmp.name) / "cfg-home"
        home.mkdir()
        for client in ("workbuddy", "antigravity", "claude_desktop", "claude_code", "codex"):
            with self.subTest(client=client):
                target = config.assistant_config_paths(home, "darwin")[client]
                op = lambda action="status": config.client_config(  # noqa: E731
                    client, action, home=home, platform="darwin", operator_root=OPERATOR_ROOT)
                self.assertEqual(op()["state"], "available")
                self.assertFalse(target.exists())
                self.assertEqual(op("configure")["state"], "configured")
                raw = target.read_bytes()
                parsed = config._parse(raw.decode("utf-8-sig"), client == "codex")[1]["jiuzhang"]
                self.assertEqual(parsed["command"], str(Path(PY).absolute()))
                self.assertEqual(parsed["args"], ["-IBu", str(OPERATOR_ROOT / "scripts" / "jiuzhang_mcp.py")])
                self.assertEqual(op("configure")["state"], "configured")
                self.assertEqual(target.read_bytes(), raw)
                self.assertEqual(op("status")["state"], "configured")
                self.assertEqual(op("remove")["state"], "available")
                self.assertNotIn("jiuzhang", config._parse(
                    target.read_text(encoding="utf-8-sig"), client == "codex")[1])
        original = b'\xef\xbb\xbf{"flag":true, "label":"\\u4e2d", "fraction":0.12345678901234567890123456789}\r\n'
        target = config.assistant_config_paths(home, "win32")["claude_code"]
        target.write_bytes(original)
        op = lambda action: config.client_config(  # noqa: E731
            "claude_code", action, home=home, platform="win32", operator_root=OPERATOR_ROOT)
        self.assertEqual(op("configure")["state"], "configured")
        data = target.read_bytes()
        self.assertTrue(data.startswith(b"\xef\xbb\xbf") and data.endswith(b"\r\n"))
        self.assertIn(b"0.12345678901234567890123456789", data)
        self.assertEqual(op("remove")["state"], "available")
        expected = json.loads(original.decode("utf-8-sig"))
        expected.setdefault("mcpServers", {})
        self.assertEqual(json.loads(target.read_bytes().decode("utf-8-sig")), expected)
        codex_path = config.assistant_config_paths(home, "darwin")["codex"]
        codex_path.parent.mkdir(parents=True, exist_ok=True)
        codex_original = b'# preserve me\r\n[mcp_servers.other]\r\nargs = ["--flag"]\r\n'
        codex_path.write_bytes(codex_original)
        op_codex = lambda action: config.client_config(  # noqa: E731
            "codex", action, home=home, platform="darwin", operator_root=OPERATOR_ROOT)
        self.assertEqual(op_codex("configure")["state"], "configured")
        self.assertTrue(codex_path.read_bytes().startswith(codex_original))
        self.assertEqual(op_codex("remove")["state"], "available")
        self.assertEqual(codex_path.read_bytes(), codex_original)
        for client in ("doubao", "other"):
            self.assertEqual(config.client_config(client, home=home), {"state": "manual"})
            with self.assertRaises(config.SetupError):
                config.client_config(client, "configure", home=home)
        bad = config.assistant_config_paths(home, "darwin")["workbuddy"]
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_bytes(b'{"mcpServers":{"jiuzhang":{"command":"other"}}}')
        before = bad.read_bytes()
        with self.assertRaises(config.SetupError):
            config.client_config("workbuddy", "configure", home=home, platform="darwin",
                                 operator_root=OPERATOR_ROOT)
        self.assertEqual(bad.read_bytes(), before)
        self.assertEqual(paths_module.current_workspace_id(self.data), "default")

    def test_04_setup_http_requires_token_and_writes_temp_home(self) -> None:
        codex = self.home / ".codex" / "config.toml"
        codex.parent.mkdir(parents=True, exist_ok=True)
        original = '[mcp_servers.other]\nargs = ["--flag"]\n'
        codex.write_text(original, encoding="utf-8")
        status, body = self._http("/api/assistant/mcp/setup?client=codex")
        self.assertEqual(status, 200)
        self.assertEqual(body["state"], "available")
        self.assertIn("mcp_servers.jiuzhang", body["manual"])
        status, _ = self._http("/api/assistant/mcp/setup", "POST",
                               {"client": "codex", "action": "configure"}, token=None)
        self.assertEqual(status, 401)
        status, body = self._http("/api/assistant/mcp/setup", "POST",
                                  {"client": "codex", "action": "configure"}, token=self._token())
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "configured")
        self.assertEqual(body["probe"]["tools"], 22)
        configured = codex.read_text(encoding="utf-8")
        self.assertIn("[mcp_servers.jiuzhang]", configured)
        status, body = self._http("/api/assistant/mcp/setup", "POST",
                                  {"client": "codex", "action": "status"}, token=self._token())
        self.assertEqual(body["state"], "configured")
        status, body = self._http("/api/assistant/mcp/setup", "POST",
                                  {"client": "codex", "action": "remove"}, token=self._token())
        self.assertEqual(status, 200, body)
        self.assertEqual(body["state"], "available")
        self.assertEqual(codex.read_text(encoding="utf-8"), original)

    def test_05_submit_preview_commit_idempotent_and_deduped(self) -> None:
        question_a = {
            "content": r"已知函数 $g(x)=x+1$，则 $g(2)=$（ ）\begin{choices}\item $1$\item $2$\item $3$\item $4$\end{choices}",
            "answer_markdown": "答案：C\n代入得 $3$。", "question_type": "single_choice",
            "difficulty": "L2", "knowledge_points": [{"code": KNOWLEDGE_CODE}],
            "review": "助手自编题，请核对。", "source": "课堂练习",
        }
        question_b = {
            "content": "等差数列中 $a_1=1,d=2$，则 $a_5=$\\fillin。",
            "answer_markdown": "$9$。", "question_type": "fill_blank", "difficulty": "L1",
        }
        submission = {"title": "助手自测批", "questions": [question_a, question_b]}
        draft = self._ok("submit_questions", submission)
        batch_id = draft["batch_id"]
        self.assertEqual(len(batch_id), 32)
        self.assertEqual(draft["status"], "pending_review")
        self.assertEqual(draft["format_issues"], [])
        self.assertEqual(self._ok("submit_questions", submission)["batch_id"], batch_id)
        status = self._ok("get_submission_status", {"batch_id": batch_id})
        self.assertEqual(status["saved"], 0)
        preview = self._ok("preview_import", {"batch_id": batch_id})
        self.assertEqual(preview["ready_numbers"], [1, 2])
        self.assertEqual(preview["blocked"], [])
        self.assertEqual(preview["status"], "ready")
        token = preview["preview_token"]
        self.assertRegex(token, r"^[a-f0-9]{64}$")
        committed = self._ok("commit_import", {"batch_id": batch_id, "preview_token": token})
        self.assertEqual(committed["created_count"], 2)
        self.assertEqual(committed["status"], "saved")
        receipts = committed["receipts"]
        self.assertEqual([item["number"] for item in receipts], [1, 2])
        self.assertTrue(all(item["id"].startswith("q_") and not item["deleted"] for item in receipts))
        self.assertTrue(all(isinstance(item["seq_num"], int) for item in receipts))
        replay = self._ok("commit_import", {"batch_id": batch_id, "preview_token": token})
        self.assertEqual(replay["created_count"], 0)
        self.assertEqual(replay["receipts"], receipts)
        after = self._ok("preview_import", {"batch_id": batch_id})
        self.assertEqual(after["status"], "saved")
        self.assertNotIn("preview_token", after)
        detail = self._ok("get_questions", {"ids": [receipts[0]["id"]]})["items"][0]
        self.assertEqual(detail["review"], "助手自编题，请核对。")
        self.assertEqual(detail["source"], "课堂练习")
        # 同一题再提一次：主库查重必须拦下，不给预检码。
        duplicate = self._ok("submit_questions", {"title": "重复稿", "questions": [question_a]})
        dup_preview = self._ok("preview_import", {"batch_id": duplicate["batch_id"]})
        self.assertEqual(dup_preview["ready_numbers"], [])
        self.assertNotIn("preview_token", dup_preview)
        self.assertEqual(dup_preview["blocked"][0]["existing_ids"], [receipts[0]["id"]])
        # 批内重复：两道同题卡都不放行。
        same_batch = self._ok("submit_questions", {"title": "批内重复", "questions": [
            question_a, question_a]})
        batch_preview = self._ok("preview_import", {"batch_id": same_batch["batch_id"]})
        self.assertEqual(batch_preview["ready_numbers"], [])
        self.assertEqual([row["same_batch_numbers"] for row in batch_preview["blocked"]],
                         [[2], [1]])
        # 格式问题保留在待审区，只让通过项拿预检码。
        bad = dict(question_a, content="没有 choices 环境的单选题。", options=None)
        bad["question_type"] = "single_choice"
        mixed = self._ok("submit_questions", {"title": "混合批", "questions": [
            bad, {"content": "等比数列中 $b_1=2,q=3$，则 $b_3=$\\fillin。",
                  "answer_markdown": "18", "question_type": "fill_blank", "difficulty": "L3"}]})
        self.assertTrue(mixed["format_issues"])
        mixed_preview = self._ok("preview_import", {"batch_id": mixed["batch_id"]})
        self.assertEqual(mixed_preview["ready_numbers"], [2])
        self.assertEqual(mixed_preview["blocked"][0]["number"], 1)
        self.assertIn("choices", mixed_preview["blocked"][0]["reason"])
        status_record = self._ok("get_submission_status", {"batch_id": mixed["batch_id"]})
        self.assertNotIn("preview_token", status_record)

    def test_06_invalid_submit_and_auth_rejection(self) -> None:
        status, body = self._http("/api/assistant/mcp/submit", "POST", {"title": "x", "questions": []})
        self.assertEqual(status, 401)
        status, body = self._http("/api/assistant/mcp/submit", "POST",
                                  {"title": "x", "questions": []}, token="wrong-token")
        self.assertEqual(status, 401)
        stale = self._token()
        ok = self._ok("submit_questions", {"title": "鉴权批", "questions": [
            {"content": r"求 $1+1$。" + "\\fillin", "answer_markdown": "2",
             "question_type": "fill_blank", "difficulty": "L1"}]})
        self.assertNotEqual(self._token(), stale, "写令牌应使用后即焚并轮换")
        status, _ = self._http("/api/assistant/mcp/submit", "POST",
                               {"title": "旧令牌", "questions": []}, token=stale)
        self.assertEqual(status, 401)
        status, body = self._http(f"/api/assistant/mcp/batches/{ok['batch_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(body["batch_id"], ok["batch_id"])
        bad_type = self._call("submit_questions", {"title": "坏题型", "questions": [
            {"content": "题目", "question_type": "essay"}]})
        self.assertTrue(bad_type["isError"])
        self.assertIn("题型无效", bad_type["content"][0]["text"])
        bad_kp = self._call("submit_questions", {"title": "坏知识点", "questions": [
            {"content": "题目", "knowledge_points": [{"code": "no.such.code"}]}]})
        self.assertTrue(bad_kp["isError"])
        self.assertIn("未知知识点", bad_kp["content"][0]["text"])
        bad_path = self._call("submit_questions", {"title": "文件路径", "questions": [
            {"content": "见图 ![](/static/uploads/x.png)"}]})
        self.assertTrue(bad_path["isError"])
        self.assertIn("文件路径", bad_path["content"][0]["text"])
        material = self._call("read_import_material", {"material_id": "0" * 32})
        self.assertTrue(material["isError"])
        self.assertIn("材料", material["content"][0]["text"])
        corrections = self._call("propose_corrections", {"items": [{
            "id": "q_fixture0001", "revision_sha256": "0" * 64,
            "changes": {"content": "新题干"}, "reason": "理由"}]})
        self.assertTrue(corrections["isError"])
        self.assertIn("校订", corrections["content"][0]["text"])
        for token in (INITIAL_TOKEN, self._token()):
            self.assertNotIn(token, json.dumps(bad_path, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
