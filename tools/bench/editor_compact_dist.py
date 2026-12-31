"""录题工作台 dist 静态脚本紧凑化：合并连续代码行为单行、保留注释/文档行。

- 只动 ``src/org.jiuzhang.editor/dist/**/*.js``；
- 保留整行注释与块注释（不丢模块说明），去掉空白行与缩进；
- 字符串 / 正则 / 注释用词法扫描区分，避免把 ``//`` 误当注释；
- 以空格连接相邻代码行，保持与换行相同的词法分隔；限制产生式（return 等）
  单独成行处补分号；行尾注释所在行保持换行。
- 幂等：对已紧凑文件重复执行结果不变（代码行本已单行）。

用法：python tools/bench/editor_compact_dist.py [--check]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
DIST = BENCH_DIR.parents[1] / "src" / "org.jiuzhang.editor" / "dist"

_KEYWORDS_BEFORE_REGEX = {
    "return", "case", "throw", "typeof", "instanceof", "in", "of", "new",
    "delete", "void", "yield", "await", "else", "do", "if", "while", "for",
    "switch", "with",
}
_RESTRICTED_END = re.compile(r"(?:^|[^\w$])(return|throw|break|continue|yield|debugger)\s*$")
_INCDEC_END = re.compile(r"(?:\+\+|--)\s*$")


def _scan_line(line: str, in_block: bool, prev_allowed: bool) -> dict:
    """扫一行：返回代码段 / 行尾注释 / 块注释状态与末尾正则起始上下文。"""
    code_chars: list[str] = []
    comment_at = -1
    i = 0
    n = len(line)
    quote = ""
    in_regex = False
    regex_class = False
    prev_char = ""
    prev_word = ""
    word = ""
    while i < n:
        c = line[i]
        if in_block:
            if c == "*" and i + 1 < n and line[i + 1] == "/":
                in_block = False
                if code_chars:
                    code_chars.append(" ")
                i += 2
                continue
            i += 1
            continue
        if quote:
            if c == "\\":
                code_chars.append(line[i:i + 2])
                i += 2
                continue
            if c == quote:
                quote = ""
                prev_allowed = False
                prev_char = c
            code_chars.append(c)
            i += 1
            continue
        if in_regex:
            if c == "\\":
                code_chars.append(line[i:i + 2])
                i += 2
                continue
            if c == "[" and not regex_class:
                regex_class = True
            elif c == "]" and regex_class:
                regex_class = False
            elif c == "/" and not regex_class:
                in_regex = False
                code_chars.append(c)
                i += 1
                while i < n and line[i].isalpha():
                    code_chars.append(line[i])
                    i += 1
                prev_allowed = False
                prev_char = "/"
                continue
            code_chars.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n:
            nxt = line[i + 1]
            if nxt == "/":
                comment_at = i
                break
            if nxt == "*":
                in_block = True
                i += 2
                continue
            if prev_allowed:
                in_regex = True
                regex_class = False
                code_chars.append(c)
                i += 1
                continue
        if c in "\"'":
            quote = c
            code_chars.append(c)
            i += 1
            continue
        if c.isspace():
            code_chars.append(" ")
            i += 1
            continue
        code_chars.append(c)
        if c.isalnum() or c in "_$":
            word += c
        else:
            if word:
                prev_word = word
                prev_allowed = word in _KEYWORDS_BEFORE_REGEX
                word = ""
            if c in "([{:;,=!?&|+-*%^~<>":
                prev_allowed = True
            elif c in ")]}":
                prev_allowed = False
            elif c == ".":
                prev_allowed = False
            else:
                prev_allowed = False
            prev_char = c
        i += 1
    if word:
        prev_word = word
        prev_allowed = word in _KEYWORDS_BEFORE_REGEX
    code = "".join(code_chars).strip()
    comment = line[comment_at:].strip() if comment_at >= 0 else ""
    return {
        "code": code,
        "comment": comment,
        "in_block": in_block,
        "prev_allowed": prev_allowed,
        "had_code": bool(code),
    }


def compact_js(text: str) -> str:
    out: list[str] = []
    chunk: list[str] = []
    in_block = False
    prev_allowed = True
    force_break = False

    def flush() -> None:
        nonlocal chunk
        if chunk:
            out.append(" ".join(part for part in chunk if part))
            chunk = []

    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    for raw in lines:
        stripped = raw.strip()
        # 纯块注释续行 / 空行
        if not stripped:
            continue
        at_line_start = not chunk
        info = _scan_line(raw, in_block, prev_allowed)
        in_block = info["in_block"]
        prev_allowed = info["prev_allowed"]
        code = info["code"]
        comment = info["comment"]
        is_comment_only = (not code) and (comment or stripped.startswith(("*", "/*", "//")))
        if is_comment_only:
            flush()
            out.append(raw.rstrip())
            force_break = False
            continue
        if not code:
            # 块注释内部行：原样保留
            flush()
            out.append(raw.rstrip())
            continue
        # 行内有代码；块注释未闭合则保持本行独立，后续行按注释原样保留
        if info["in_block"]:
            flush()
            out.append(raw.rstrip())
            continue
        piece = code + (" " + comment if comment else "")
        if chunk and force_break:
            flush()
        if chunk:
            chunk.append(piece)
        else:
            chunk = [piece]
        force_break = bool(comment) or bool(_RESTRICTED_END.search(code)) \
            or bool(_INCDEC_END.search(code)) or code.endswith("\\")
        if force_break:
            # 限制产生式：显式补分号更安全（原换行处发生 ASI）
            if not comment and (_RESTRICTED_END.search(code) or _INCDEC_END.search(code)):
                chunk[-1] = piece + ";"
            flush()
    flush()
    return "\n".join(out) + ("\n" if out else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    before = after = files = 0
    for path in sorted(DIST.rglob("*.js")):
        text = path.read_text(encoding="utf-8")
        new = compact_js(text)
        files += 1
        before += len(text.splitlines())
        after += len(new.splitlines())
        if args.check:
            if new != text:
                print("WOULD CHANGE", path.relative_to(DIST), len(text.splitlines()), "->",
                      len(new.splitlines()))
            continue
        path.write_text(new, encoding="utf-8")
    print("files", files, "lines", before, "->", after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
