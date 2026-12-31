"""录题工作台后端源码紧凑化：去空白行/整行注释，多行 docstring 压成首行摘要。

只动 ``src/org.jiuzhang.editor/backend/**/*.py``：
- 空白行与整行注释行删除（字符串字面量内部的行、反斜杠续行保持原样）；
- 模块/类/函数多行 docstring 保留首行摘要为一行，单行 docstring 原样保留；
- 代码行内容与缩进不动，语法与运行时行为不变。

用法：python tools/bench/editor_compact_py.py [--check]
"""

from __future__ import annotations

import argparse
import ast
import io
import tokenize
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
BACKEND = BENCH_DIR.parents[1] / "src" / "org.jiuzhang.editor" / "backend"


def _docstring_ranges(src: str) -> dict[int, tuple[int, str]]:
    """起始行 → (结束行, 首行摘要)；覆盖模块/类/函数 docstring。"""
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return {}
    quotes = {id(n): ast.get_source_segment(src, n.value) for n in ast.walk(tree)
              if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    out: dict[int, tuple[int, str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        if not node.body:
            continue
        first = node.body[0]
        if not (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            continue
        start, end = first.lineno, first.end_lineno or first.lineno
        if end <= start:
            continue
        raw_lines = [line.strip() for line in first.value.value.splitlines()]
        summary = next((line for line in raw_lines if line), "")
        out[start] = (end, summary)
    return out


def _protected_lines(src: str, docs: dict[int, tuple[int, str]]) -> set[int]:
    """多行字符串（docstring 之外）覆盖的行号：这些行不删不改；docstring 另行压缩。"""
    protected: set[int] = set()
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return protected
    for token in toks:
        if token.type == tokenize.STRING and token.end[0] > token.start[0]:
            if token.start[0] in docs:
                continue
            for line in range(token.start[0], token.end[0] + 1):
                protected.add(line)
    return protected


def compact_py(src: str) -> str:
    lines = src.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    docs = _docstring_ranges(src)
    protected = _protected_lines(src, docs)
    # 注释行：tokenize 找到只含空白的 COMMENT 行
    comment_lines: set[int] = set()
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        toks = []
    for token in toks:
        if token.type == tokenize.COMMENT:
            line_no, col = token.start
            if line_no <= len(lines) and not lines[line_no - 1][:col].strip():
                comment_lines.add(line_no)
    out: list[str] = []
    i = 1
    continuation = False
    while i <= len(lines):
        line = lines[i - 1]
        if i in docs and i not in protected:
            end, summary = docs[i]
            indent = line[:len(line) - len(line.lstrip())]
            out.append(indent + (repr(summary) if summary else '""'))
            i = end + 1
            continuation = False
            continue
        if continuation:
            out.append(line.rstrip())
            continuation = line.rstrip().endswith("\\")
            i += 1
            continue
        if i in protected:
            out.append(line.rstrip())
            continuation = line.rstrip().endswith("\\")
            i += 1
            continue
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if i in comment_lines:
            i += 1
            continue
        out.append(line.rstrip())
        continuation = line.rstrip().endswith("\\")
        i += 1
    return "\n".join(out) + ("\n" if out else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    before = after = files = 0
    for path in sorted(BACKEND.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        new = compact_py(text)
        # 语法自检：压完必须仍可编译
        try:
            compile(new, str(path), "exec")
        except SyntaxError as exc:
            print("SYNTAX FAIL", path, exc)
            return 1
        files += 1
        before += len(text.splitlines())
        after += len(new.splitlines())
        if args.check:
            continue
        if new != text:
            path.write_text(new, encoding="utf-8")
    print("files", files, "lines", before, "->", after)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
