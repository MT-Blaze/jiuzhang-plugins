"""MCP 工具与宿主路由共用的 Pydantic 入参模型（与参考项目工具 schema 对齐）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
工具名与关键参数名沿用参考项目 ``mathbank/mcp_tools.py`` / ``mcp_intake.py`` /
``mcp_papers.py`` / ``mcp_cart.py`` / ``mcp_corrections.py``；题号由整数改为
九章稳定 ``q_`` id，列表序号保留 ``seq_num`` 兼容；新增九章扩展参数
``options`` / ``choice_keys``。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

PAGE_LIMIT = 20
DETAIL_LIMIT = 10
TEXT_LIMIT = 256 * 1024
IMAGE_LIMIT = 4 * 1024 * 1024
INLINE_IMAGE_LIMIT = 8
MAX_SUBMISSION = 20
MAX_PDF_SUBMISSION = 20
MAX_PDF_PAGES_PER_READ = 0

Number = Annotated[int, Field(ge=1, le=2**63 - 1)]
Short = Annotated[str, Field(max_length=100)]
Qid = Annotated[str, Field(pattern=r"^q_[A-Za-z0-9_-]{8,64}$")]
Page = Annotated[int, Field(ge=1, le=10_000_000)]
Size = Annotated[int, Field(ge=1, le=PAGE_LIMIT)]
Token = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Group = Literal["type", "difficulty", "source", "compulsory", "chapter", "knowledge"]
ImageRole = Literal["content", "answer", "review"]
PaperType = Literal["quiz", "exam", "exam_19"]
ClientName = Literal[
    "workbuddy", "doubao", "antigravity", "codex", "claude_desktop", "claude_code", "other"]


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Location(Arguments):
    version_code: Short | None = Field(None, description="保留兼容；九章题库暂无教材版本概念，可省略")
    compulsory: Short = Field("", description="教材册名，按 taxonomy.textbook 快照精确匹配")
    chapter: Short = Field("", description="章名，按 taxonomy.chapter 快照精确匹配")
    knowledge: Short = Field("", description="教材小节，按 taxonomy.section 快照精确匹配，区别于考查知识点")


class Catalog(Location):
    query: str = Field("", max_length=200, description="知识点名称、编码或 #编码")
    offset: int = Field(0, ge=0, le=100_000_000)
    limit: Size = 10


class Keyword(Arguments):
    field: Literal["all", "content", "answer_markdown", "review", "source", "tags"] = "all"
    operator: Literal["include", "exclude"] = "include"
    keyword: str = Field(min_length=1, max_length=64)


class QuestionCriteria(Location):
    query: str = Field("", max_length=500, description="字面查询，包含题文、选项、答案解析、评析、标签、出处与分类快照")
    search_rules: list[Keyword] | None = Field(None, max_length=8, description="须满足所有包含条件，排除任一命中项")
    source: str = Field("", max_length=500, description="来源（卷名/主体/地区/年份等）包含的文字")
    qtype: Short = Field("", description="题型 value，先查 get_capabilities")
    difficulty: Short = Field("", description="难度 value（L1–L5），先查 get_capabilities")
    knowledge_query: str = Field("", max_length=200, description="考查知识点名称或编码，优先使用已查到的编码")
    knowledge_point_codes: list[Short] | None = Field(None, min_length=1, max_length=64)
    knowledge_point_mode: Literal["any", "all"] = "any"
    knowledge_point_role: Literal["main", "auxiliary", "all"] = Field(
        "all", description="九章无主/辅角色，任一关联即算；保留 main/auxiliary 兼容，按 all 处理")
    knowledge_point_status: Literal["all", "confirmed", "suggested"] = Field(
        "all", description="九章无标注状态；suggested 按无结果处理")
    unlabeled: bool = False
    has_answer: bool | None = None
    has_review: bool | None = None
    has_content_images: bool | None = Field(None, description="按题干是否带配图筛选；实际可读性用 get_questions 核对")
    since: str | None = Field(None, max_length=10, description="北京时间入库首日 YYYY-MM-DD，含当天")
    until: str | None = Field(None, max_length=10, description="北京时间入库末日 YYYY-MM-DD，含当天")


class PaperScope(Arguments):
    exclude_ids: list[Qid] | None = Field(None, min_length=1, max_length=100, description="排除指定题目")
    exclude_paper_ids: list[Short] | None = Field(
        None, min_length=1, max_length=20, description="排除这些组卷记录（pr_...）中的题目，用 search_papers 查 paper_id")
    used_in_papers: bool | None = Field(None, description="true 仅选已保存试卷用过的题，false 仅选未用过的题，省略不限")


class Filters(QuestionCriteria, PaperScope):
    exclude_related: bool = Field(False, description="保留兼容；九章无变式组字段，不生效")


class Search(Filters):
    page: Page = 1
    page_size: Size = 10
    sort: Literal["asc", "desc"] = "desc"
    compact: bool = Field(False, description="精简候选，保留题号、ID、来源、题干摘要及修订等信息")


class Statistics(Filters):
    group_by: list[Group] | None = Field(None, min_length=1, max_length=2, description="省略时仅统计总题数")
    page: Page = 1
    limit: Size = 10


class Sample(Filters):
    sample_size: Size = Field(description="在全部符合条件的记录中不放回抽取")
    seed: str | None = Field(None, min_length=1, max_length=128)
    compact: bool = Field(False, description="按 search_questions 的精简格式返回候选")


class Details(Arguments):
    ids: list[Qid] | None = Field(None, min_length=1, max_length=DETAIL_LIMIT, description="稳定 q_ ID")
    seq_nums: list[Number] | None = Field(None, min_length=1, max_length=DETAIL_LIMIT, description="列表序号，和 ids 二选一")
    version_code: Short | None = Field(None, description="保留兼容，可省略")
    profile: Literal["teaching", "evidence", "student"] = Field(
        "teaching", description="student 只取题干、题干图清单及基本信息")
    image_roles: list[ImageRole] | None = Field(
        None, min_length=1, max_length=3,
        description="可选，随详情返回指定用途的实际图片。student 仅允许 content，按 images 中的 image_number 对应图片")


class Single(Arguments):
    id: Qid | None = Field(None, description="稳定 q_ ID，和 seq_num 二选一")
    seq_num: Number | None = Field(None, description="按入库时间倒序的列表序号，可能随增删变化")


class Related(Single):
    page: Page = 1
    page_size: Size = 10
    version_code: Short | None = None


class Picture(Single):
    role: ImageRole = Field("content", description="题干或答案解析配图（review 在九章无独立图位）")
    index: int = Field(1, ge=1, le=100, description="该用途下的第几张图，从 1 开始")
    prefer_svg: bool = Field(False, description="保留兼容；九章配图按原图返回位图，SVG 不支持时自动回退")


class Material(Arguments):
    material_id: Token = Field(description="材料编号（九章 MCP 暂不支持材料上传）")
    page: int = Field(1, ge=1, le=500)
    page_count: int = Field(1, ge=1, le=12)
    figure: int | None = Field(None, ge=1, le=100)
    box: list[int] | None = Field(None, min_length=4, max_length=4)
    prefer_svg: bool = False


class Curriculum(Arguments):
    compulsory: Short = Field("", description="不填返回教材册与章节树；填入册名可看章节目录")


class Point(Arguments):
    code: str = Field(min_length=1, max_length=100)
    role: Literal["main", "auxiliary"] = Field("main", description="保留兼容；九章不区分主辅角色")


class Figure(Arguments):
    page: int = Field(1, ge=1, le=500)
    figure: int | None = Field(None, ge=1, le=100)
    box: list[int] | None = Field(None, min_length=4, max_length=4)


class ProposedOption(Arguments):
    key: str = Field(min_length=1, max_length=1, pattern=r"^[A-H]$")
    content: str = Field(min_length=1, max_length=5000)


class ProposedQuestion(Arguments):
    content: str = Field(min_length=1, max_length=50000, description="题干；选择题可含 choices 环境或改用 options")
    answer_markdown: str = Field("", max_length=50000, description="答案和解析，保留数学环境")
    review: str = Field("", max_length=8000, description="疑点、补解或改编说明，供教师核对")
    source: str = Field("", max_length=500, description="真实出处，未知留空")
    question_type: Short = Field("", description="用 get_capabilities 返回的题型 value，不确定留空")
    difficulty: Short | None = Field(None, description="难度 value（L1–L5），不确定可留空")
    category_compulsory: Short = Field("", description="可选：写入 taxonomy.textbook")
    category_chapter: Short = Field("", description="可选：写入 taxonomy.chapter")
    category_knowledge: Short = Field("", description="可选：写入 taxonomy.section")
    knowledge_points: list[Point] = Field(default_factory=list, max_length=16)
    figures: list[Figure] = Field(default_factory=list, max_length=10, description="九章 MCP 暂不支持材料配图，保持为空")
    options: list[ProposedOption] | None = Field(None, min_length=2, max_length=8,
                                                 description="九章扩展：选择题直接给选项数组，省略时解析 choices 环境")
    choice_keys: list[Short] | None = Field(None, min_length=1, max_length=8,
                                            description="九章扩展：选择题正确项，省略时从 answer_markdown 开头识别")


class Submission(Arguments):
    title: str = Field("助手来稿", min_length=1, max_length=120)
    material_id: Token | None = None
    version_code: Short | None = None
    questions: list[ProposedQuestion] = Field(min_length=1, max_length=MAX_SUBMISSION)


class Receipt(Arguments):
    batch_id: Token


class Preview(Arguments):
    batch_id: Token = Field(description="submit_questions 返回的待审批次编号")


class Commit(Preview):
    preview_token: str = Field(pattern=r"^[a-f0-9]{64}$", description="同一批次最近一次 preview_import 的预检码")


class SearchPapers(Arguments):
    query: str = Field("", max_length=200, description="标题或副标题包含的文字")
    paper_type: PaperType | None = None
    since: str | None = Field(None, max_length=10, description="保存首日 YYYY-MM-DD，含当天")
    until: str | None = Field(None, max_length=10, description="保存末日 YYYY-MM-DD，含当天")
    page: Page = 1
    page_size: Size = 10


class GetPaper(Arguments):
    paper_id: Short | None = Field(None, description="组卷记录 ID（pr_...），与 draft_id 二选一")
    draft_id: Token | None = Field(None, description="保留兼容；九章暂无助手暂存选题入口")
    page: Page = 1
    page_size: Size = 20


class Quota(QuestionCriteria):
    label: str = Field("", max_length=60, description="分组备注，不参与匹配")
    count: int = Field(ge=1, le=100, description="本组需要几道题")
    score: int = Field(5, ge=0, le=100, description="本组每题分值")


class PlanPaper(PaperScope):
    groups: list[Quota] = Field(min_length=1, max_length=20, description="每组写 count、score 及筛选条件，总计最多 100 题")
    avoid_related: bool = Field(True, description="保留兼容；九章无变式组字段，不排除相似题")
    seed: str | None = Field(None, min_length=1, max_length=128, description="相同库、条件下复现选题")


class PaperInput(Arguments):
    title: str = Field(min_length=1, max_length=80, description="试卷标题，使用普通文字")
    subtitle: str = Field("", max_length=120)
    ids: list[Qid] | None = Field(None, min_length=1, max_length=100, description="库内稳定 ID，和 seq_nums 二选一")
    seq_nums: list[Number] | None = Field(None, min_length=1, max_length=100)
    paper_type: PaperType = Field("quiz", description="小测、试卷、标准 19 题试卷")
    scores: list[int] | None = Field(None, max_length=100, description="按输入顺序的分值，默认每题 5 分")
    solution_space_lines: list[int] | None = Field(None, max_length=100)
    revision_sha256: list[Hash] | None = Field(None, max_length=100)
    selection_sha256: Hash | None = None
    show_secret: bool = False
    show_notice: bool = False


class ExportPaper(PaperInput):
    title: str | None = Field(None, min_length=1, max_length=80, description="直接选题时必填")
    draft_id: Token | None = None
    format: Literal["word", "pdf", "tex", "bundle"] = Field("tex", description="Word、PDF、TeX 源码 ZIP 或 PDF 与源码归档")
    edition: Literal["student", "teacher", "answers_only", "both"] = Field("student")


class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    content: str | None = Field(None, min_length=1, max_length=50000)
    answer_markdown: str | None = Field(None, max_length=50000)
    review: str | None = Field(None, max_length=8000)
    source: str | None = Field(None, max_length=500)
    tags: str | None = Field(None, max_length=1000)
    question_type: str | None = Field(None, min_length=1, max_length=100)
    difficulty: str | None = Field(None, min_length=1, max_length=100)


class Correction(Arguments):
    id: Qid = Field(description="get_questions 返回的原题稳定 ID")
    revision_sha256: Hash = Field(description="从同次 get_questions 原样复制的修订值")
    changes: Changes
    reason: str = Field(min_length=1, max_length=600)


class ProposeCorrections(Arguments):
    title: str = Field("原题校订", min_length=1, max_length=100)
    items: list[Correction] = Field(min_length=1, max_length=20)


class CorrectionStatus(Arguments):
    proposal_id: Token


class CartItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: Qid
    score: int = Field(ge=0, le=100)
    question_type: str = Field(min_length=1, max_length=100)
    content_sha256: Hash
    content_override: str | None = Field(None, min_length=1, max_length=20000)
    solution_space_lines: int | None = Field(None, ge=0, le=60)


class CartShare(Arguments):
    title: str = Field(min_length=1, max_length=200)
    subtitle: str = Field("", max_length=200)
    paper_type: PaperType
    items: list[CartItem] = Field(min_length=1, max_length=200)


class CartAction(Arguments):
    action: Literal["share", "list", "revoke"]
    cart: CartShare | None = None
    cart_id: Token | None = None


class CartRead(Arguments):
    cart_id: Token = Field(description="老师从网页复制的选题篮编号")
    page: Page = 1
    page_size: int = Field(5, ge=1, le=10)
    content_offset: int = Field(0, ge=0, le=20000)


class SetupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client: ClientName
    action: Literal["status", "check", "configure", "remove"]


__all__ = [name for name in dir() if not name.startswith("_")]
