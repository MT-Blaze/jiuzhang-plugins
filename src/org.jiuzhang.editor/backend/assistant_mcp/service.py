"""MCP 助手录入的宿主侧事务：待审工作区、预检码与幂等入库。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
沿用参考项目 ``mathbank/mcp_intake.py`` / ``mcp_import_api.py`` 的
submit_questions → preview_import(preview_token) → commit_import(回执) 三段语义；
写入目标改为九章 ``bank.provider`` 的契约 3.2 题库，字段校验走
``jzo_plugin_sdk.questions``，查重复用 editor 插件待审池同一套 ``similarity_report``。
"""

from __future__ import annotations

import copy
import hashlib
import re
import secrets
from typing import Any

from pydantic import ValidationError

from jzo_plugin_sdk import backends as backend_client
from jzo_plugin_sdk import capabilities as capability_services
from jzo_plugin_sdk import dedupe as bank_dedupe
from jzo_plugin_sdk import documents as sdk_docs
from jzo_plugin_sdk.contract import CONTRACT_VERSION
from jzo_plugin_sdk.questions import (
    QuestionValidationError,
    prepare_new_question,
    validate_question,
)

from ..ai.recognition.type_guard import QUESTION_TYPES
from ..pending.dedupe.engine import similarity_report
from . import format as fmt
from . import schemas, workspace
from .reader import BankReader, ReadError

_PATH_RE = re.compile(r"(?:/|\b)static/(?:test_)?uploads/|<img\b|!\[.*?\]\s*\(|data:image/", re.I)


class WorkspaceError(ValueError):
    """可展示给用户的业务错误，不含路径与令牌。"""


def _validation_message(exc: ValidationError) -> str:
    fields = []
    for error in exc.errors(include_input=False, include_url=False):
        loc = error.get("loc") or ()
        if loc:
            fields.append(str(loc[0]))
    suffix = "（" + "、".join(sorted(set(fields))) + "）" if fields else ""
    return "请按工具说明检查参数" + suffix


def _provider_call(method: str, *args: Any, **kwargs: Any) -> Any:
    try:
        return backend_client.call("bank.provider", method, *args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 题库引擎不可用时给出可读错误
        name = type(exc).__name__
        raise WorkspaceError("九章题库引擎暂不可用：" + name) from None


def _provider_id() -> str:
    try:
        return str(capability_services.active("bank.provider") or "")
    except Exception:  # noqa: BLE001
        return ""


def catalog() -> dict[str, Any]:
    raw = _provider_call("ai_meta_catalog")
    if not isinstance(raw, dict):
        raw = {}
    points = {str(item.get("code")): str(item.get("name") or item.get("code"))
              for item in raw.get("knowledge_points") or [] if isinstance(item, dict)}
    difficulties = {str(item.get("code")): str(item.get("name") or item.get("code"))
                    for item in raw.get("difficulties") or [] if isinstance(item, dict)}
    if not difficulties:
        difficulties = {code: code for code in ("L1", "L2", "L3", "L4", "L5")}
    modules = {str(item.get("code")): str(item.get("name") or item.get("code"))
               for item in raw.get("modules") or [] if isinstance(item, dict)}
    return {"points": points, "difficulties": difficulties, "modules": modules,
            "question_types": list(QUESTION_TYPES)}


def _catalog_digest(cat: dict[str, Any]) -> str:
    return workspace.canonical_digest({
        "points": sorted(cat["points"].items()),
        "difficulties": sorted(cat["difficulties"].items()),
        "modules": sorted(cat["modules"].items()),
        "types": cat["question_types"],
    })


def _validate_proposal(proposal: dict[str, Any], number: int, cat: dict[str, Any],
                       used_codes: set[str]) -> dict[str, Any]:
    cleaned = copy.deepcopy(proposal)
    qtype = fmt.normalize_qtype(str(cleaned.get("question_type") or ""))
    if qtype and qtype not in cat["question_types"]:
        raise WorkspaceError(f"第 {number} 题题型无效，请查 get_capabilities 或留空。")
    difficulty = fmt.normalize_difficulty(cleaned.get("difficulty"))
    if difficulty and difficulty not in cat["difficulties"]:
        raise WorkspaceError(f"第 {number} 题难度无效，请查 get_capabilities 或留空。")
    cleaned["question_type"] = qtype
    cleaned["difficulty"] = difficulty or None
    for field in fmt.TEXT_FIELDS:
        value = str(cleaned.get(field) or "")
        if "\x00" in value or _PATH_RE.search(value):
            raise WorkspaceError(f"第 {number} 题请直接写题文；不能传入文件路径、外链图片或 Markdown 图片引用。")
    points = []
    seen: set[str] = set()
    for item in cleaned.get("knowledge_points") or []:
        code = str(item.get("code") or "").strip()
        if code not in cat["points"]:
            raise WorkspaceError(f"第 {number} 题存在未知知识点编码，请先查询目录。")
        if code in seen:
            raise WorkspaceError(f"第 {number} 题存在重复知识点。")
        seen.add(code)
        if code not in used_codes:
            if len(used_codes) >= 64:
                raise WorkspaceError("一批最多引用 64 个不同知识点，请分批处理。")
            used_codes.add(code)
        points.append({"code": code, "name": cat["points"][code]})
    cleaned["knowledge_points"] = points
    return cleaned


def _target_qid(batch_id: str, index: int) -> str:
    return "q_" + hashlib.sha256(f"{batch_id}:{index}".encode("utf-8")).hexdigest()[:24]


def _proposal_format_issue(proposal: dict[str, Any]) -> str:
    options = proposal.get("options")
    explicit = options if isinstance(options, list) and options else None
    return fmt.format_issue(proposal, explicit_options=explicit)


def _build_document(proposal: dict[str, Any], *, batch_id: str, target_qid: str, number: int,
                    cat: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    qtype = fmt.normalize_qtype(str(proposal.get("question_type") or ""))
    difficulty = fmt.normalize_difficulty(proposal.get("difficulty"))
    if not qtype or qtype not in cat["question_types"] or not difficulty \
            or difficulty not in cat["difficulties"]:
        return None, "请核对题型和难度"
    content = str(proposal.get("content") or "")
    answer_markdown = str(proposal.get("answer_markdown") or "").strip()
    review = str(proposal.get("review") or "").strip()
    source_text = str(proposal.get("source") or "").strip()
    explicit = proposal.get("options")
    explicit_list = list(explicit) if isinstance(explicit, list) and explicit else []
    options: list[dict[str, str]] = []
    stem = content
    answer: dict[str, Any] | None = None
    solution = ""
    if qtype in ("single_choice", "multiple_choice"):
        try:
            options = fmt.validate_explicit_options(explicit_list) if explicit_list else []
            if not options:
                parsed = fmt.parse_choices(content)
                if parsed is None:
                    return None, r"请把全部选项放入一对 \begin{choices} 和 \end{choices} 中，每项以 \item 开头。"
                stem, options = parsed
        except fmt.FormatError as exc:
            return None, str(exc)
        keys = proposal.get("choice_keys")
        raw_keys = [str(key).strip().upper() for key in keys] if isinstance(keys, list) else []
        raw_keys = list(dict.fromkeys(key for key in raw_keys if key))
        if not raw_keys:
            raw_keys = fmt.answer_letters(answer_markdown)
        if not raw_keys:
            return None, "无法确定正确选项，请填写 choice_keys 或在 answer_markdown 开头写明答案字母（如「答案：C」）。"
        valid_keys = {option["key"] for option in options}
        if any(key not in valid_keys for key in raw_keys):
            return None, "choice_keys 含有选项里不存在的标号，请核对。"
        if qtype == "single_choice" and len(raw_keys) != 1:
            return None, "单选题只能有一个正确选项。"
        if qtype == "multiple_choice" and not 2 <= len(raw_keys) <= 8:
            return None, "多选题应有 2 至 8 个正确选项。"
        answer = {"kind": "choice", "choice_keys": raw_keys, "final": ",".join(raw_keys)}
        if answer_markdown:
            solution = answer_markdown
        stem = stem.strip()
    else:
        if explicit_list:
            return None, "只有选择题/多选题可以带 options 选项数组。"
        stem = content.strip()
        if answer_markdown:
            kind = "proof" if qtype == "proof" else "text"
            answer = {"kind": kind, "content": answer_markdown[:20000],
                      "final": answer_markdown[:2000]}
            solution = answer_markdown
    taxonomy: dict[str, Any] = {}
    for key, field in (("textbook", "category_compulsory"), ("chapter", "category_chapter"),
                       ("section", "category_knowledge")):
        value = str(proposal.get(field) or "").strip()
        if value:
            if len(value) > 64:
                return None, f"{field} 最长 64 字符"
            taxonomy[key] = value
    points = proposal.get("knowledge_points") or []
    if points:
        taxonomy["knowledge_point_ids"] = [item["code"] for item in points]
        taxonomy["knowledge_names"] = {item["code"]: item["name"] for item in points}
    extensions: dict[str, Any] = {}
    mcp_slot: dict[str, Any] = {}
    if review:
        mcp_slot["review"] = review
    if source_text:
        mcp_slot["source_text"] = source_text
    mcp_slot["mcp_batch_id"] = batch_id
    extensions["org.jiuzhang.mcp"] = mcp_slot
    document: dict[str, Any] = {
        "schema_version": CONTRACT_VERSION,
        "id": target_qid,
        "type": qtype,
        "stem_key": "s_" + target_qid[2:],
        "prompt": "",
        "ordinal": 1,
        "stem": stem,
        "difficulty": difficulty,
        "extensions": extensions,
    }
    if options:
        document["options"] = [{"key": option["key"], "content": option["content"]} for option in options]
    if answer is not None:
        document["answer"] = answer
    if solution:
        document["solution"] = solution
    if taxonomy:
        document["taxonomy"] = taxonomy
    if source_text:
        document["source"] = {"paper_title": source_text[:120]}
    try:
        prepared = prepare_new_question(document)
        cleaned = sdk_docs.intake_document(prepared, strict=True)
        validate_question(cleaned)
    except QuestionValidationError as exc:
        return None, "题目不符合九章契约：" + "；".join(str(item) for item in exc.errors[:3])
    return cleaned, ""


def _doc_fingerprint(doc: dict[str, Any]) -> str:
    stable = {key: value for key, value in doc.items() if key != "meta"}
    return workspace.canonical_digest(stable)


def _preflight(batch: dict[str, Any], cat: dict[str, Any], reader: BankReader) -> dict[str, Any]:
    saved = set(batch["receipts"])
    blocked: list[dict[str, Any]] = []
    valid: list[tuple[int, dict[str, Any], dict[str, Any]]] = []
    for row in batch["questions"]:
        idx = int(row["idx"])
        if idx in saved:
            continue
        proposal = row["proposal"]
        issue = _proposal_format_issue(proposal)
        if not issue:
            issue = str(row.get("format_issue") or "")
        if issue:
            blocked.append({"number": idx + 1, "reason": issue, "level": "none",
                            "existing_ids": [], "existing_seq_nums": [], "same_batch_numbers": []})
            continue
        doc, build_issue = _build_document(
            proposal, batch_id=batch["id"], target_qid=row["target_qid"],
            number=idx + 1, cat=cat)
        if build_issue or doc is None:
            blocked.append({"number": idx + 1, "reason": build_issue or "请核对题卡",
                            "level": "none", "existing_ids": [], "existing_seq_nums": [],
                            "same_batch_numbers": []})
            continue
        valid.append((idx, doc, proposal))
    # 批内查重：同题型 + 同归一题干 + 同选项指纹的题全部拦下，不给预检码。
    keys: dict[str, list[int]] = {}
    for idx, doc, _proposal in valid:
        key = bank_dedupe.fingerprint(doc.get("type"), doc.get("stem"), doc.get("options") or [], "[]")
        keys.setdefault(key, []).append(idx)
    batch_dup: dict[int, list[int]] = {}
    for group in keys.values():
        if len(group) > 1:
            for idx in group:
                batch_dup[idx] = sorted(other + 1 for other in group if other != idx)
    provider = _provider_id()
    ready: list[dict[str, Any]] = []
    for idx, doc, proposal in valid:
        if idx in batch_dup:
            blocked.append({
                "number": idx + 1, "reason": "本批存在重复或高度相近题，请核对后只保留一道。",
                "level": "high", "existing_ids": [], "existing_seq_nums": [],
                "same_batch_numbers": batch_dup[idx],
            })
            continue
        if not provider:
            blocked.append({"number": idx + 1, "reason": "查重索引暂不可用，请稍后重试或在网页核对",
                            "level": "none", "existing_ids": [], "existing_seq_nums": [],
                            "same_batch_numbers": []})
            continue
        report = similarity_report(provider, doc, [])
        if report.get("hit"):
            existing_id = str(report.get("existing_id") or "")
            seq = reader.ordinal_for(existing_id) if existing_id else None
            blocked.append({
                "number": idx + 1, "reason": "存在疑似重复或相近题，请在网页核对",
                "level": str(report.get("level") or "none"),
                "existing_ids": [existing_id] if existing_id else [],
                "existing_seq_nums": [seq] if seq is not None else [],
                "same_batch_numbers": [],
                "answer_same": (report.get("answer") or {}).get("same"),
                "confidence": report.get("confidence") or {},
            })
            continue
        ready.append({"idx": idx, "proposal": proposal, "doc": doc,
                      "fingerprint": _doc_fingerprint(doc),
                      "payload_sha256": workspace.canonical_digest(proposal)})
    blocked.sort(key=lambda item: item["number"])
    signature = workspace.canonical_digest({
        "batch": batch["id"], "payload": batch["payload_sha256"],
        "catalog": _catalog_digest(cat),
        "ready": [[item["idx"], item["fingerprint"]] for item in ready],
        "blocked": blocked,
    }) if ready else None
    return {"ready": ready, "blocked": blocked, "signature": signature, "saved": saved}


def _receipts_view(batch: dict[str, Any], reader: BankReader | None) -> list[dict[str, Any]]:
    result = []
    for idx, receipt in sorted(batch["receipts"].items()):
        qid = receipt["question_id"]
        seq = reader.ordinal_for(qid) if reader is not None else None
        deleted = (not reader.is_active(qid)) if reader is not None else False
        result.append({"number": int(idx) + 1, "id": qid, "seq_num": seq, "deleted": deleted})
    return result


def _status_view(batch: dict[str, Any], reader: BankReader | None = None) -> dict[str, Any]:
    receipts = _receipts_view(batch, reader)
    saved = len(receipts)
    count = int(batch["count"])
    format_issues = []
    for row in batch["questions"]:
        idx = int(row["idx"])
        if idx in batch["receipts"]:
            continue
        issue = _proposal_format_issue(row["proposal"])
        if issue:
            format_issues.append({"number": idx + 1, "reason": issue})
    item: dict[str, Any] = {
        "kind": "batches", "id": batch["id"], "batch_id": batch["id"],
        "title": batch["title"], "version_code": batch["version_code"],
        "created": batch["created_at"], "count": count, "saved": saved,
        "remaining": count - saved, "status": "pending_review",
        "receipts": receipts, "web_saved_numbers": [], "format_issues": format_issues,
    }
    if saved == count:
        item["status"] = "saved"
    elif saved:
        item["status"] = "partial"
    next_step = "如已要求入库，继续预检和提交。否则请核对题卡与 format_issues 后重新提交修正稿。"
    if item["status"] == "saved":
        next_step = "工作区已收到全部入库回执；重复提交同一批次会复用原回执。"
    elif format_issues:
        next_step = "有格式问题的题保留待审。核对原件后只重提已修正的题，原稿仍保留。"
    if any(receipt["deleted"] for receipt in receipts):
        next_step += "部分已入库题后来被删除，见 receipts 的 deleted，不得重复新增。"
    item["next"] = next_step
    return item


def submit(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        model = schemas.Submission.model_validate(payload)
    except ValidationError as exc:
        raise WorkspaceError(_validation_message(exc)) from None
    if model.material_id:
        raise WorkspaceError("九章 MCP 暂不支持材料编号；请直接粘贴题文提交。")
    if any(question.figures for question in model.questions):
        raise WorkspaceError("九章 MCP 暂不支持材料配图；请在九章网页端补充图片或移除 figures 后提交。")
    cat = catalog()
    used_codes: set[str] = set()
    questions: list[dict[str, Any]] = []
    for number, question in enumerate(model.questions, 1):
        cleaned = _validate_proposal(question.model_dump(), number, cat, used_codes)
        questions.append(cleaned)
    canonical = {"title": model.title, "version_code": "jiuzhang", "questions": questions}
    digest = workspace.canonical_digest(canonical)
    batch_id = digest[:32]
    manifest = {"title": model.title, "version_code": "jiuzhang", "count": len(questions),
                "sha256": digest, "catalog": _catalog_digest(cat)}
    rows = [{"target_qid": _target_qid(batch_id, idx), "proposal": question,
             "format_issue": _proposal_format_issue(question)}
            for idx, question in enumerate(questions)]
    batch = workspace.create_batch(batch_id, digest, model.title, "jiuzhang", rows, manifest)
    return _status_view(batch, None)


def preview(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        request = schemas.Preview.model_validate(payload)
    except ValidationError as exc:
        raise WorkspaceError(_validation_message(exc)) from None
    try:
        batch = workspace.get_batch(request.batch_id)
    except workspace.WorkspaceError as exc:
        raise WorkspaceError(str(exc)) from None
    cat = catalog()
    try:
        with BankReader() as reader:
            state = _preflight(batch, cat, reader)
    except (FileNotFoundError, ReadError) as exc:
        raise WorkspaceError(str(exc) or "题库数据库暂不可读") from None
    ready_numbers = [item["idx"] + 1 for item in state["ready"]]
    saved = len(state["saved"])
    count = int(batch["count"])
    if state["ready"]:
        workspace.save_preview(batch["id"], str(state["signature"]), str(state["signature"]))
        status = "ready"
        next_step = "用户已要求入库时，原样提交 batch_id 和 preview_token。只新增 ready_numbers 所列题目。"
    else:
        workspace.clear_preview(batch["id"])
        status = "saved" if saved == count else ("needs_review" if state["blocked"] else "pending_review")
        next_step = "没有可入库的题卡。"
    result: dict[str, Any] = {
        "batch_id": batch["id"], "total": count, "already_saved": saved,
        "blocked": state["blocked"], "web_saved_numbers": [],
        "ready_numbers": ready_numbers, "created_count": 0, "status": status,
        "saved": saved, "remaining": count - saved,
    }
    if state["ready"]:
        result.update(preview_token=state["signature"],
                      next=next_step)
    else:
        result["next"] = next_step
    return result


def _commit_one(batch: dict[str, Any], ready_item: dict[str, Any]) -> tuple[str, bool]:
    idx = int(ready_item["idx"])
    row = next(item for item in batch["questions"] if int(item["idx"]) == idx)
    target = str(row["target_qid"])
    try:
        still = _provider_call("get_question", target)
    except WorkspaceError:
        still = None
    if still:
        return target, False
    document = copy.deepcopy(ready_item["doc"])
    document["id"] = target
    created = _provider_call("create_question", document)
    qid = str((created or {}).get("id") or target)
    return qid, True


def commit(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        request = schemas.Commit.model_validate(payload)
    except ValidationError as exc:
        raise WorkspaceError(_validation_message(exc)) from None
    try:
        batch = workspace.get_batch(request.batch_id)
    except workspace.WorkspaceError as exc:
        raise WorkspaceError(str(exc)) from None
    cat = catalog()
    with BankReader() as reader:
        state = _preflight(batch, cat, reader)
        ready = state["ready"]
        if ready:
            expected = str(state["signature"] or "")
            if not secrets.compare_digest(request.preview_token, expected):
                raise WorkspaceError("预检结果已变动，请重新运行 preview_import，未新增题目。")
        already_saved = len(state["saved"])
        created_count = 0
        recovered = 0
        errors: list[dict[str, Any]] = []
        for item in ready:
            try:
                qid, created = _commit_one(batch, item)
            except Exception as exc:  # noqa: BLE001 - 单题失败保留回执并如实报告
                errors.append({"number": int(item["idx"]) + 1,
                               "reason": str(exc).splitlines()[0][:300]})
                break
            workspace.record_receipt(batch["id"], int(item["idx"]), qid,
                                     str(item["payload_sha256"]))
            if created:
                created_count += 1
            else:
                recovered += 1
        workspace.clear_preview(batch["id"])
    if errors:
        raise WorkspaceError(
            "入库未全部完成：第 %d 题失败（%s）。已新增 %d 道并保留回执，请用 get_submission_status "
            "查询原批次，切勿新建批次重试。" % (errors[0]["number"], errors[0]["reason"], created_count))
    refreshed = workspace.get_batch(batch["id"])
    with BankReader() as fresh_reader:
        view = _status_view(refreshed, fresh_reader)
    blocked = state["blocked"]
    count = int(refreshed["count"])
    saved = len(refreshed["receipts"])
    if saved == count:
        status = "saved"
    elif blocked:
        status = "partial"
    else:
        status = "pending_review"
    return {
        "batch_id": refreshed["id"], "total": count, "already_saved": already_saved,
        "blocked": blocked, "web_saved_numbers": [],
        "ready_numbers": [item["idx"] + 1 for item in ready],
        "created_count": created_count, "recovered_count": recovered,
        "status": status, "saved": saved, "remaining": count - saved,
        "receipts": view["receipts"], "format_issues": view["format_issues"],
        "next": "正式入库已完成；如需核对，请用 get_questions 按回执 id 查询。"
        if status == "saved" else "部分题卡被拦截（见 blocked），其余已入库；修正后可重新提交新批次。",
    }


def status(batch_id: str) -> dict[str, Any]:
    try:
        batch = workspace.get_batch(str(batch_id or "").strip())
    except workspace.WorkspaceError as exc:
        raise WorkspaceError(str(exc)) from None
    try:
        with BankReader() as reader:
            return _status_view(batch, reader)
    except (FileNotFoundError, ReadError):
        return _status_view(batch, None)


__all__ = ["WorkspaceError", "catalog", "commit", "preview", "status", "submit"]
