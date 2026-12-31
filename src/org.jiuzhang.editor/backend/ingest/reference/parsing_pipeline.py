"""整卷拆题后处理主流程（纯函数，供 MinerU 整卷回填调用）。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/parsing_pipeline.py::post_process_pdf_parsed_questions`` 与
``_sanitize_answers`` / ``_split_source_by_question_no`` / ``_find_source_page_by_overlap``
等辅助；结构规则在 ``parsing_structures.py``，插图归属在 ``figure_repair.py``。
改动范围：
- 去掉参考项目的 Flask 任务系统、上传目录 glob、`mathbank.main` 与数据库依赖，
  改成本地纯函数接口：配图来源由调用方传 ``image_assets`` / ``layout`` / ``page_texts``；
- 适配九章 MinerU 整卷结果包（相对路径 ``images/...``）与待审池资产映射，
  不再要求临时 `pdf_crop_*` 文件；
- 选项环境先折算为九章可解析的 markdown 选项行，再走源段对齐、解析泄漏截断、
  选项找回/合成、题型纠正、缺选项/缺图告警、插图归属修复与答案静默净化。
"""

from __future__ import annotations

import re

from jzo_plugin_sdk.content import fraction_style

from . import answer_layer, image_references, output_fidelity, pdf_table_evidence
from . import parsing_structures as ps
from .figure_common import FIGURE_BLOCK_TYPES
from .figure_repair import repair_parsed_questions

_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
_LATEX_IMAGE_RE = re.compile(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}")


def _latex_images_to_markdown(text: str) -> str:
    if not isinstance(text, str) or "\\includegraphics" not in text:
        return text
    return _LATEX_IMAGE_RE.sub(
        lambda match: "![](%s)" % match.group(1).strip(), text)
_PLACEHOLDER_TAG_RE = re.compile(r"\[插图待补\s*[:：]\s*图\s*(\d+)\s*\]")
_INTERNALS = ("parsing_pipeline", "parsing_structures", "figure_repair")


def _sanitize_answers(parsed_questions: list, generate_answers_bool: bool,
                      preserve_extracted_answers: bool = False) -> list:
    marker = "[EXTRACTED_ORIGINAL]"
    for q in parsed_questions:
        answer = q.get("answer_markdown", "")
        if not answer:
            q["answer_markdown"] = ""
            continue
        if not generate_answers_bool:
            if preserve_extracted_answers or marker in answer:
                q["answer_markdown"] = answer.replace(marker, "").strip()
            else:
                q["answer_markdown"] = ""
                q["_answer_sanitized"] = True
        else:
            q["answer_markdown"] = answer.replace(marker, "").strip()
    return parsed_questions


def _known_images(image_assets, layout) -> list[str]:
    paths: list[str] = []
    if isinstance(image_assets, dict):
        paths.extend(str(key) for key in image_assets if str(key).strip())
    elif isinstance(image_assets, (list, tuple)):
        paths.extend(str(item) for item in image_assets if str(item).strip())
    for record in layout if isinstance(layout, list) else []:
        if isinstance(record, dict):
            path = str(record.get("path") or record.get("img_path") or "").strip()
            if path:
                paths.append(path)
    return list(dict.fromkeys(paths))


def _canonical_ref(ref: str, known_paths: list[str]) -> str | None:
    text = str(ref or "").strip()
    if not text or text.startswith(("/static/", "asset://", "data:", "http://", "https://")):
        return text if text else None
    if not known_paths:
        return text
    base = text.split("?")[0].replace("\\", "/").rsplit("/", 1)[-1]
    for path in known_paths:
        if path == text or path.replace("\\", "/").rsplit("/", 1)[-1] == base:
            return path
    return None


def _replace_placeholders(text: str, layout_paths: list[str], known_paths: list[str]
                          ) -> tuple[str, list[str]]:
    mapped: list[str] = []
    if not isinstance(text, str) or not text:
        return text, mapped

    def by_tag(match: re.Match) -> str:
        number = int(match.group(1))
        if 1 <= number <= len(layout_paths):
            path = layout_paths[number - 1]
            mapped.append(path)
            return "![](%s)" % path
        return match.group(0)

    text = _PLACEHOLDER_TAG_RE.sub(by_tag, text)
    for pattern in (_IMAGE_RE, _LATEX_IMAGE_RE):
        def replace(match: re.Match, pattern=pattern) -> str:
            raw = match.group(1).strip()
            base = raw.replace("\\", "/").rsplit("/", 1)[-1]
            if known_paths and _canonical_ref(raw, known_paths) is not None:
                return match.group(0)
            guess = re.search(r"图\s*(\d+)", base)
            if guess and 1 <= int(guess.group(1)) <= len(layout_paths):
                path = layout_paths[int(guess.group(1)) - 1]
                mapped.append(path)
                return "![](%s)" % path
            return match.group(0)
        text = pattern.sub(replace, text)
    return text, mapped


def _refs_in(text: str) -> list[str]:
    refs = []
    if not isinstance(text, str) or not text:
        return refs
    for pattern in (_IMAGE_RE, _LATEX_IMAGE_RE):
        refs.extend(match.group(1).strip() for match in pattern.finditer(text))
    return refs


def _strip_ref(text: str, ref: str) -> str:
    if not isinstance(text, str) or not text:
        return text
    pattern = re.compile(r"!\[[^\]]*\]\(\s*[^)]*" + re.escape(ref) + r"[^)]*\)\s*"
                         r"|\\includegraphics(?:\[[^\]]*\])?\{[^}]*"
                         + re.escape(ref) + r"[^}]*\}")
    lines = []
    for line in text.split("\n"):
        if ref in line:
            cleaned = re.sub(r"\s+", " ", pattern.sub("", line)).strip()
            if not cleaned:
                continue
            lines.append(cleaned)
        else:
            lines.append(line)
    return "\n".join(lines).strip()


def _insert_ref_before_options(content: str, ref: str) -> str:
    lines = content.split("\n")
    for index, line in enumerate(lines):
        if ps._STEM_OPTION_LINE_RE.match(line):
            if index > 0 and not lines[index - 1].strip():
                lines.insert(index, "![](%s)" % ref)
                return "\n".join(lines)
            lines.insert(index, "![](%s)" % ref)
            lines.insert(index + 1, "")
            return "\n".join(lines)
    return content.rstrip() + "\n\n![](%s)" % ref


def _overlap_score(content: str, page_text: str) -> int:
    probes = re.findall(r"[\u4e00-\u9fa5]{4,}", content or "")
    if not probes:
        probes = re.findall(r"[A-Za-z0-9$]{6,}", content or "")
    score = 0
    for probe in probes:
        for start in range(0, max(0, len(probe) - 3), 3):
            piece = probe[start:start + 4]
            if piece and piece in (page_text or ""):
                score += 1
                break
    return score


def find_source_page_by_overlap(content: str, page_texts: list) -> int:
    best, best_score = -1, 0
    for index, page_text in enumerate(page_texts or []):
        score = _overlap_score(content, str(page_text or ""))
        if score > best_score:
            best, best_score = index, score
    return best


def _assign_images(parsed_questions: list, *, known_paths: list[str],
                   layout_paths: list[str], layout, page_texts) -> None:
    assigned: set[str] = set()
    page_images: dict[int, list[str]] = {}
    for record in layout if isinstance(layout, list) else []:
        if not isinstance(record, dict):
            continue
        path = str(record.get("path") or record.get("img_path") or "").strip()
        if not path:
            continue
        # 表格块（type=table）是文字表/表图的来源，不是题图；统一由
        # pdf_table_evidence 判据过滤（口径与参考 parsing_pipeline 一致）。
        if not pdf_table_evidence.is_figure_block(record):
            continue
        try:
            page_idx = int(record.get("page_idx") or 0)
        except (TypeError, ValueError):
            page_idx = 0
        page_images.setdefault(page_idx, []).append(path)

    for q in parsed_questions:
        if not isinstance(q, dict):
            continue
        q["source"] = str(q.get("source") or q.get("_paper_title") or "").strip()
        for field in ("content", "answer_markdown"):
            if isinstance(q.get(field), str):
                text = re.sub(r"\\n(?![a-z])", "\n", q[field])
                text, extra = _replace_placeholders(text, layout_paths, known_paths)
                q[field] = text
                if extra:
                    q["referenced_images"] = list(q.get("referenced_images") or []) + extra
        found: list[str] = []
        seen: set[str] = set()
        for field in ("content", "answer_markdown"):
            for ref in _refs_in(q.get(field) or ""):
                canonical = _canonical_ref(ref, known_paths)
                if canonical and canonical not in seen:
                    seen.add(canonical)
                    found.append(canonical)
        for ref in q.get("referenced_images") or []:
            canonical = _canonical_ref(str(ref), known_paths)
            if canonical and canonical not in seen:
                seen.add(canonical)
                found.append(canonical)
        owned = []
        duplicated = []
        for ref in found:
            base = ref.replace("\\", "/").rsplit("/", 1)[-1]
            if base in assigned:
                duplicated.append(ref)
            else:
                owned.append(ref)
        if duplicated:
            for field in ("content", "answer_markdown"):
                for ref in duplicated:
                    q[field] = _strip_ref(q.get(field) or "", ref)
        assigned.update(ref.replace("\\", "/").rsplit("/", 1)[-1] for ref in owned)
        q["image_paths"] = owned
        q["_text_crops"] = [ref for ref in owned
                            if ref in (q.get("content") or "")
                            or ref in (q.get("answer_markdown") or "")]
        if page_texts:
            q["_source_page"] = find_source_page_by_overlap(
                (q.get("content") or "") + "\n" + (q.get("answer_markdown") or ""),
                page_texts)
        else:
            q["_source_page"] = -1

    if page_texts and page_images:
        claimed = {ref.replace("\\", "/").rsplit("/", 1)[-1]
                   for q in parsed_questions for ref in (q.get("image_paths") or [])}
        for q in parsed_questions:
            if q.get("image_paths"):
                continue
            page = int(q.get("_source_page", -1))
            if page < 0:
                continue
            remaining = [path for path in page_images.get(page, [])
                         if path.replace("\\", "/").rsplit("/", 1)[-1] not in claimed]
            if not remaining:
                continue
            path = remaining[0]
            claimed.add(path.replace("\\", "/").rsplit("/", 1)[-1])
            q["image_paths"] = [path]
            q["content"] = _insert_ref_before_options(q.get("content") or "", path)
            q["_image_review"] = sorted(set(q.get("_image_review") or []) | {"failsafe"})


def _finalize_images(parsed_questions: list) -> None:
    for q in parsed_questions:
        if not isinstance(q, dict):
            continue
        paths = list(q.get("image_paths") or [])
        content = q.get("content") or ""
        q_type = q.get("question_type") or ""
        answer = q.get("answer_markdown") or ""
        candidates = [url for url in paths if url and url not in answer]
        filled = []
        if content:
            content, filled = ps.backfill_choice_images(content, candidates, q_type)
            if not filled:
                content, filled = ps.synthesize_image_choices(content, candidates, q_type)
        if filled:
            q["content"] = content
            q["_image_review"] = sorted(set(q.get("_image_review") or []) | {"failsafe"})
        content = q.get("content") or ""
        counts: dict[str, int] = {}
        for ref in _refs_in(content):
            base = ref.split("?")[0].rsplit("/", 1)[-1]
            counts[base] = counts.get(base, 0) + 1
        if any(times > 1 for times in counts.values()):
            q["_image_review"] = sorted(set(q.get("_image_review") or []) | {"duplicate"})
        referenced = set(q.pop("_text_crops", None) or [])
        reasons = set(q.get("_image_review") or [])
        loose = [path for path in paths if path not in referenced]
        if len(loose) >= 3:
            reasons.add("many")
        if reasons:
            q["_image_review"] = sorted(reasons)
        else:
            q.pop("_image_review", None)


def _reference_missing_images(parsed_questions: list) -> None:
    """image_paths 里归属本题、但正文/解析都没写引用的图补回题干，确保映射时能挂资产。"""
    for q in parsed_questions:
        if not isinstance(q, dict):
            continue
        content = q.get("content") or ""
        answer = q.get("answer_markdown") or ""
        for ref in q.get("image_paths") or []:
            if not ref or ref in content or ref in answer:
                continue
            content = _insert_ref_before_options(content, ref)
            q["_image_review"] = sorted(
                set(q.get("_image_review") or []) | {"failsafe"})
        q["content"] = content


def _separate_section_heads(text: str) -> str:
    """兼容旧调用：板块拆段（实现统一在 ``answer_layer.separate_section_heads``）。"""
    return answer_layer.separate_section_heads(text)


def _normalize_answer_markdown(questions: list) -> None:
    """合并 answer_markdown 先过参考口径的板块格式归一（拆块/空壳【答案】清理）。"""
    for q in questions:
        answer = q.get("answer_markdown")
        if not isinstance(answer, str) or not answer.strip():
            continue
        q["answer_markdown"] = answer_layer.normalize_answer_markdown(answer)


def _reconcile_images(questions: list) -> None:
    for q in questions:
        merged, added = image_references.reconcile_question_image_paths(
            q.get("image_paths"), q.get("content") or "",
            q.get("answer_markdown") or "")
        if added:
            q["image_paths"] = merged


def post_process_pdf_parsed_questions(
    parsed_questions: list, paper_title: str = "", task_id: str | None = None,
    ocr_results: list | None = None, source_text: str = "",
    generate_answers_bool: bool = False, figure_layout: dict | None = None,
    *, page_texts: list | None = None, layout: list | None = None,
    image_assets: dict | None = None, fidelity_out: dict | None = None,
) -> list:
    """整卷拆题后处理（纯函数）：返回处理后的题目列表，就地写入配图/告警字段。"""
    questions = [q for q in parsed_questions if isinstance(q, dict)]
    # 保真对账看模型原始输出（choices 环境仍保留），避免本适配先把环境折成
    # markdown 选项行后把「choices/\item 数量」误判成丢失。
    raw_questions = [
        {"content": q.get("content") or "", "answer_markdown": q.get("answer_markdown") or ""}
        for q in questions
    ]
    for q in questions:
        q.setdefault("_paper_title", str(paper_title or "").strip())
        for field in ("content", "answer_markdown"):
            if isinstance(q.get(field), str):
                q[field] = ps.choices_env_to_markdown(q[field])
                q[field] = _latex_images_to_markdown(q[field])
    questions = ps.truncate_ai_solutions(questions, source_text, generate_answers_bool)
    questions = ps.flag_missing_options(questions, source_text)
    questions = ps.flag_missing_figures(questions, source_text)
    # 先把题干里混进的【解析】整块挪走，后续配图插入/归属修复才落在真正的题干区。
    ps.clean_question_structures(questions)
    _normalize_answer_markdown(questions)
    known_paths = _known_images(image_assets, layout)
    layout_paths = [str(record.get("path") or record.get("img_path") or "").strip()
                    for record in (layout if isinstance(layout, list) else [])
                    if isinstance(record, dict)]
    layout_paths = [path for path in layout_paths if path]
    page_texts = page_texts if isinstance(page_texts, list) and page_texts else (
        ocr_results if isinstance(ocr_results, list) else [])
    _assign_images(questions, known_paths=known_paths, layout_paths=layout_paths,
                   layout=layout, page_texts=page_texts)
    _finalize_images(questions)
    repair_parsed_questions(questions, figure_layout=figure_layout)
    _reference_missing_images(questions)
    _reconcile_images(questions)
    report = output_fidelity.check_split_output_fidelity(raw_questions, source_text)
    for q, raw in zip(questions, raw_questions):
        if raw.get("_fidelity_review"):
            q["_fidelity_review"] = list(raw["_fidelity_review"])
    if fidelity_out is not None:
        fidelity_out.clear()
        fidelity_out.update(report)
    # 参考项目 `/api/format/fractions` 的分式口径：主级次 \dfrac，上标/分式内 \frac。
    for q in questions:
        for field in ("content", "answer_markdown"):
            if isinstance(q.get(field), str) and q.get(field):
                q[field] = fraction_style.normalize_fraction_style(q[field])
    for q in questions:
        if ps.enforce_multi_choice_from_answer(q):
            q["_type_enforced"] = "multi_choice"
    return questions


__all__ = [
    "_sanitize_answers", "find_source_page_by_overlap",
    "post_process_pdf_parsed_questions",
]
