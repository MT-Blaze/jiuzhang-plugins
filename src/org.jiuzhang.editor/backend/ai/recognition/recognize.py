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
from ...ingest.intake import tables
from . import catalog as meta_catalog, fields, figures, type_guard

logger = logging.getLogger(__name__)

MAX_IMAGES = 3
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_CONTEXT_CHARS = 12000
QUESTION_TYPES = set(type_guard.QUESTION_TYPES)
# 契约 3.0 起难度是 L1–L5（dict_difficulties 五行）；识别端不许只认前四档。
DIFFICULTIES = {"L1", "L2", "L3", "L4", "L5"}
# 单题识别与解析不传 max_tokens：输出上限交给模型/厂商默认，避免思考耗尽预算导致空内容。
# 服务端各家写法不一，能表示「撞上限被截断」的都算。
TRUNCATED_FINISH_REASONS = frozenset({"length", "max_tokens", "truncated"})
SOLVE_RETRY_SUFFIX = (
    "\n注意：上一轮输出被截断了。这次只输出一个 JSON 对象：solution 省略到 300 字以内，"
    "末尾仍写「答案：<答案>」；figures 留空数组。"
)
# 解析末尾的答案行：容忍 Markdown 粗体/引用符号与全角冒号。
_ANSWER_LINE_RE = re.compile(r"^[\s>*#_\-]*答案\s*[:：]\s*(.*?)\s*$")
IMAGE_SUFFIX_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

_SYSTEM_PROMPT_TEMPLATE = (
    r"""你是数学试卷录题助手。看题图，只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。
字段：
- "type": "single_choice" | "multiple_choice" | "fill_blank" | "solution" | "proof"
- "stem": 题干正文（含公式，行内公式用 $...$，不要带题号，不要带选项，不要写 \begin/\end 环境）
- "options": [{"key":"A","content":"..."}]，非选择题给空数组
- "answer": 原图里印出的答案（选择题照抄字母如 "A"/"AB"；填空/解答照抄最终结果）；图里没有答案就留空串
- "solution": 原图里印出的解析正文（不含「答案：」三个字）；图里没有解析就留空串
- "question_no": 原卷题号（图上看不清就留空串）
- "difficulty": "L1" | "L2" | "L3" | "L4" | "L5"（必须严格按下面「难度分档标准」与定档校准判定：先按标准解法判断 property_count、是否实质跨节、是否结构性新定义，再落档；不要因题目较长、计算多、出现参数或前置知识就升档；只有完全无法判断才留空串）
- "difficulty_reason": "一句话写出判定依据（用到几个性质/是否跨节/是否分类讨论或构造）"
- "module_code": 从输入里给出的模块候选中选最贴切的一个 code；没有候选或都不合适就留空串
- "knowledge_points": 从输入里给出的末级知识点候选中选 1–4 个最贴切的（写候选的 id/code/名称）；只选与本题考点真正对应的末级条目，不要选二级标签/章节名，也不要为了凑数选只沾字的无关项；没有候选或都不贴切就给空数组
__DIFFICULTY_RULES__
- "figures": 题干/选项/解析里的图片清单，没有图就给空数组。每一项：
  {"id":"F1","role":"stem"|"option"|"solution","option_key":"A"|"","image_index":0,
   "bbox":[x0,y0,x1,y1],"note":""}
  · bbox 是相对输入图的千分比整数（0–1000，左上角为原点），不是像素；
  · 图外有方框/矩形框/黑框/边框等包围框时，bbox 必须把整个包围框连同四条边
    全部包进去，绝不能只框框内图形把边框切在外面；
  · bbox 必须把坐标轴、刻度数字、坐标轴字母标签、选项字母都包进去，并在四周
    留出空白边，不要紧贴着墨迹边缘裁；
  · image_index 是本次输入图片的序号（从 0 起）；只有一张图可省略，默认 0；
    多张图时必须写明，禁止猜基准图；
  · role=option 时 option_key 必填；role=stem/solution 时 option_key 留空；
  · bbox 看不清就写 null，并在 note 里用一句人话说明，绝不估算或编造坐标。
图与正文的写法（必须严格照做）：
- 题干与解析：在图片原来的位置写占位符 {{fig:F1}}，不要改写、不要用文字描述替代；
- 纯图片选项：content 只写占位符 {{fig:F1}}，不要留空、不要编文字；
- 选项图仍放在 options 的对应项里，不要塞进题干；
- 禁止输出 ![](images/...)、base64、文件路径，也不要重画图片；
- 每张 figure 必须在正文或对应选项里恰好引用一次，不许出现没人引用的孤儿图。
表格写法（必须严格照做）：
- 题干、选项、解析里出现表格时，一律输出 HTML 表格：<table><tr><td>…</td><td>…</td></tr>…</table>；
- 不要用 Markdown 竖线表（| a | b |），也不要写 \begin{tabular} 等环境；
- 单元格里的公式仍用 $...$，公式定界符照旧；
- 每行单元格个数保持一致；原图是合并单元格时，内容写在那一行最左的格里，其余格留空。
"""
    + type_guard.PROMPT_RULES
    + r"""
铁律：只转录看得见的内容，看不清就留空串；答案与解析只能照抄原图，绝不自己解题、推导或补写；绝不编造答案、选项或题号。
公式：行内公式只用 $...$，独立公式只用 $$...$$，不要写 \( \) 或 \[ \]。
标点：照抄原卷标点；原卷有顿号/逗号就保留，原卷没有并列标点就直接输出变量，不要自行添加。
"""
)

_SOLVE_SYSTEM_PROMPT_TEMPLATE = r"""你是数学解题助手。老师已经录好一道题，你只负责判定题型、补答案与解析；不改题干、不改选项。
先判题型、再按题型解题并复核答案；只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。
字段：
- "type": "single_choice" | "multiple_choice" | "fill_blank" | "solution" | "proof"（先从题干文字、设问方式与选项结构独立判定，禁止用答案字母个数反推）
- "difficulty": "L1" | "L2" | "L3" | "L4" | "L5"（必须严格按下面「难度分档标准」与定档校准判定：先按标准解法判断 property_count、是否实质跨节、是否结构性新定义，再落档；不要因题目较长、计算多、出现参数或前置知识就升档；只有完全无法判断才留空串）
- "difficulty_reason": "一句话写出判定依据（用到几个性质/是否跨节/是否分类讨论或构造）"
- "module_code": 从输入里给出的模块候选中选最贴切的一个 code；没有候选或都不合适就留空串
- "knowledge_points": 从输入里给出的末级知识点候选中选 1–4 个最贴切的（写候选的 id/code/名称）；只选与本题考点真正对应的末级条目，不要选二级标签/章节名，也不要为了凑数选只沾字的无关项；没有候选或都不贴切就给空数组
__DIFFICULTY_RULES__
- "option_checks": 选择题必须输出数组并逐个覆盖每个选项：{"key":"A","verdict":"true"|"false","reason":"具体依据"}；
  非选择题给空数组。verdict=true 要写出成立的计算/推导/性质依据；verdict=false 要写出不成立的具体反例或验证；
  reason 禁止写「答案就是 A」「故选 A」「与答案一致」「该项正确」这类空话或循环论证，必须写清可核验的具体理由；
- "answer": 最终答案，必须由逐项复核推出且与 option_checks 完全一致：
  单选只能 1 个字母（恰有 1 个 true）；多选只能写必然成立的选项、至少 2 个字母，字母集合必须等于 verdict=true 的集合；
  填空写最终值；解答/证明写最终结论；
- "solution": 完整解析正文：直接写本题推导步骤，公式用 $...$；不要在解析正文里写「题型判断：…」「先判题型：…」「本题属于…题」这类判断题型的话（题型只需填在 type 字段，解析里不要回填）；正文里不要用文字描述替代图；
- "figures": 解析里要用到的图片清单，没有就给空数组。每一项：
  {"id":"F1","role":"solution","option_key":"","image_index":0,
   "bbox":[x0,y0,x1,y1],"note":""}
  · 这里只允许 role="solution"，option_key 必须留空；不许把图挂到题干或选项；
  · bbox 是相对输入图的千分比整数（0–1000，左上角为原点），不是像素；
  · 图外有方框/矩形框/黑框/边框等包围框时，bbox 必须把整个包围框连同四条边
    全部包进去，绝不能只框框内图形把边框切在外面；
  · bbox 必须把坐标轴、刻度数字、坐标轴字母标签、选项字母都包进去，并在四周
    留出空白边，不要紧贴着墨迹边缘裁；
  · image_index 是本次输入图片的序号（从 0 起）；只有一张图可省略，默认 0；
    多张图时必须写明，禁止猜基准图；
  · 只允许引用本次输入图里真实看得见的图；图里没有的图，绝不输出 figures 项，
    绝不用文字描述、重画或生成一张“看起来像”的图来冒充原卷图；
  · bbox 看不清就写 null，并在 note 里用一句人话说明，绝不估算或编造坐标；
  · 每张 figure 必须在 solution 里恰好引用一次，不许出现没人引用的孤儿图；
  · 本次没有输入图时，figures 必须是空数组，不要凭空造图。
- "note": 只写一句补充说明，没有就留空。
解析正文与图的写法（必须严格照做）：
- 需要复用输入图里的图时，在图片原来的位置写占位符 {{fig:F1}}，不要改写、不要用文字描述替代；
- 禁止输出 ![](images/...)、base64、文件路径，也不要重画图片；
- 解析写完后，在 solution 末尾另起单独一行写「答案：<答案>」，这一行必须与 answer 字段一致。
表格写法（只针对 solution）：
- 解析里出现表格时，一律输出 HTML 表格：<table><tr><td>…</td><td>…</td></tr>…</table>；
- 不要用 Markdown 竖线表，也不要写 \begin{tabular} 等环境；单元格公式仍用 $...$；
- 每行单元格个数保持一致；原图是合并单元格时，内容写在那一行最左的格里，其余格留空。
铁律：
1. 数学事实必须正确；题干里的旧答案不作为依据，必须从头独立推导、逐项验证，绝不照抄旧答案。
2. 不得编造题干里没有的条件、数值或图形；信息不足就在解析里说明，无法确定答案就留空，绝不猜一个答案。
3. 解析不能为空；答案只写在最后一行，且必须与解析正文推导出的结论、option_checks 的逐项结论一致。
4. 选择题严禁循环论证：多选只在每个选中项都被独立证明成立、其余项都能给出反例时才选；
   同一道题里若既像单选又像多选，先按题干文字与选项结构定题型；拿不准就把 type 留空串让系统交人工复核。
"""


_SOLUTION_OCR_SYSTEM_PROMPT = r"""你是数学试卷解析/答案区域的 OCR 转写助手。看输入图片，只转写图片里真实看得见的文字，只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。
字段：
- "answer": 图片里印出的最终答案（选择题照抄字母如 "A"/"AB"；填空/解答照抄最终结果或结论）；图里没有单独答案就留空串
- "solution": 图片里印出的解析/解答/推导原文，用 Markdown 与 LaTeX 转写；行内公式用 $...$，独立公式用 $$...$$；保持原有换行与段落；表格用 HTML 表格；看不清的字标成 [看不清]
铁律：只转写框选区域里看得见的内容，绝不计算、推导、补写或编造；图片里没有的答案或解析就留空串；不要用文字描述替代图片内容，不要输出图片路径、base64 或原创内容。
多张图按发送顺序视为同一块区域的连续内容一并转写。"""


SYSTEM_PROMPT = _SYSTEM_PROMPT_TEMPLATE.replace(
    "__DIFFICULTY_RULES__", meta_catalog.difficulty_block({}))
SOLVE_SYSTEM_PROMPT = _SOLVE_SYSTEM_PROMPT_TEMPLATE.replace(
    "__DIFFICULTY_RULES__", meta_catalog.difficulty_block({}))


def _system_prompt(catalog_data: dict[str, Any] | None = None) -> str:
    return _SYSTEM_PROMPT_TEMPLATE.replace(
        "__DIFFICULTY_RULES__", meta_catalog.difficulty_block(catalog_data))


def _solve_system_prompt(catalog_data: dict[str, Any] | None = None) -> str:
    return _SOLVE_SYSTEM_PROMPT_TEMPLATE.replace(
        "__DIFFICULTY_RULES__", meta_catalog.difficulty_block(catalog_data))


def _module_brief(value: Any) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        code = _raw_text(item.get("code") or item.get("module_code")
                          or item.get("id"), 64)
        if not code or code.casefold() in seen:
            continue
        seen.add(code.casefold())
        rows.append({"code": code, "name": _raw_text(item.get("name"), 80)})
    return rows


def _knowledge_brief(value: Any) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        point_id = _raw_text(item.get("id") or item.get("point_id")
                             or item.get("code"), 64)
        code = _raw_text(item.get("code") or item.get("id")
                         or item.get("point_id"), 64)
        name = _raw_text(item.get("name"), 80)
        if not point_id or not (code or name) or point_id.casefold() in seen:
            continue
        seen.add(point_id.casefold())
        modules = item.get("module_codes")
        module_codes = [str(each) for each in (modules if isinstance(modules, list) else [])
                        if str(each or "").strip()]
        row = {"id": point_id, "code": code, "name": name}
        if module_codes:
            row["module_codes"] = module_codes
        rows.append(row)
    return rows


def _model_knowledge_candidates(rows: Any) -> list[dict[str, str]]:
    """发给模型的候选只留 id/code/name（module_codes 只在后端归一用）。"""
    out: list[dict[str, str]] = []
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict):
            continue
        out.append({"id": str(item.get("id") or ""),
                    "code": str(item.get("code") or ""),
                    "name": str(item.get("name") or "")})
    return out


def _candidates_of(context: dict[str, Any] | None) -> dict[str, Any]:
    ctx = context if isinstance(context, dict) else {}
    modules = _module_brief(ctx.get("modules") or ctx.get("module_options"))
    points = _knowledge_brief(
        ctx.get("knowledge_points") or ctx.get("knowledge_options"))
    result: dict[str, Any] = {}
    if modules:
        result["modules"] = modules
    if points:
        result["knowledge_points"] = points
    return result


def _candidate_context(context: dict[str, Any] | None) -> dict[str, Any]:
    """字段归一用的上下文：只带候选字典，不混入旧题目答案/题型。"""
    ctx = context if isinstance(context, dict) else {}
    result = _candidates_of(ctx)
    difficulty = fields.valid_difficulty(ctx.get("difficulty"))
    if difficulty:
        result["difficulty"] = difficulty
    return result


_KNOWLEDGE_RETRY_PROMPT = r"""你是数学题目知识点标注助手。只输出一个 JSON 对象，不要 Markdown 代码块，不要解释。
字段："knowledge_points"：从输入 knowledge_candidates 中选 1–4 个最贴切的知识点（写候选的 id/code/名称）。
候选全部是末级知识点；只选与本题考点真正对应的条目，不要选二级标签/章节名，也不要为了凑数选只沾字的无关项；都不贴切就给空数组 []。"""


async def _fill_missing_knowledge(
    *,
    client: OpenAICompatibleProvider,
    binding: Any,
    catalog_data: dict[str, Any],
    context: dict[str, Any],
    question: dict[str, Any],
    solution: str,
    module_code: str,
    reasoning_difficulty: str,
) -> tuple[list[str], dict[str, str], int]:
    """首轮没选中末级知识点时，按已选模块补问一次（只发表该模块的末级知识点）。

    题干字面往往不含知识点名称（如集合题只写 A⊆B、A∪B），词面 top30 候选里
    不会有「集合间的基本关系」这类末级点；模型首轮会留空或只挑大标签。模块
    由模型自己判定（通常准确），按模块把该模块的末级点全给出来再选一次即可。
    """
    catalog_points = catalog_data.get("knowledge_points") if isinstance(catalog_data, dict) else None
    ctx_points = context.get("knowledge_points") if isinstance(context, dict) else None
    raw_points = catalog_points if isinstance(catalog_points, list) and catalog_points else (
        ctx_points if isinstance(ctx_points, list) else [])
    raw_points = [row for row in raw_points if isinstance(row, dict)]
    if not raw_points:
        return [], {}, 0
    scoped: list[dict[str, Any]] = []
    if module_code:
        scoped = [row for row in raw_points
                  if module_code in [str(each) for each in (row.get("module_codes") or [])]]
    scoped = meta_catalog.prefer_leaf(scoped if scoped else raw_points)
    if not scoped:
        return [], {}, 0
    existing = [row for row in (ctx_points if isinstance(ctx_points, list) else [])
                if isinstance(row, dict)]
    existing_ids = {str(row.get("id") or row.get("code") or "") for row in existing}
    scoped_ids = {str(row.get("id") or row.get("code") or "") for row in scoped}
    if existing_ids and scoped_ids <= existing_ids:
        return [], {}, 0
    modules = catalog_data.get("modules") if isinstance(catalog_data, dict) else None
    if not isinstance(modules, list) or not modules:
        modules = context.get("modules") if isinstance(context, dict) else []
    module_name = ""
    for row in modules if isinstance(modules, list) else []:
        if isinstance(row, dict) and str(row.get("code") or "") == module_code:
            module_name = str(row.get("name") or "")
            break
    payload: dict[str, Any] = {
        "stem": str(question.get("stem") or "")[:3000],
        "question_type": str(question.get("type") or ""),
    }
    options = question.get("options")
    if isinstance(options, list) and options:
        payload["options"] = [
            {"key": str(row.get("key") or ""), "content": str(row.get("content") or "")}
            for row in options[:8] if isinstance(row, dict)]
    if solution.strip():
        payload["solution"] = solution[:2000]
    if module_code:
        payload["module_code"] = module_code
        if module_name:
            payload["module_name"] = module_name
    payload["knowledge_candidates"] = [
        {"id": str(row.get("id") or row.get("code") or ""),
         "code": str(row.get("code") or row.get("id") or ""),
         "name": str(row.get("name") or "")}
        for row in scoped if row.get("id") or row.get("code")]
    try:
        result = await client.chat_completion(
            system_prompt=_KNOWLEDGE_RETRY_PROMPT,
            user_message="题目如下（JSON）：\n" + wire.dumps(payload, ensure_ascii=False),
            temperature=0.1,
            task=binding.task,
            reasoning_difficulty=reasoning_difficulty,
            reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""),
        )
    except Exception as exc:  # noqa: BLE001 - 补问失败不影响主结果
        logger.warning("知识点补问失败：%s", exc)
        return [], {}, 0
    used = result.get("usage") or {}
    tokens = int(used.get("prompt_tokens") or 0) + int(used.get("completion_tokens") or 0)
    try:
        data = wire.loads(_strip_fences(str(result.get("content") or "")))
    except (TypeError, ValueError):
        logger.warning("知识点补问返回非 JSON：%s", str(result.get("content") or "")[:200])
        return [], {}, tokens
    raw = None
    if isinstance(data, dict):
        raw = data.get("knowledge_points")
        if raw is None and data.get("knowledge_point_ids") is not None:
            raw = data.get("knowledge_point_ids")
    elif isinstance(data, list):
        raw = data
    if raw is None:
        return [], {}, tokens
    normalized = fields.normalize_ai_fields(
        {"knowledge_points": raw}, {"knowledge_points": scoped}, [])
    return (list(normalized.get("knowledge_point_ids") or []),
            dict(normalized.get("knowledge_names") or {}), tokens)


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
    再按写法字典补显式脚本与相邻变量的细空格。不合规的公式语法绝不落库。

    表格必须在清洗最开头就换成 tabular：Markdown 竖线表一旦被
    ``clean_recognized_text`` 的折行合并并成一行，就再也认不出是表格了。
    """
    text = unicodedata.normalize("NFC", str(value or "")).strip()
    text = tables.convert_tables(text)
    text = question_parser.normalize_latex(text)
    text = latex_norm.clean(text)["text"]
    return text[:limit]


def _normalize_type(raw: Any, options: list[dict[str, str]], answer: Any) -> str:
    kind, reason = type_guard.resolve_type(raw, options=options, answer=answer)
    if kind is None:
        raise type_guard.TypeUnresolved(reason, raw)
    return kind


def normalize_question(document: dict[str, Any], context: dict[str, Any],
                       warnings: list[str] | None = None,
                       images: list[str] | None = None,
                       figure_assets: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """模型输出 → 契约口径的结构化题；缺什么就老实留空，不猜。

    折行/记号/作答位统一走 ``question_text.clean_recognized_text``（军令 #52）；
    合并时的「短数字碎片」警告经 ``warnings`` 交回调用方，不吞掉。

    ``images`` 是本次实际送给模型的图片 data URL（按发送顺序）；模型给的
    ``figures`` 由 :mod:`figures` 按千分比 bbox 从原始分辨率裁切，裁图资产追加
    到 ``figure_assets``，由调用方随 ``save_draft`` 落盘。
    """
    warnings = warnings if warnings is not None else []
    raw_figures = document.get("figures")
    figure_list = raw_figures if isinstance(raw_figures, list) else []
    figure_keys_by_option: dict[str, str] = {}
    for item in figure_list:
        if not isinstance(item, dict):
            continue
        if str(item.get("role") or "").strip().lower() != "option":
            continue
        key = _raw_text(item.get("option_key"), 1).upper()
        fid = _raw_text(item.get("id"), 32).upper()
        if key and fid and key not in figure_keys_by_option:
            figure_keys_by_option[key] = fid

    stem = _clean_text(document.get("stem"), 8000)
    stem = re.sub(r"\\begin\{(question|problem)\}", "", stem)
    stem = re.sub(r"\\end\{(question|problem)\}", "", stem)
    stem = re.sub(r"\\begin\{choices\}[\s\S]*?\\end\{choices\}", "", stem).strip()
    options: list[dict[str, Any]] = []
    used_keys: set[str] = set()
    raw_options = document.get("options")
    if isinstance(raw_options, list):
        for index, option in enumerate(raw_options[: len(OPTION_KEYS)]):
            if isinstance(option, dict):
                content = _clean_text(option.get("content"), 2000)
                key = _raw_text(option.get("key"), 4).upper()
            else:
                content = _clean_text(option, 2000)
                key = ""
            if not key:
                key = OPTION_KEYS[index]
                # 纯图选项最容易丢标号：不再静默按数组顺序补，补了也如实说一声。
                warnings.append("第 %d 个选项没有标号，暂按 %s 记，请核对"
                                % (index + 1, key))
            if key in used_keys:
                warnings.append("选项标号 %s 重复，后一条仍保留，请核对" % key)
            used_keys.add(key)
            if not content and key in figure_keys_by_option:
                # 模型把纯图选项的 content 留空时，用对应配图占位，保住这一项。
                content = "{{fig:%s}}" % figure_keys_by_option[key]
            if content:
                options.append({"key": key, "content": content})
            else:
                warnings.append("第 %d 个选项没有正文也没有配图，已忽略" % (index + 1))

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
    normalized_fields = fields.normalize_ai_fields(document, context, warnings)
    difficulty = normalized_fields["difficulty"]
    module_code = normalized_fields["module_code"]
    knowledge_ids = normalized_fields["knowledge_point_ids"]
    knowledge_names = normalized_fields["knowledge_names"]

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

    question: dict[str, Any] = {
        "type": kind,
        "stem": stem,
        "options": options if kind in ("single_choice", "multiple_choice") else [],
        "answer": _clean_text(answer_text, 2000),
        "solution": polished_solution["text"],
        "question_no": question_no,
        "difficulty": difficulty,
    }
    if module_code:
        question["module_code"] = module_code
    if knowledge_ids:
        question["knowledge_point_ids"] = knowledge_ids
        question["knowledge_names"] = knowledge_names
    if figure_list:
        figures.apply(question, figure_list, images or [], warnings, figure_assets)
    # 兜底：题干/选项/解析里的表格一律落地成 tabular（幂等，前一步已换过的不变）。
    tables.convert_fields(question)
    return question


def _context_question(context: dict[str, Any]) -> dict[str, Any]:
    """前端交来的现有题目 → 可回传的契约题；只认已知字段，不猜。"""
    raw_type = str((context or {}).get("type") or "").strip()
    kind = raw_type if raw_type in QUESTION_TYPES else "solution"
    options: list[dict[str, str]] = []
    for index, option in enumerate((context or {}).get("options") or []):
        if not isinstance(option, dict):
            continue
        content = _raw_text(option.get("content"), 2000)
        image_ids = option.get("image_ids")
        if not content and not image_ids:
            continue
        key = _raw_text(option.get("key"), 4) or OPTION_KEYS[min(index, len(OPTION_KEYS) - 1)]
        item = {"key": key, "content": content}
        if isinstance(image_ids, list) and image_ids:
            item["image_ids"] = [str(value) for value in image_ids if str(value or "").strip()]
        options.append(item)
    # 旧题型可能把选择题误录成 solution：选项是解题时判题型的证据，不能因旧题型丢掉。
    if len(options) < 2:
        options = []
    difficulty = fields.valid_difficulty((context or {}).get("difficulty"))
    return {
        "type": kind,
        "stem": _raw_text((context or {}).get("stem"), 8000),
        "options": options,
        "answer": _raw_text((context or {}).get("answer"), 2000),
        "solution": _raw_text((context or {}).get("solution"), 8000),
        "question_no": _raw_text((context or {}).get("question_no"), 20),
        "difficulty": difficulty or fields.NEUTRAL_DIFFICULTY,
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


def _solve_document_of(content: str) -> dict[str, Any] | None:
    """解题输出 → 原始字段对象；非 JSON 文本套进旧契约，缺 type 由门禁交人工。"""
    text = str(content or "").strip()
    fenced = _strip_fences(text)
    if fenced.lstrip().startswith("{"):
        try:
            loaded = wire.loads(fenced)
        except (TypeError, ValueError):
            return None
        return loaded if isinstance(loaded, dict) else None
    body, from_tail = _split_answer_line(text)
    return {"solution": body, "answer": from_tail,
            "_answer_from_tail": bool(from_tail)}


# AI 解析开头的「题型判断：…」只是模型自用的题型判定说明，不写进解析正文。
_TYPE_JUDGMENT_HEAD = re.compile(
    r"^\s*(?:【\s*(?:题型判断|题型分析|题型判定)\s*】|"
    r"(?:题型判断|题型分析|题型判定|先判题型|判断题型|题型)\s*[:：])"
    r"[^\n]*?(?:。|\.(?=\s|$)|$)\s*", re.M)


def _strip_type_judgment(text: Any) -> str:
    """删掉解析开头的题型判断句（如「题型判断：……属于解答题。」），正文一个字不动。"""
    out = str(text or "")
    while True:
        match = _TYPE_JUDGMENT_HEAD.match(out)
        if not match:
            return out.lstrip("\n")
        out = out[match.end():]


def _solve_parts(document: dict[str, Any]) -> tuple[str, str, str, str, list[Any]]:
    solution = document.get("solution")
    if solution is None:
        solution = document.get("analysis")
    if isinstance(solution, dict):
        solution = solution.get("content") or solution.get("final") or ""
    raw_figures = document.get("figures")
    figures_list = raw_figures if isinstance(raw_figures, list) else []
    body, from_tail = _split_answer_line(str(solution or ""))
    body = _strip_type_judgment(body)
    note = _raw_text(document.get("note"), 200)
    answer_field = type_guard.answer_text(document.get("answer")).strip()
    if from_tail:
        return body, from_tail, "solution", note, figures_list
    if document.get("_answer_from_tail") and answer_field:
        return _strip_type_judgment(str(solution or "")).strip(), answer_field, "solution", note, figures_list
    return _strip_type_judgment(str(solution or "")).strip(), answer_field, "fallback", note, figures_list


def _solve_retry_prompt(code: str, detail: str) -> str:
    label = "题型判定" if code == "TYPE_NEEDS_REVIEW" else "答案复核"
    return (
        "\n上一轮未通过%s：%s。\n请重新按字段输出一个 JSON 对象：先独立判定 type（题干文字、设问、"
        "选项结构），再逐项验证 option_checks（覆盖每个选项，写具体依据/反例，禁止循环论证），"
        "answer 必须等于 verdict=true 的选项且与题型匹配（单选恰 1 个、多选至少 2 个必然成立项），"
        "solution 末尾写「答案：<答案>」。"
        % (label, detail)
    )


async def solve(context: dict[str, Any] | None = None,
                images: list[str] | None = None) -> dict[str, Any]:
    """【解析本题】：先判题型，再按题型补答案与解析，题干与选项原样保留。

    不把旧题型和旧答案交给模型，避免照着旧结论自圆其说；模型输出必须过题型
    白名单与选择题逐项复核门禁（单选恰 1 项、多选至少 2 项且答案字母与
    verdict=true 集合完全一致），不通过先纠错重试一次，仍不通过就交人工复核。
    """
    catalog_data = meta_catalog.catalog()
    context = meta_catalog.enrich_context(context or {}, catalog_data)
    question = _context_question(context)
    if not question["stem"]:
        return {"ok": False, "detail": "这道题还没有题干：先识别本题或手输题干，再点解析。"}
    binding = ai_center.resolve_task("solve")
    if not binding.is_configured:
        return {
            "ok": False,
            "detail": "「解题」还没指派可用的模型：先在【API 配置】填账号、指派任务并保存。",
        }
    source_images: list[str] = []
    for uri in (images or [])[:MAX_IMAGES]:
        data_url, reason = _resolve_image(uri)
        if not data_url:
            return {"ok": False, "detail": f"题图没读出来：{reason}"}
        source_images.append(data_url)
    candidate_ctx = _candidate_context(context or {})
    payload: dict[str, Any] = {
        "stem": question["stem"],
        "options": question["options"],
    }
    if candidate_ctx.get("modules"):
        payload["module_candidates"] = candidate_ctx["modules"]
    if candidate_ctx.get("knowledge_points"):
        payload["knowledge_candidates"] = _model_knowledge_candidates(
            candidate_ctx["knowledge_points"])
    client = OpenAICompatibleProvider(
        api_key=binding.api_key,
        base_url=binding.base_url,
        default_model=binding.model,
        timeout=120,
        label=binding.name,
    )
    user_message = "题目如下（JSON）：\n" + wire.dumps(payload, ensure_ascii=False)
    if source_images:
        user_message += (
            "\n本次输入共 %d 张图，按发送顺序从 0 编号；第 0 张是本题题目截图。"
            "figures 的 bbox 一律以 image_index 指定的那张图为基准，未写 image_index 默认第 0 张。"
            "只允许引用这张图里真实看得见的图；看不见的原卷解析图，绝不输出 figures 项。"
            % len(source_images)
        )
    else:
        user_message += "\n本次没有输入图：figures 必须是空数组，不要凭空生成或描述任何图。"
    usage = {"prompt_tokens": 0, "completion_tokens": 0}
    finish_reason = ""
    content = ""
    attempts = 0
    started = time.monotonic()
    result: dict[str, Any] = {}
    retry_suffix = ""
    trunc_retry_used = False
    verify_retry_used = False
    reasoning_difficulty = fields.valid_difficulty((context or {}).get("difficulty")) or "L1"
    document: dict[str, Any] | None = None
    kind = ""
    answer_text = ""
    answer_source = "fallback"
    note_text = ""
    raw_figures: list[Any] = []
    solution_body = ""
    for _ in range(4):
        attempts += 1
        try:
            result = await client.chat_completion(
                system_prompt=_solve_system_prompt(catalog_data),
                user_message=user_message + retry_suffix,
                temperature=0.1,
                images=source_images,
                task=binding.task,
                reasoning_difficulty=reasoning_difficulty,
                reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""),
            )
        except Exception as exc:  # noqa: BLE001 - 出网失败只回结构化错误，不抛栈
            return {"ok": False, "detail": f"模型调用失败：{exc}"}
        used = result.get("usage") or {}
        usage["prompt_tokens"] += int(used.get("prompt_tokens") or 0)
        usage["completion_tokens"] += int(used.get("completion_tokens") or 0)
        finish_reason = str(result.get("finish_reason") or "").strip().lower()
        content = str(result.get("content") or "")
        if finish_reason in TRUNCATED_FINISH_REASONS:
            if not trunc_retry_used:
                trunc_retry_used = True
                retry_suffix = SOLVE_RETRY_SUFFIX
                logger.warning(
                    "solve 输出被截断，按缩减提示重试一次：model=%s finish_reason=%s usage=%s",
                    binding.model, finish_reason, usage,
                )
                continue
            elapsed_ms = int((time.monotonic() - started) * 1000)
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

        document = _solve_document_of(content)
        gate_code = ""
        gate_detail = ""
        if document is None:
            gate_code = "ANSWER_NEEDS_REVIEW"
            gate_detail = "模型返回的 JSON 无法解析，不能当作完整答卷落库"
        else:
            solution_body, answer_text, answer_source, note_text, raw_figures = (
                _solve_parts(document))
            solution_body = _clean_text(solution_body, 8000)
            answer_text = _clean_text(answer_text, 2000)
            if not solution_body:
                gate_code = "ANSWER_NEEDS_REVIEW"
                gate_detail = "模型没给出解析正文"
            elif not answer_text:
                gate_code = "ANSWER_NEEDS_REVIEW"
                gate_detail = "模型没给出答案（末尾「答案：」行与 answer 字段都为空）"
            else:
                kind, reason = type_guard.resolve_type(
                    document.get("type"), options=question["options"],
                    answer=answer_text)
                if kind is None:
                    gate_code = "TYPE_NEEDS_REVIEW"
                    gate_detail = reason
                else:
                    passed, gate_code, gate_detail, _selected = (
                        type_guard.verify_choice_answer(
                            kind, question["stem"], question["options"],
                            answer_text, document.get("option_checks")))
                    if passed:
                        break
        if not verify_retry_used:
            verify_retry_used = True
            retry_suffix = _solve_retry_prompt(gate_code, gate_detail)
            logger.warning(
                "solve 未过门禁，纠错重试一次：code=%s detail=%s model=%s",
                gate_code, gate_detail, binding.model,
            )
            continue
        elapsed_ms = int((time.monotonic() - started) * 1000)
        logger.warning(
            "solve 门禁未过：code=%s detail=%s model=%s usage=%s elapsed_ms=%d",
            gate_code, gate_detail, binding.model, usage, elapsed_ms,
        )
        return {
            "ok": False,
            "code": gate_code or "ANSWER_NEEDS_REVIEW",
            "needs_review": True,
            "detail": "%s。本题保留在待审，请人工核对题型与答案后再存。" % gate_detail,
            "finish_reason": finish_reason,
            "usage": usage,
            "attempts": attempts,
            "elapsed_ms": elapsed_ms,
        }

    if document is None or not kind:
        return {"ok": False, "detail": "模型没给出可用的解题结果。"}
    elapsed_ms = int((time.monotonic() - started) * 1000)
    warnings: list[str] = []
    normalized = fields.normalize_ai_fields(document, candidate_ctx, warnings)
    polished = question_text.clean_recognized_text(solution_body, "", "解析")
    solution_text = polished["text"]
    figure_assets: list[dict[str, Any]] = []
    figure_warnings: list[str] = []
    solver_doc: dict[str, Any] = {"solution": solution_text, "images": []}
    figures.apply(solver_doc, raw_figures, source_images, figure_warnings,
                  figure_assets, only_role="solution")
    solution_text = str(solver_doc.get("solution") or "")
    if solver_doc.get("images"):
        question["images"] = solver_doc["images"]
    module_code = str(normalized.get("module_code") or "")
    if normalized["knowledge_point_ids"] and not meta_catalog.points_match_module(
            normalized["knowledge_point_ids"],
            (context or {}).get("knowledge_points") if isinstance(context, dict) else [],
            module_code):
        # 模型选了模块，却挑了候选里别的模块的点（词面 top30 的无关项）：当没选，按模块补问。
        normalized["knowledge_point_ids"] = []
        normalized["knowledge_names"] = {}
    if not normalized["knowledge_point_ids"]:
        retry_ids, retry_names, _retry_tokens = await _fill_missing_knowledge(
            client=client, binding=binding, catalog_data=catalog_data,
            context=context or {}, question=question, solution=solution_text,
            module_code=module_code,
            reasoning_difficulty=reasoning_difficulty)
        if retry_ids:
            normalized["knowledge_point_ids"] = retry_ids
            normalized["knowledge_names"] = retry_names
    old_kind = question["type"]
    type_source = "ai"
    type_conflict = old_kind in QUESTION_TYPES and old_kind != kind
    if type_conflict:
        logger.warning(
            "题型由 AI 复核改判：model=%s raw=%s final=%s stem=%s",
            binding.model, old_kind, kind, question["stem"][:60],
        )
    question["type"] = kind
    question["answer"] = answer_text
    question.pop("solutions", None)
    question["solution"] = solution_text
    from ...ingest.intake import solution_split
    if solution_split.apply_split(question):
        solution_text = str(question.get("solution") or "")
    question["difficulty"] = normalized["difficulty"]
    if normalized["module_code"]:
        question["module_code"] = normalized["module_code"]
    if normalized["knowledge_point_ids"]:
        question["knowledge_point_ids"] = normalized["knowledge_point_ids"]
        question["knowledge_names"] = normalized["knowledge_names"]
    # 解析表格兜底成 tabular：题干/选项照原样，重复转换无害。
    tables.convert_fields(question)
    _mark_answer(question, "solve")
    note = _raw_text(note_text, 200)
    warnings = list(polished["warnings"]) + list(warnings) + figure_warnings
    if warnings:
        note = "；".join(([note] if note else []) + warnings)
    logger.info(
        "solve ok model=%s attempts=%d finish_reason=%s answer_source=%s type=%s "
        "type_source=%s difficulty=%s prompt_tokens=%d completion_tokens=%d elapsed_ms=%d",
        binding.model, attempts, finish_reason, answer_source, kind, type_source,
        normalized["difficulty"], usage["prompt_tokens"], usage["completion_tokens"],
        elapsed_ms,
    )
    return {
        "ok": True,
        "question": question,
        "source": build_exam_source(question),
        "note": note,
        "warnings": warnings,
        "figure_assets": figure_assets,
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


def _solution_ocr_text(value: Any, limit: int) -> str:
    """截图 OCR 字段清洗：只统一换行/定界符，保留 Markdown 段落与公式。"""
    if isinstance(value, list):
        value = "\n".join(str(item) for item in value)
    elif isinstance(value, dict):
        value = value.get("content") or value.get("final") or value.get("text") or ""
    text = unicodedata.normalize("NFC", str(value or ""))
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""
    return question_parser.normalize_latex(text)[:limit]


def _solution_ocr_document(content: str) -> dict[str, Any] | None:
    """模型输出 → JSON 对象；容忍 Markdown 代码块与对象前后的说明文字。"""
    text = str(content or "").strip()
    if not text:
        return None
    try:
        document = wire.loads(_strip_fences(text))
    except (TypeError, ValueError):
        return None
    return document if isinstance(document, dict) else None


def _solution_ocr_fields(document: dict[str, Any]) -> tuple[str, str, str]:
    """从 JSON 对象取 answer/solution/note；answer 允许为空。"""
    answer_raw = document.get("answer")
    if answer_raw is None:
        answer_raw = document.get("final_answer")
    if answer_raw is None:
        answer_raw = document.get("final")
    solution_raw = document.get("solution")
    if solution_raw is None:
        solution_raw = document.get("analysis")
    if solution_raw is None:
        solution_raw = document.get("content")
    if solution_raw is None:
        solution_raw = document.get("text")
    answer = _solution_ocr_text(answer_raw, 2000)
    solution = _solution_ocr_text(solution_raw, 20000)
    note = _raw_text(document.get("note"), 200)
    return answer, solution, note


async def solution_ocr(context: dict[str, Any] | None = None,
                       images: list[str] | None = None,
                       spot: str = "") -> dict[str, Any]:
    """【截图解析】：只做答案/解析区域 OCR 转写，使用「视觉识别(OCR)」任务绑定。

    不走题型判定、不补知识点、不计算推导；只回 ``{answer, solution}``。
    """
    binding = ai_center.resolve_task("ocr")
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
            return {"ok": False, "detail": f"截图没读出来：{reason}"}
        source_images.append(data_url)
    if not source_images:
        return {"ok": False, "detail": "没有可解析的截图：先框选题目/答案解析区域。"}
    ctx = context if isinstance(context, dict) else {}
    payload: dict[str, Any] = {}
    for key in ("stem", "question_no", "paper_title", "subject"):
        value = ctx.get(key)
        if value not in (None, "", []):
            payload[key] = value
    user_message = "请转写这张截图中的答案/解析区域（只转写看得见的原文，不要计算或补写）。\n"
    if payload:
        body = wire.dumps(payload, ensure_ascii=False)
        if len(body) > MAX_CONTEXT_CHARS:
            body = body[:MAX_CONTEXT_CHARS]
        user_message += "题目参照信息（仅作术语与题号参照，内容以截图为准）：\n" + body + "\n"
    if len(source_images) > 1:
        user_message += f"本次共 {len(source_images)} 张图，按发送顺序拼成同一块区域转写。\n"
    user_message += '请只输出一个 JSON 对象：{"answer": "...", "solution": "..."}。'
    client = OpenAICompatibleProvider(
        api_key=binding.api_key,
        base_url=binding.base_url,
        default_model=binding.model,
        timeout=120,
        label=binding.name,
    )
    try:
        result = await client.chat_completion(
            system_prompt=_SOLUTION_OCR_SYSTEM_PROMPT,
            user_message=user_message,
            temperature=0.1,
            images=source_images,
            task=binding.task,
            spot=spot or "截图解析",
            reasoning_difficulty=fields.valid_difficulty(ctx.get("difficulty")) or "L1",
            reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""),
        )
    except Exception as exc:  # noqa: BLE001 - 出网失败只回结构化错误，不抛栈
        return {"ok": False, "detail": f"模型调用失败：{exc}"}
    used = result.get("usage") or {}
    usage = {
        "prompt_tokens": int(used.get("prompt_tokens") or 0),
        "completion_tokens": int(used.get("completion_tokens") or 0),
    }
    finish_reason = str(result.get("finish_reason") or "").strip().lower()
    content = str(result.get("content") or "")
    if not content.strip():
        return {
            "ok": False,
            "detail": "模型没有返回任何内容（服务端可能拦下或空响应）",
            "model": binding.model,
            "usage": usage,
            "finish_reason": finish_reason,
        }
    document = _solution_ocr_document(content)
    if document is None:
        return {
            "ok": False,
            "detail": "模型没有返回可解析的 JSON：" + content[:500],
            "model": binding.model,
            "usage": usage,
            "finish_reason": finish_reason,
        }
    answer, solution, note = _solution_ocr_fields(document)
    if not answer and not solution:
        return {
            "ok": False,
            "detail": "截图里没认出答案或解析内容；请确认框选区域是否包含文字。",
            "model": binding.model,
            "usage": usage,
            "finish_reason": finish_reason,
        }
    from ...ingest.intake import solution_split
    split_entries = solution_split.split_solution_text(solution)
    result_payload = {
        "ok": True,
        "answer": answer,
        "solution": solution,
        "note": note,
        "model": binding.model,
        "mock": bool(result.get("mock")),
        "finish_reason": finish_reason,
        "usage": usage,
    }
    if len(split_entries) > 1:
        result_payload["solutions"] = split_entries
    return result_payload


async def recognize(
    images: list[str], context: dict[str, Any] | None = None, task: str = "ocr",
    spot: str = "",
) -> dict[str, Any]:
    """识别一道题。配置缺失、图片读不出、模型输出坏掉都返回结构化失败。

    ``spot`` 是这道题在运行日志里的定位（「第 5 题」），原样递给 AI 客户端；
    不传就是老样子，日志行不受影响。``task="solution_ocr"`` 只做截图 OCR 转写。
    """
    if task == "solve":
        return await solve(context, images)
    if task == "solution_ocr":
        return await solution_ocr(context, images, spot)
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

    catalog_data = meta_catalog.catalog()
    raw_context = meta_catalog.enrich_context(
        context if isinstance(context, dict) else {}, catalog_data)
    candidate_ctx = _candidates_of(raw_context)
    # 旧题型/旧答案/旧难度不进模型上下文，避免先入为主；只给题干、选项、题号与候选字典。
    payload: dict[str, Any] = {}
    for key in ("stem", "options", "question_no"):
        if raw_context.get(key) not in (None, "", []):
            payload[key] = raw_context.get(key)
    if candidate_ctx.get("modules"):
        payload["module_candidates"] = candidate_ctx["modules"]
    if candidate_ctx.get("knowledge_points"):
        payload["knowledge_candidates"] = _model_knowledge_candidates(
            candidate_ctx["knowledge_points"])
    if len(wire.dumps(payload, ensure_ascii=False)) > MAX_CONTEXT_CHARS:
        payload = {"stem": str(raw_context.get("stem") or "")[:6000]}
        if candidate_ctx.get("modules"):
            payload["module_candidates"] = candidate_ctx["modules"]
        if candidate_ctx.get("knowledge_points"):
            payload["knowledge_candidates"] = _model_knowledge_candidates(
                candidate_ctx["knowledge_points"])
    normalize_context = _candidate_context(raw_context)
    reasoning_difficulty = fields.valid_difficulty(raw_context.get("difficulty")) or "L1"
    base_message = (
        "已有信息（可能为空，仅作对照；以图为准；题型/难度/模块/知识点请独立判断）：\n"
        + wire.dumps(payload, ensure_ascii=False)
        + "\n本次输入共 %d 张图，按发送顺序从 0 编号；第 0 张是本题题目截图。"
          "figures 的 bbox 一律以 image_index 指定的那张图为基准，未写 image_index 默认第 0 张。"
          % len(source_images)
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
                system_prompt=_system_prompt(catalog_data),
                user_message=base_message + corrective,
                temperature=0.1,
                images=source_images,
                task=binding.task,
                spot=spot,
                reasoning_difficulty=reasoning_difficulty,
                reasoning_effort=str(getattr(binding, "reasoning_effort", "") or ""),
            )
        except Exception as exc:  # noqa: BLE001 - 出网失败只回结构化错误，不抛栈
            return {"ok": False, "detail": f"模型调用失败：{exc}"}

        content = str(result.get("content") or "")
        if not content.strip():
            if attempt == 0:
                corrective = "\n上一次没有返回任何内容（choices 为空）。请重新看题，只输出完整 JSON 对象。"
                continue
            return {"ok": False, "detail": "模型没有返回任何内容（服务端可能拦下或空响应）"}
        try:
            document = wire.loads(_strip_fences(content))
        except (TypeError, ValueError):
            if attempt == 0:
                corrective = "\n上一次没有返回可解析的 JSON。请只输出一个完整 JSON 对象，不要 Markdown 代码块。"
                continue
            return {"ok": False, "detail": "模型没有返回可解析的 JSON：" + content[:500]}
        if not isinstance(document, dict):
            if attempt == 0:
                corrective = "\n上一次返回的 JSON 不是对象。请只输出一个 JSON 对象。"
                continue
            return {"ok": False, "detail": "模型返回的 JSON 不是对象"}
        if not str(document.get("stem") or "").strip():
            return {"ok": False, "detail": "模型没认出题干；题图可能太糊或不是题目。"}

        warnings: list[str] = []
        figure_assets: list[dict[str, Any]] = []
        try:
            question = normalize_question(
                document, normalize_context, warnings, images=source_images,
                figure_assets=figure_assets)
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
        module_code = str(question.get("module_code") or "")
        if question.get("knowledge_point_ids") and not meta_catalog.points_match_module(
                question.get("knowledge_point_ids"),
                raw_context.get("knowledge_points") if isinstance(raw_context, dict) else [],
                module_code):
            question.pop("knowledge_point_ids", None)
            question.pop("knowledge_names", None)
        if not question.get("knowledge_point_ids"):
            retry_ids, retry_names, _retry_tokens = await _fill_missing_knowledge(
                client=client, binding=binding, catalog_data=catalog_data,
                context=raw_context, question=question,
                solution=str(question.get("solution") or ""),
                module_code=module_code,
                reasoning_difficulty=reasoning_difficulty)
            if retry_ids:
                question["knowledge_point_ids"] = retry_ids
                question["knowledge_names"] = retry_names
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
            "figure_assets": figure_assets,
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
