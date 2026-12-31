"""三个插件 dist 前端资源的保守压缩（CSS 去注释/合并规则行；JS 去注释空行 + 安全合并行）。

用法（插件仓根目录）：
    python tools/bench/bank_compact_dist.py --check
    python tools/bench/bank_compact_dist.py --apply
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIST_ROOTS = (
    ROOT / "src/org.jiuzhang.bank-engine/dist",
    ROOT / "src/org.jiuzhang.paper-gen/dist",
    ROOT / "src/org.jiuzhang.lecture/dist",
)
# 该文件被底座契约测试按多行缩进正则检查（DcEmbedded 块），保持原样不压。
SKIP_JS = {ROOT / "src/org.jiuzhang.bank-engine/dist/dict/main.js"}
LICENSE_HINTS = ("AGPL", "JudgePeach", "Copyright", "@license", "SPDX", "许可证", "许可")


def strip_js_comments(src: str) -> str:
    out: list[str] = []
    i, n = 0, len(src)
    state = "code"
    expr_depth: list[int] = []
    regex_allowed = True

    def prev_sig() -> str:
        for ch in reversed(out):
            if ch not in " \t\r\n":
                return ch
        return ""

    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if state == "code":
            if c == "/" and nxt == "/":
                j = src.find("\n", i)
                if j < 0:
                    break
                out.append("\n")
                i = j + 1
                continue
            if c == "/" and nxt == "*":
                j = src.find("*/", i + 2)
                if j < 0:
                    break
                body = src[i:j + 2]
                if any(hint in body for hint in LICENSE_HINTS):
                    out.append(body)
                elif "\n" in body:
                    out.append("\n")
                else:
                    out.append(" ")
                i = j + 2
                continue
            if c in ("'", '"'):
                q = c
                out.append(c)
                i += 1
                while i < n:
                    ch = src[i]
                    out.append(ch)
                    i += 1
                    if ch == "\\" and i < n:
                        out.append(src[i])
                        i += 1
                        continue
                    if ch == q or ch == "\n":
                        break
                regex_allowed = False
                continue
            if c == "`":
                out.append(c)
                i += 1
                state = "template"
                continue
            if c == "/":
                ps = prev_sig()
                if regex_allowed or ps in "(=:[,!&|?{;+-*%<>~^" or ps == "":
                    out.append(c)
                    i += 1
                    in_class = False
                    while i < n:
                        ch = src[i]
                        out.append(ch)
                        i += 1
                        if ch == "\\" and i < n:
                            out.append(src[i])
                            i += 1
                            continue
                        if ch == "[":
                            in_class = True
                        elif ch == "]":
                            in_class = False
                        elif ch == "/" and not in_class:
                            break
                        elif ch == "\n":
                            break
                    regex_allowed = False
                    continue
            out.append(c)
            if not c.isspace():
                regex_allowed = c in "(=:[,!&|?{;+-*%<>~^"
            i += 1
            continue
        if state == "template":
            if c == "\\":
                out.append(c)
                if i + 1 < n:
                    out.append(src[i + 1])
                    i += 2
                else:
                    i += 1
                continue
            if c == "`":
                out.append(c)
                i += 1
                state = "code"
                regex_allowed = False
                continue
            if c == "$" and nxt == "{":
                out.append("${")
                i += 2
                state = "expr"
                expr_depth.append(1)
                continue
            out.append(c)
            i += 1
            continue
        # template expression
        if c in ("'", '"'):
            q = c
            out.append(c)
            i += 1
            while i < n:
                ch = src[i]
                out.append(ch)
                i += 1
                if ch == "\\" and i < n:
                    out.append(src[i])
                    i += 1
                    continue
                if ch == q or ch == "\n":
                    break
            continue
        if c == "`":
            out.append(c)
            i += 1
            while i < n:
                ch = src[i]
                out.append(ch)
                i += 1
                if ch == "\\" and i < n:
                    out.append(src[i])
                    i += 1
                    continue
                if ch == "`":
                    break
            continue
        if c == "{":
            expr_depth[-1] += 1
            out.append(c)
            i += 1
            continue
        if c == "}":
            expr_depth[-1] -= 1
            out.append(c)
            i += 1
            if expr_depth[-1] == 0:
                expr_depth.pop()
                state = "template"
            continue
        if c == "/" and nxt == "/":
            j = src.find("\n", i)
            if j < 0:
                break
            out.append("\n")
            i = j + 1
            continue
        if c == "/" and nxt == "*":
            j = src.find("*/", i + 2)
            if j < 0:
                break
            body = src[i:j + 2]
            out.append(body if any(hint in body for hint in LICENSE_HINTS) else " ")
            i = j + 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _backtick_toggles(line: str) -> int:
    toggles = 0
    escaped = False
    for ch in line:
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "`":
            toggles += 1
    return toggles


def compact_js(src: str, max_len: int = 300) -> str:
    lines = strip_js_comments(src).splitlines()
    result: list[str] = []
    in_template = False
    idx = 0
    while idx < len(lines):
        raw = lines[idx]
        protected = in_template
        toggles = _backtick_toggles(raw)
        if toggles % 2 == 1:
            in_template = not in_template
        if protected or toggles:
            result.append(raw)
            idx += 1
            continue
        s = raw.strip()
        if not s:
            idx += 1
            continue
        while idx + 1 < len(lines):
            nxt_raw = lines[idx + 1]
            nxt = nxt_raw.strip()
            if not nxt:
                idx += 1
                continue
            if _backtick_toggles(nxt_raw):
                break
            if s[-1] not in "{(,=+-*&|!<>.?:;":
                break
            if len(s) + 1 + len(nxt) > max_len:
                break
            if nxt.startswith(("//", "/*")):
                break
            s = s + " " + nxt
            idx += 1
        result.append(s)
        idx += 1
    return "\n".join(result) + "\n"


def compact_css(src: str) -> str:
    out: list[str] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "*":
            j = src.find("*/", i + 2)
            body = src[i:j + 2] if j >= 0 else src[i:]
            out.append(body if any(hint in body for hint in LICENSE_HINTS) else " ")
            i = (j + 2) if j >= 0 else n
            continue
        if c in ("'", '"'):
            q = c
            out.append(c)
            i += 1
            while i < n:
                ch = src[i]
                out.append(ch)
                i += 1
                if ch == "\\" and i < n:
                    out.append(src[i])
                    i += 1
                    continue
                if ch == q:
                    break
            continue
        if c.isspace():
            while i < n and src[i].isspace():
                i += 1
            out.append(" ")
            continue
        out.append(c)
        i += 1
    text = "".join(out)
    # 保留 `.cls {` 与 `prop: value` 的空格形态（既有契约测试按此断言）；只压缩进与空行。
    text = re.sub(r"\s*;", ";", text)
    text = re.sub(r"\s*,\s*", ",", text)
    text = re.sub(r"\s*\{", " {", text)
    text = re.sub(r"\{\s*", "{ ", text)
    text = re.sub(r"\s*\}", "}", text)
    text = text.replace("}", "}\n")
    return "\n".join(line.strip() for line in text.splitlines() if line.strip()) + "\n"


def _files() -> list[Path]:
    files: list[Path] = []
    for root in DIST_ROOTS:
        files.extend(sorted(p for p in root.rglob("*.js") if p not in SKIP_JS))
        files.extend(sorted(root.rglob("*.css")))
    return files


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    files = _files()
    before = after = 0
    if args.check:
        tmp = Path(tempfile.mkdtemp(prefix="compact-"))
        try:
            for path in files:
                src = path.read_text(encoding="utf-8")
                new = compact_js(src) if path.suffix == ".js" else compact_css(src)
                before += len(src.splitlines())
                after += len(new.splitlines())
                target = tmp / path.name
                target.write_text(new, encoding="utf-8", newline="\n")
                if path.suffix == ".js":
                    proc = subprocess.run(
                        ["node", "--check", str(target)],
                        capture_output=True, text=True,
                    )
                    if proc.returncode != 0:
                        print("SYNTAX FAIL", path, proc.stderr[:500])
                        return 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        print(f"check ok: files={len(files)} lines {before} -> {after}")
        return 0
    if args.apply:
        for path in files:
            src = path.read_text(encoding="utf-8")
            new = compact_js(src) if path.suffix == ".js" else compact_css(src)
            before += len(src.splitlines())
            after += len(new.splitlines())
            path.write_text(new, encoding="utf-8", newline="\n")
        print(f"applied: files={len(files)} lines {before} -> {after} (saved {before - after})")
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
