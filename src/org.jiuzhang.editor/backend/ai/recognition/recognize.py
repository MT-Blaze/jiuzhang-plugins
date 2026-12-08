"""单题 AI 识别（人机共驾 · 方案 A）。

模型只负责「看题图，吐结构化正文」，环境骨架由 :mod:`app.core.ai.recognition.exam_source`
统一套壳。任何失败都收敛成 ``{ok: false, detail}``，绝不抛给前端弹窗——
按钮点红点、详细现场进报错诊断即可。

出网前必须已有任务指派（OCR / 解题 / 元数据），且只读本地工作区里的图片；
前端交来的路径一律按白名单前缀解析，绝不认绝对路径与 ``..``。
"""

from __future__ import annotations

import base64
import logging
import re
import time
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from jzo_plugin_sdk import wire
from ..platform import center as ai_center
from ..platform.client import OpenAICompatibleProvider
from .exam_source import OPTION_KEYS, build_exam_source
from jzo_plugin_sdk.config import settings
from jzo_plugin_sdk.content import latex_norm, latex_style_dict, question_parser, question_text
from . import type_guard

logger = logging.getLogger(__name__)

MAX_IMAGES = 3
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_CONTEXT_CHARS = 12000
QUESTION_TYPES = set(type_guard.QUESTION_TYPES)
# 契约 3.0 起难度是 L1–L5（dict_difficulties 五行）；识别端不许只认前四档。
DIFFICULTIES = {"L1", "L2", "L3", "L4", "L5"}
# 解题座的输出上限：4000 会把长解答题截成半截 JSON（B-001 的 12/20/21/22 实测）。
SOLVE_MAX_TOKENS = 8000
# 服务端各家写法不一，能表示「撞上限被截断」的都算。
TRUNCATED_FINISH_REASONS = frozenset({"length", "max_tokens", "truncated"})
SOLVE_RETRY_SUFFIX = (
    "\n注意：上一轮输出被截断了。这次只输出答案，解析省略到 300 字以内；"
    "最后一行仍写「答案：<答案>」。"
)
# 解析末尾的答案行：容忍 Markdown 粗体/引用符号与全角冒号。
_ANSWER_LINE_RE = re.compile(r"^[\s>*#_\-]*答案\s*[:：]\s*(.*?)\s*$")
IMAGE_SUFFIX_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

SYSTEM_PROMPT = (
    r"""你是数学试卷录题助手。看题图，只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。
字段：
- "type": "single_choice" | "multiple_choice" | "fill_blank" | "solution" | "proof"
- "stem": 题干正文（含公式，行内公式用 $...$，不要带题号，不要带选项，不要写 \begin/\end 环境）
- "options": [{"key":"A","content":"..."}]，非选择题给空数组
- "answer": 原图里印出的答案（选择题照抄字母如 "A"/"AB"；填空/解答照抄最终结果）；图里没有答案就留空串
- "solution": 原图里印出的解析正文（不含「答案：」三个字）；图里没有解析就留空串
- "question_no": 原卷题号（图上看不清就留空串）
- "difficulty": "L1" | "L2" | "L3" | "L4" | "L5"（拿不准就 "L2"）
"""
    + type_guard.PROMPT_RULES
    + r"""
铁律：只转录看得见的内容，看不清就留空串；答案与解析只能照抄原图，绝不自己解题、推导或补写；绝不编造答案、选项或题号。
公式：行内公式只用 $...$，独立公式只用 $$...$$，不要写 \( \) 或 \[ \]。
标点：照抄原卷标点；原卷有顿号/逗号就保留，原卷没有并列标点就直接输出变量，不要自行添加。
"""
)

SOLVE_SYSTEM_PROMPT = r"""你是数学解题助手。老师已经录好一道题，你只负责补答案与解析，不改题干、不改选项。
只输出解析正文，不要 JSON，不要 Markdown 代码块，不要解释。
格式（严格照做）：
- 先写完整解析正文：推导步骤，公式用 $...$；正文里不要再写「答案：」三个字；
- 选择题：逐项判断 A、B、C、D 每个选项是否正确，把所有正确选项的字母按字母序写成
  连续串（多选写连续字母如 AD）；只有一个正确才写一个字母；
- 填空题写最终值，解答题写最终结果；
- 解析写完后，另起单独一行写「答案：<答案>」。
铁律：
1. 数学事实必须正确；题干已给答案时以其为准，只补推导，不另造答案。
2. 不得编造题干里没有的条件、数值或图形；信息不足就在解析里说明。
3. 解析不能为空；答案只写在最后一行，且必须与解析正文推导出的结论一致。
4. 选择题可能有不止一个正确选项：不要默认只有一个，也不要因为题目常见就只写一个；
   以你逐项判断的结果为准，把所有正确字母写全。
"""


def _mark_answer(question: dict[str, Any], task: str) -> dict[str, Any]:
    """产出了答案就按任务类型挂来源标记；没答案就一个字都不加。

    识别/转写（`ocr`）只是把图上印着的答案读下来，来源仍是原卷 → `original`；
    解题（`solve`）是模型自己推导 → `ai_solved`。分流规则住在
    `ingest.answer_extract.source_for_task`，认不出的任务保守按 `ai_solved`。
    延迟 import：识别模块与录题后端互不依赖顶层加载顺序。
    """
    from ...ingest import answer_extract

    if isinstance(question, dict) and str(question.get("answer") or "").strip():
        answer_extract.mark_answer_source(
            question, answer_extract.source_for_task(task))
    return question


def _resolve_image(uri: str) -> tuple[str, str]:
    """同源图片路径 → data URL。返回 ``(data_url, 失败原因)``。"""
    text = str(uri or "").strip()
    if not text:
        return "", "题图路径为空"
    if text.startswith("data:image/"):
        if len(text) > 12 * 1024 * 1024:
            return "", "题图 data URL 过大"
        return text, ""
    parsed = urlparse(text)
    if parsed.scheme or parsed.netloc or parsed.query:
        return "", "只接受本地工作区图片路径"
    roots = (
        ("/static/pending/", settings.pending_assets_dir),
        ("/static/uploads/", settings.uploads_dir),
        ("/static/pool/", settings.pool_assets_dir),
    )
    for prefix, root in roots:
        if not text.startswith(prefix):
            continue
        relative = text[len(prefix):]
        if not relative or "/" in relative or "\\" in relative or relative.startswith("."):
            return "", "图片路径非法"
        target = Path(root) / relative
        if target.is_symlink() or not target.is_file():
            return "", "题图不存在"
        mime = IMAGE_SUFFIX_MIME.get(target.suffix.lower())
        if mime is None:
            return "", "题图格式不支持"
        try:
            raw = target.read_bytes()
        except OSError as exc:
            return "", f"题图读取失败：{exc}"
        if not raw or len(raw) > MAX_IMAGE_BYTES:
            return "", "题图为空或超过 8 MiB"
        return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii"), ""
    return "", "只接受 /static/pending、/static/uploads、/static/pool 下的图片"


def _strip_fences(content: str) -> str:
    text = str(content or "").strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.I)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    return text


def _raw_text(value: Any, limit: int) -> str:
    return unicodedata.normalize("NFC", str(value or "")).strip()[:limit]


def _clean_text(value: Any, limit: int) -> str:
    """模型给的正文先过写库清洗：``\\(`` / ``\\[`` 归一成 ``$`` / ``$$``，
    再按写法字典补显式脚本与相邻变量的细空格。不合规的公式语法绝不落库。"""
    text = unicodedata.normalize("NFC", str(value or "")).strip()
    text = question_parser.normalize_latex(text)
    text = latex_norm.clean(text)["text"]
    return text[:limit]


def _normalize_type(raw: Any, options: list[dict[str, str]], answer: Any) -> str:
    kind, reason = type_guard.resolve_type(raw, options=options, answer=answer)
    if kind is None:
        raise type_guard.TypeUnresolved(reason, raw)
    return kind


def normalize_question(document: dict[str, Any], context: dict[str, Any],
                       warnings: list[str] | None = None) -> dict[str, Any]:
    """模型输出 → 契约口径的结构化题；缺什么就老实留空，不猜。

    折行/记号/作答位统一走 ``question_text.clean_recognized_text``（军令 #52）；
    合并时的「短数字碎片」警告经 ``warnings`` 交回调用方，不吞掉。
    """
    warnings = warnings if warnings is not None else []
    stem = _clean_text(document.get("stem"), 8000)
    stem = re.sub(r"\\begin\{(question|problem)\}", "", stem)
    stem = re.sub(r"\\end\{(question|problem)\}", "", stem)
    stem = re.sub(r"\\begin\{choices\}[\s\S]*?\\end\{choices\}", "", stem).strip()
    options: list[dict[str, str]] = []
    raw_options = document.get("options")
    if isinstance(raw_options, list):
        for index, option in enumerate(raw_options[: len(OPTION_KEYS)]):
            if isinstance(option, dict):
                content = _clean_text(option.get("content"), 2000)
                key = _raw_text(option.get("key"), 4) or OPTION_KEYS[index]
            else:
                content = _clean_text(option, 2000)
                key = OPTION_KEYS[index]
            if content:
                options.append({"key": key, "content": content})

    answer = document.get("answer")
    if isinstance(answer, list):
        answer_text = "".join(str(item) for item in answer)
    elif isinstance(answer, dict):
        answer_text = str(answer.get("final") or answer.get("content") or "")
    else:
        answer_text = str(answer or "")
    kind = _normalize_type(document.get("type"), options, answer_text)

    solution = document.get("solution")
    if solution is None:
        solution = document.get("analysis")
    if isinstance(solution, dict):
        solution = solution.get("content") or solution.get("final") or ""

    question_no = _raw_text(document.get("question_no") or context.get("question_no"), 20)
    difficulty = _raw_text(document.get("difficulty"), 4).upper()
    if difficulty not in DIFFICULTIES:
        difficulty = _raw_text(context.get("difficulty"), 4).upper()
    if difficulty not in DIFFICULTIES:
        difficulty = "L2"

    cleaned = question_text.clean_recognized_text(stem, kind, "题干")
    warnings.extend(cleaned["warnings"])
    stem = cleaned["text"]
    for index, option in enumerate(options):
        label = "选项%s" % (option["key"] or chr(ord("A") + index))
        polished = question_text.clean_recognized_text(option["content"], "", label)
        option["content"] = polished["text"]
        warnings.extend(polished["warnings"])
    polished_solution = question_text.clean_recognized_text(
        _clean_text(solution, 8000), "", "解析")
    warnings.extend(polished_solution["warnings"])

    return {
        "type": kind,
        "stem": stem,
        "options": options if kind in ("single_choice", "multiple_choice") else [],
        "answer": _clean_text(answer_text, 2000),
        "solution": polished_solution["text"],
        "question_no": question_no,
        "difficulty": difficulty,
    }


def _context_question(context: dict[str, Any]) -> dict[str, Any]:
    """前端交来的现有题目 → 可回传的契约题；只认已知字段，不猜。"""
    raw_type = str((context or {}).get("type") or "").strip()
    kind = raw_type if raw_type in QUESTION_TYPES else "solution"
    options: list[dict[str, str]] = []
    for index, option in enumerate((context or {}).get("options") or []):
        if not isinstance(option, dict):
            continue
        content = _raw_text(option.get("content"), 2000)
        if not content:
            continue
        key = _raw_text(option.get("key"), 4) or OPTION_KEYS[min(index, len(OPTION_KEYS) - 1)]
        options.append({"key": key, "content": content})
    if kind not in ("single_choice", "multiple_choice"):
        options = []
    difficulty = _raw_text((context or {}).get("difficulty"), 4).upper()
    return {
        "type": kind,
        "stem": _raw_text((context or {}).get("stem"), 8000),
        "options": options,
        "answer": _raw_text((context or {}).get("answer"), 2000),
        "solution": _raw_text((context or {}).get("solution"), 8000),
        "question_no": _raw_text((context or {}).get("question_no"), 20),
        "difficulty": difficulty if difficulty in DIFFICULTIES else "L2",
    }


def _split_answer_line(text: str) -> tuple[str, str]:
    """解析正文 → (正文, 末尾「答案：…」行的答案)；没有答案行时答案为空串。"""
    lines = str(text or "").replace("\r\n", "\n").split("\n")
    for index in range(len(lines) - 1, -1, -1):
        match = _ANSWER_LINE_RE.match(lines[index])
        if not match:
            continue
        answer = match.group(1).strip(" *_").strip()
        if not answer:
            continue
        body = "\n".join(lines[:index] + lines[index + 1:]).strip()
        return body, answer
    return str(text or "").strip(), ""


def _parse_solve_content(content: str) -> tuple[str, str, str, str]:
    """模型输出 → (解析正文, 答案, 答案来源, note)。

    新提示词只要求「正文 + 末尾答案行」；模型若仍按旧契约回 JSON，也照样能读，
    并从 JSON 的 answer 字段兜底。答案来源只有两种：solution（末尾答案行）与
    fallback（模型 answer 字段），调用方把后者如实标出去。
    """
    text = str(content or "").strip()
    document: dict[str, Any] | None = None
    fenced = _strip_fences(text)
    if fenced.lstrip().startswith("{"):
        try:
            loaded = wire.loads(fenced)
        except (TypeError, ValueError):
            loaded = None
        if isinstance(loaded, dict):
            document = loaded
    if document is not None:
        solution = document.get("solution")
        if solution is None:
            solution = document.get("analysis")
        if isinstance(solution, dict):
            solution = solution.get("content") or solution.get("final") or ""
        body, from_tail = _split_answer_line(str(solution or ""))
        note = _raw_text(document.get("note"), 200)
        if from_tail:
            return body, from_tail, "solution", note
        return (str(solution or "").strip(),
                type_guard.answer_text(document.get("answer")).strip(),
                "fallback", note)
    body, from_tail = _split_answer_line(text)
    if from_tail:
        return body, from_tail, "solution", ""
    return body, "", "fallback", ""


async def solve(context: dict[str, Any] | None = None) -> dict[str, Any]:
    """【解析本题】：只补答案与解析，题干与选项原样保留。

    不需要题图：老师往往已经识别并改过题干，再让模型看图只会多烧一遍 token。
    答案与解析来自同一份输出——解析正文末尾的「答案：」行是唯一答案来源，
    抽不到才回退模型 answer 字段（answer_source=fallback），两者不会互相矛盾。
    """
    question = _context_question(context or {})
    if not question["stem"]:
        return {"ok": False, "detail": "这道题还没有题干：先识别本题或手输题干，再点解析。"}
    binding = ai_center.resolve_task("solve")
    if not binding.is_configured:
        return {
            "ok": False,
            "detail": "「解题」还没指派可用的模型：先在【API 配置】里填账号、指派任务并保存。",
        }
    # 不把录入的题型交给模型：第 9–12 题正是被录成 single_choice 的多选题，
    # 把 type 一起发过去，模型会照着「本题为单选题」自圆其说，只肯写一个字母。
    payload = {
        "stem": question["stem"],
        "options": question["options"],
        "answer": question["answer"],
    }
    client = OpenAICompatibleProvider(
        api_key=binding.api_key,
        base_url=binding.base_url,
        default_model=binding.model,
        timeout=120,
        label=binding.name,
    )
    user_message = "题目如下（JSON）：\n" + wire.dumps(payload, ensure_ascii=False)
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    finish_reason = ""
    content = ""
    attempts = 0
    started = time.monotonic()
    for attempt in range(2):
        attempts = attempt + 1
        try:
            result = await client.chat_completion(
                system_prompt=SOLVE_SYSTEM_PROMPT,
                user_message=user_message + (SOLVE_RETRY_SUFFIX if attempt else ""),
                temperature=0.1,
                max_tokens=SOLVE_MAX_TOKENS,
                task=binding.task,
            )
        except Exception as exc:  # noqa: BLE001 - 出网失败只回结构化错误，不抛栈
            return {"ok": False, "detail": f"模型调用失败：{exc}"}
        used = result.get("usage") or {}
        usage["prompt_tokens"] += int(used.get("prompt_tokens") or 0)
        usage["completion_tokens"] += int(used.get("completion_tokens") or 0)
        finish_reason = str(result.get("finish_reason") or "").strip().lower()
        content = str(result.get("content") or "")
        if finish_reason in TRUNCATED_FINISH_REASONS and attempt == 0:
            logger.warning(
                "solve 输出被截断，按缩减提示重试一次：model=%s finish_reason=%s usage=%s",
                binding.model, finish_reason, usage,
            )
            continue
        break
    elapsed_ms = int((time.monotonic() - started) * 1000)
    if finish_reason in TRUNCATED_FINISH_REASONS:
        # 连续两次截断：如实失败并留下 code，绝不把半截解析当成功写库。
        logger.warning(
            "solve 连续两次被截断：model=%s finish_reason=%s usage=%s elapsed_ms=%d",
            binding.model, finish_reason, usage, elapsed_ms,
        )
        return {
            "ok": False,
            "code": "truncated",
            "detail": "模型输出被截断（finish_reason=%s，已重试一次仍截断）：解析太长，"
                      "建议拆成小问，或换输出上限更大的模型。" % (finish_reason or "length"),
            "finish_reason": finish_reason,
            "usage": usage,
            "attempts": attempts,
        }

    solution_body, answer_text, answer_source, note_text = _parse_solve_content(content)
    solution_body = _clean_text(solution_body, 8000)
    answer_text = _clean_text(answer_text, 2000)
    if not solution_body:
        return {"ok": False, "detail": "模型没给出解析正文；题干可能不完整，补全后再试。"}
    if not answer_text:
        head = content.lstrip()[:1]
        detail = ("模型返回的 JSON 不完整（很可能被截断），末尾也没有「答案：」行："
                  if head == "{" else "模型没在解析末尾写「答案：…」行：")
        logger.warning(
            "solve 没拿到答案：model=%s finish_reason=%s usage=%s",
            binding.model, finish_reason, usage,
        )
        return {
            "ok": False,
            "code": "no_answer",
            "detail": detail + content[:500],
            "finish_reason": finish_reason,
            "usage": usage,
            "attempts": attempts,
        }
    polished = question_text.clean_recognized_text(solution_body, "", "解析")
    solution_text = polished["text"]
    # 题型双重判定：题干标题优先，答案字母数兜底；只动选择题，填空/解答题的答案不参与。
    kind, type_source, type_conflict = type_guard.decide_choice_type(
        question["type"], question["stem"], answer_text, question["options"])
    if type_conflict:
        logger.warning(
            "题型冲突，以判据为准：model=%s raw=%s final=%s source=%s stem=%s",
            binding.model, question["type"], kind, type_source, question["stem"][:60],
        )
    question["type"] = kind
    question["answer"] = answer_text
    question["solution"] = solution_text
    _mark_answer(question, "solve")
    note = _raw_text(note_text, 200)
    if polished["warnings"]:
        note = "；".join(([note] if note else []) + polished["warnings"])
    logger.info(
        "solve ok model=%s attempts=%d finish_reason=%s answer_source=%s type=%s "
        "type_source=%s prompt_tokens=%d completion_tokens=%d elapsed_ms=%d",
        binding.model, attempts, finish_reason, answer_source, kind, type_source,
        usage["prompt_tokens"], usage["completion_tokens"], elapsed_ms,
    )
    return {
        "ok": True,
        "question": question,
        "source": build_exam_source(question),
        "note": note,
        "warnings": polished["warnings"],
        "mock": bool(result.get("mock")),
        "model": binding.model,
        "answer_source": answer_source,
        "type_source": type_source,
        "type_conflict": type_conflict,
        "finish_reason": finish_reason,
        "usage": usage,
        "attempts": attempts,
        "elapsed_ms": elapsed_ms,
    }


async def recognize(
    images: list[str], context: dict[str, Any] | None = None, task: str = "ocr",
    spot: str = "",
) -> dict[str, Any]:
    """识别一道题。配置缺失、图片读不出、模型输出坏掉都返回结构化失败。

    ``spot`` 是这道题在运行日志里的定位（「第 5 题」），原样递给 AI 客户端；
    不传就是老样子，日志行不受影响。
    """
    if task == "solve":
        return await solve(context)
    binding = ai_center.resolve_task(task if task in ai_center.TASK_KEYS else "ocr")
    if not binding.is_configured:
        label = ai_center.TASK_LABELS.get(binding.task, "视觉识别(OCR)")
        return {
            "ok": False,
            "detail": f"「{label}」还没指派可用的模型：先在【API 配置】里填账号、指派任务并保存。",
        }

    source_images: list[str] = []
    for uri in (images or [])[:MAX_IMAGES]:
        data_url, reason = _resolve_image(uri)
        if not data_url:
            return {"ok": False, "detail": f"题图没读出来：{reason}"}
        source_images.append(data_url)
    if not source_images:
        return {"ok": False, "detail": "这道题没有题图可识别：先框选切题或挂上原卷页图。"}

    payload = dict(context or {})
    if len(wire.dumps(payload, ensure_ascii=False)) > MAX_CONTEXT_CHARS:
        payload = {"type": payload.get("type"), "stem": str(payload.get("stem") or "")[:6000]}
    base_message = (
        "已有信息（可能为空，仅作对照；以图为准）：\n"
        + wire.dumps(payload, ensure_ascii=False)
        + "\n请只输出一个 JSON 对象。"
    )

    client = OpenAICompatibleProvider(
        api_key=binding.api_key,
        base_url=binding.base_url,
        default_model=binding.model,
        timeout=120,
        label=binding.name,
    )
    corrective = ""
    for attempt in range(2):
        try:
            result = await client.chat_completion(
                system_prompt=SYSTEM_PROMPT,
                user_message=base_message + corrective,
                temperature=0.1,
                max_tokens=4000,
                images=source_images,
                task=binding.task,
                spot=spot,
            )
        except Exception as exc:  # noqa: BLE001 - 出网失败只回结构化错误，不抛栈
            return {"ok": False, "detail": f"模型调用失败：{exc}"}

        content = str(result.get("content") or "")
        try:
            document = wire.loads(_strip_fences(content))
        except (TypeError, ValueError):
            return {"ok": False, "detail": "模型没有返回可解析的 JSON：" + content[:500]}
        if not isinstance(document, dict):
            return {"ok": False, "detail": "模型返回的 JSON 不是对象"}
        if not str(document.get("stem") or "").strip():
            return {"ok": False, "detail": "模型没认出题干；题图可能太糊或不是题目。"}

        warnings: list[str] = []
        try:
            question = normalize_question(document, payload, warnings)
        except type_guard.TypeUnresolved as exc:
            if attempt == 0:
                corrective = "\n" + type_guard.TYPE_RETRY_PROMPT
                continue
            return {
                "ok": False,
                "code": "TYPE_NEEDS_REVIEW",
                "needs_review": True,
                "detail": "连续两次没把题型定到五种合法类型（%s）。本题保留在待审，请手动选择题型后再存。" % exc.reason,
            }
        if not question["stem"]:
            return {"ok": False, "detail": "模型没认出题干；题图可能太糊或不是题目。"}
        _mark_answer(question, binding.task)
        source = build_exam_source(question)
        note = str(result.get("note") or "")[:200]
        if warnings:
            note = "；".join(([note] if note else []) + warnings)
        return {
            "ok": True,
            "question": question,
            "source": source,
            "note": note,
            "warnings": warnings,
            "mock": bool(result.get("mock")),
            "model": binding.model,
            # 截断与用量一并回传：前端与日志能看出这次是不是被 max_tokens 砍断的。
            "finish_reason": str(result.get("finish_reason") or "").strip().lower(),
            "usage": {
                "prompt_tokens": int((result.get("usage") or {}).get("prompt_tokens") or 0),
                "completion_tokens": int((result.get("usage") or {}).get("completion_tokens") or 0),
            },
        }
    raise AssertionError("题型重试循环不应越界")
