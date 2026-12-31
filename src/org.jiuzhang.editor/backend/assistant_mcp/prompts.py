"""九章 MCP 提示词模板（不读题库，纯文案）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
参照参考项目 ``mathbank/mcp_prompts.py`` 的模板结构，改写为九章算子的
检索/录入/组卷/核对能力；不再承诺选题篮共享、校订队列与助手暂存选题。
"""

from __future__ import annotations

import unicodedata
from typing import NamedTuple


class Example(NamedTuple):
    title: str
    description: str
    argument: str
    default: str
    text: str


EXAMPLES = {
    "submit_practice": Example(
        "录几道新题进待审", "按考点识题、解题并提交待审，正式入库前先预检。", "topic", "函数单调性",
        "请用九章算子 MCP 围绕「{}」整理 3 道新题（先查知识点编码与题型/难度取值），"
        "用 submit_questions 暂存到待审工作区，列出 format_issues；"
        "不要直接入库，等我确认后再 preview_import 和 commit_import。"),
    "plan_practice": Example(
        "分组选题回网页组卷", "选两道单选和一道解答，够题后给出题号供组卷页入篮。", "topic", "函数单调性",
        "请用九章算子 MCP 围绕「{}」选 2 道单选题，每题 5 分，再选 1 道解答题，10 分。"
        "要求有答案，核对题干和配图，列出题号、出处和缺口。只读，不改题不入库。"),
    "follow_up_quiz": Example(
        "参考上次试卷", "读取最近保存的同名试卷记录，参考结构另选题并避开旧题。", "title", "周测",
        "请在九章算子 MCP 找到最近保存、标题含「{}」的试卷记录，告诉我卷名、题型和分值。"
        "沿用这个结构另选题，用 exclude_ids 避开原卷题目，先给题号和缺口，等我确认。"),
    "read_figures": Example(
        "只看题干和配图", "查看三道题的学生题干和题干图，省略答案与解析。", "topic", "立体几何",
        "请从九章算子 MCP 找 3 道带题干图的「{}」题，一起给出题号、出处、完整题干和题干图。"
        "只读学生题干（profile=student），不要答案或解析。缺图请标明。"),
    "check_originals": Example(
        "只读核对已有题目", "复核指定原题与解析，指出疑点；九章 MCP 暂不提供校订队列。", "numbers", "#1、#2",
        "请核对九章算子题库中列表序号 {} 的原题、解析、配图和来源记录。逐题独立验算，"
        "列出存疑处与依据，不要修改题库，不调用额外模型 API。"),
}


def list_prompts() -> list[dict[str, object]]:
    labels = {"title": "卷名关键词", "topic": "考点或主题", "numbers": "列表序号"}
    return [
        {"name": name, "title": item.title, "description": item.description,
         "arguments": [{"name": item.argument, "required": False,
                        "description": labels[item.argument] + f"，默认“{item.default}”"}]}
        for name, item in EXAMPLES.items()
    ]


def examples() -> list[dict[str, str]]:
    return [{"name": key, "title": item.title, "text": item.text.format(item.default)}
            for key, item in EXAMPLES.items()]


def get_prompt(name: object, arguments: object) -> dict[str, object]:
    item = EXAMPLES.get(name) if isinstance(name, str) else None
    if not item or not isinstance(arguments, dict) or arguments.keys() - {item.argument}:
        raise ValueError("请按模板名称及参数填写")
    value = arguments.get(item.argument, item.default)
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= 80
            or any(c in "「」" or unicodedata.category(c) in {"Cc", "Cs", "Zp", "Zl"} for c in value)):
        raise ValueError("请输入 1 至 80 字的单行考点或卷名，省略时使用示例值")
    return {"description": item.description, "messages": [
        {"role": "user", "content": {"type": "text", "text": item.text.format(value.strip())}}
    ]}


__all__ = ["EXAMPLES", "examples", "get_prompt", "list_prompts"]
