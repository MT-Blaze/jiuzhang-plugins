"""九章 MCP 工具注册表与调度：读工具走只读库，写/预检走宿主 HTTP。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
工具名、说明与错误文案风格沿用参考项目 ``mathbank/mcp_tools.py``；题目身份改为
九章稳定 ``q_`` id，上下文注入可按测试传入 ``reader_factory``。工具里不打印
任何令牌、绝对路径或驱动异常原文。
"""

from __future__ import annotations

import json
import sqlite3
from functools import lru_cache
from typing import Any, Callable

from pydantic import ValidationError

from . import client, export, format as fmt, media, papers, paths, schemas
from .reader import BankReader, ReadError, brief_question

PAGE_LIMIT = schemas.PAGE_LIMIT
DETAIL_LIMIT = schemas.DETAIL_LIMIT
TEXT_LIMIT = schemas.TEXT_LIMIT
IMAGE_LIMIT = schemas.IMAGE_LIMIT
INLINE_IMAGE_LIMIT = schemas.INLINE_IMAGE_LIMIT

TOOLS: dict[str, tuple[Any, str]] = {
    "get_capabilities": (schemas.Arguments, "先查询本机题库的题量、题型、难度、模块与知识点可得性，确认九章口径。"),
    "search_knowledge_points": (schemas.Catalog, "查找知识点编码与名称。用返回的 code 按考查知识点筛题。"),
    "search_questions": (schemas.Search, "分页筛题，只返回候选摘要。向用户报告 #seq_num（列表序号）并优先用 q_ id 引用。"),
    "get_questions": (schemas.Details, "按 ids 或 seq_nums 取题文、选项、答案解析、来源与配图清单。student 仅取题干，evidence 另含扩展依据。image_roles 可一起看图，最多 8 幅共 4 MiB。"),
    "get_question_images": (schemas.Picture, "按题目、用途和序号读取一幅配图，默认取第一张题干图。不接受文件路径。"),
    "get_related_questions": (schemas.Related, "九章题库没有变式组关联字段；调用会明确报错，不做相似题推断。"),
    "get_statistics": (schemas.Statistics, "统计筛选出的全部题数，可按一到两个字段分组计数。"),
    "sample_questions": (schemas.Sample, "在所有命中题中随机抽取候选。相同题库和运行环境下用 seed 复现。"),
}

PAPER_TOOLS = {
    "search_papers": (schemas.SearchPapers, "按标题、类型或保存日期查九章组卷记录（paper-gen 正式试卷），最新在前。"),
    "get_paper": (schemas.GetPaper, "查看一份已保存组卷记录的题型、分值、卷内序号与题库摘要。draft_id 暂存选题在九章不可用。"),
    "plan_paper": (schemas.PlanPaper, "按多组考点、题型、难度和分值一次选题，返回缺口。只读。九章无关变式组字段，请自行核对同题。"),
    "stage_paper": (schemas.PaperInput, "九章组卷插件暂未提供「助手选题」暂存入口；调用会明确说明，不保存正式试卷。"),
}
CART_TOOLS = {
    "get_shared_cart": (schemas.CartRead, "九章暂无网页选题篮共享编号机制；调用会明确报错，不伪造复核能力。"),
}
CORRECTION_TOOLS = {
    "propose_corrections": (schemas.ProposeCorrections,
                            "九章暂无校订建议队列；调用会明确报错，不直接改库。请在录题工作台修改原题。"),
    "get_correction_status": (schemas.CorrectionStatus, "九章暂无校订建议队列；调用会明确报错。"),
}
INTAKE_TOOLS = {
    "get_import_catalog": (schemas.Curriculum, "查九章教材册目录、模块、题型与难度取值；知识点编码用 search_knowledge_points。"),
    "read_import_material": (schemas.Material, "九章 MCP 暂不支持材料上传编号；调用会明确报错，请直接粘贴题文。"),
    "submit_questions": (schemas.Submission,
                         "使用当前对话模型自行识别、拆题、解题、分类后，把 1 至 20 道题暂存到九章助手待审工作区（不写主库）。"
                         + fmt.FORMAT_GUIDE
                         + "检查 format_issues。正式入库请提供题型、难度、知识点编码，再运行 preview_import 和 commit_import。"),
    "get_submission_status": (schemas.Receipt, "按批次编号查询待审工作区已入库回执和仍待核对的数量。"),
}
EXPORT_TOOLS = {
    "export_paper": (schemas.ExportPaper,
                     "把选定题目交给九章组卷排版插件导出 TeX/Word/PDF/全套归档，产物落在本地 mcp_exports 目录。"
                     "仅在用户要求时提供答案。不保存试卷记录。"),
}
COMMIT_TOOLS = {
    "preview_import": (schemas.Preview,
                       "检查选项、填空、契约分类及库内和批内重复。blocked 按批内题号说明原因，只有通过项才会生成预检码。需运行九章。"),
    "commit_import": (schemas.Commit,
                      "只在用户明确要求入库时调用。使用预检码在正式题库新增通过检查的题，跳过待核对项。重试复用原批次，禁止绕过查重。"),
}


def tools_for() -> dict[str, tuple[Any, str]]:
    return {**TOOLS, **PAPER_TOOLS, **CART_TOOLS, **CORRECTION_TOOLS,
            **INTAKE_TOOLS, **EXPORT_TOOLS, **COMMIT_TOOLS}


@lru_cache(maxsize=32)
def _input_schema(model: Any) -> dict[str, Any]:
    def compact(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: compact(item) for key, item in value.items()
                    if not (key == "title" and isinstance(item, str))}
        if isinstance(value, list):
            return [compact(item) for item in value]
        return value
    return compact(model.model_json_schema())


def list_tools() -> list[dict[str, Any]]:
    writable = ("submit_questions", "commit_import", "export_paper", "stage_paper", "propose_corrections")
    return [
        {"name": name, "description": description, "inputSchema": _input_schema(model),
         "annotations": {"readOnlyHint": name not in writable,
                         "destructiveHint": False,
                         "idempotentHint": name != "export_paper",
                         "openWorldHint": False}}
        for name, (model, description) in tools_for().items()
    ]


def _filters(args: Any) -> dict[str, Any]:
    dumped = args.model_dump()
    keys = ("query", "search_rules", "source", "qtype", "difficulty", "knowledge_query",
            "knowledge_point_codes", "knowledge_point_mode", "knowledge_point_role",
            "knowledge_point_status", "unlabeled", "has_answer", "has_review",
            "has_content_images", "since", "until", "exclude_ids", "exclude_paper_ids",
            "used_in_papers", "exclude_related", "compulsory", "chapter", "knowledge")
    return {key: dumped[key] for key in keys if key in dumped}


def _capabilities(reader: BankReader) -> dict[str, Any]:
    data = reader.capabilities()
    records = papers.paper_records(reader.workspace_storage_dir)
    data.update(
        read_only=False, query_read_only=True, supports_question_creation=True,
        supports_export=True, supports_cart_review=False, supports_correction_proposals=False,
        supports_paper_drafts=False, supports_material_upload=False,
        correction_approval="九章暂无校订建议队列；请在录题工作台修改原题。",
        max_submission_size=schemas.MAX_SUBMISSION,
        max_pdf_submission_size=schemas.MAX_PDF_SUBMISSION,
        max_pdf_pages_per_read=schemas.MAX_PDF_PAGES_PER_READ,
        max_export_size=100, max_image_bytes=IMAGE_LIMIT, max_text_bytes=TEXT_LIMIT,
        max_inline_images=INLINE_IMAGE_LIMIT, supports_paper_planning=True,
        saved_papers_available=bool(records),
        detail_profiles=["teaching", "evidence", "student"],
        model_usage="识图、拆题、解题与分类由当前助手完成，题库 MCP 不调用模型 API。",
    )
    return data


def _details(reader: BankReader, args: schemas.Details, cancelled: Callable[[], bool]
             ) -> tuple[dict[str, Any], list[dict[str, str]]]:
    if (args.ids is None) == (args.seq_nums is None):
        raise ReadError("请提供 ids 或 seq_nums 中的一项")
    student = args.profile == "student"
    if student and args.image_roles and args.image_roles != ["content"]:
        raise ReadError("student 只支持题干图 content")
    if args.image_roles and len(set(args.image_roles)) != len(args.image_roles):
        raise ReadError("image_roles 不能重复")
    if student:
        data = reader.get_questions(ids=args.ids, seq_nums=args.seq_nums, profile="student")
    else:
        data = reader.get_questions(ids=args.ids, seq_nums=args.seq_nums, profile=args.profile)
    images: list[dict[str, str]] = []
    if args.image_roles:
        images = media.inline_images(reader, data, list(args.image_roles), cancelled)
    return data, images


def _plan(reader: BankReader, args: schemas.PlanPaper) -> dict[str, Any]:
    dumped = args.model_dump()
    groups = dumped.pop("groups")
    avoid_related = bool(dumped.pop("avoid_related", True))
    seed = dumped.pop("seed", None)
    scope_keys = tuple(schemas.PaperScope.model_fields)
    scope = {key: dumped[key] for key in scope_keys if key in dumped}
    return papers.plan_paper(reader, groups=groups, paper_scope=scope,
                             avoid_related=avoid_related, seed=seed)


def _unsupported(name: str, args: Any) -> str | None:
    if name == "get_related_questions":
        return "九章题库没有变式组关联字段，暂不支持查询同组变式题，也不做相似题推断。"
    if name == "stage_paper":
        return "九章组卷插件暂未提供「助手选题」暂存入口；请用 plan_paper 取得 ids 后在九章组卷页入篮。"
    if name == "get_shared_cart":
        return "九章暂无网页选题篮共享编号机制；请在组卷页直接筛选，或用 search_questions/get_questions 核对题目。"
    if name == "propose_corrections":
        return "九章 MCP 暂不提供校订建议队列；请在录题工作台修改原题，MCP 不会直接改库。"
    if name == "get_correction_status":
        return "九章 MCP 暂不提供校订建议队列。"
    if name == "read_import_material":
        return "九章 MCP 暂不支持材料上传与按页取材；请直接把题文粘贴到 submit_questions。"
    if name == "get_paper" and getattr(args, "draft_id", None):
        return "九章暂无助手暂存选题（draft_id）；请用 search_papers 查正式组卷记录。"
    return None


def _dispatch(name: str, args: Any, reader_factory: Callable[..., BankReader],
              cancelled: Callable[[], bool]) -> tuple[Any, Any]:
    if name == "submit_questions":
        return client.submit(args.model_dump()), None
    if name == "get_submission_status":
        return client.status(args.batch_id), None
    if name == "preview_import":
        return client.preview(args.batch_id), None
    if name == "commit_import":
        return client.commit(args.batch_id, args.preview_token), None
    unsupported = _unsupported(name, args)
    if unsupported:
        raise ReadError(unsupported)
    with reader_factory() as reader:
        if name == "get_capabilities":
            return _capabilities(reader), None
        if name == "search_knowledge_points":
            return reader.knowledge_points(
                args.query, offset=args.offset, limit=args.limit,
                compulsory=args.compulsory, chapter=args.chapter, knowledge=args.knowledge,
                version_code=args.version_code), None
        if name == "search_questions":
            dumped = args.model_dump()
            page, page_size = dumped.pop("page"), dumped.pop("page_size")
            sort, compact = dumped.pop("sort"), dumped.pop("compact")
            return reader.search(page=page, page_size=page_size, sort=sort,
                                 compact=compact, **_filters(args)), None
        if name == "get_questions":
            return _details(reader, args, cancelled)
        if name == "get_question_images":
            return media.picture(reader, args)
        if name == "get_statistics":
            return reader.summarize(group_by=args.group_by, page=args.page, limit=args.limit,
                                    **_filters(args)), None
        if name == "sample_questions":
            return reader.sample(sample_size=args.sample_size, seed=args.seed,
                                 compact=args.compact, **_filters(args)), None
        if name == "search_papers":
            return papers.search_papers(
                query=args.query, paper_type=args.paper_type, since=args.since,
                until=args.until, page=args.page, page_size=args.page_size,
                storage_dir=reader.workspace_storage_dir), None
        if name == "get_paper":
            return papers.get_paper(
                reader, paper_id=args.paper_id or "", page=args.page,
                page_size=args.page_size, storage_dir=reader.workspace_storage_dir), None
        if name == "plan_paper":
            return _plan(reader, args), None
        if name == "get_import_catalog":
            return reader.import_catalog(args.compulsory), None
        if name == "export_paper":
            return export.export_paper(reader, args, cancelled=cancelled), None
    raise ReadError("没有此工具，请重新获取工具列表")


def _error(message: str) -> dict[str, Any]:
    return {"isError": True, "content": [{"type": "text", "text": message}]}


def call_tool(name: str, arguments: Any, *, reader_factory: Callable[..., BankReader] = BankReader,
              cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    tools = tools_for()
    if name not in tools:
        return _error("没有此工具，请重新获取工具列表")
    try:
        args = tools[name][0].model_validate(arguments if arguments is not None else {})
        data, image = _dispatch(name, args, reader_factory, cancelled)
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(text.encode("utf-8")) > TEXT_LIMIT:
            return _error("结果过长，请缩小筛选范围、减少每页数量或分批读取详情")
        content: list[dict[str, Any]] = [{"type": "text", "text": text}]
        if isinstance(image, list):
            content.extend(image)
        elif image:
            content.append(image)
        return {"structuredContent": data, "content": content, "isError": False}
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        fields = {str(e["loc"][0]) for e in errors if e.get("loc") and e["loc"][0] in tools[name][0].model_fields}
        return _error("请按工具说明检查参数" + ("（" + "、".join(sorted(fields)) + "）" if fields else ""))
    except FileNotFoundError:
        return _error("未找到题库或配图，请检查题库目录并先启动一次题库引擎")
    except (OSError, sqlite3.Error, UnicodeError, OverflowError, RecursionError):
        return _error("题库或配图暂不可读，请检查资料盘或缩小查询范围后重试")
    except (ValueError, ReadError) as exc:
        return _error(str(exc))


__all__ = ["DETAIL_LIMIT", "IMAGE_LIMIT", "INLINE_IMAGE_LIMIT", "PAGE_LIMIT", "TEXT_LIMIT",
           "TOOLS", "call_tool", "list_tools", "tools_for"]
