"""题库引擎 v2 的 Dataclass 对象映射：表行 → Python 对象，跨表拼装在应用层完成。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Subject:
    id: int
    name: str
    code: str
    sort_order: int


@dataclass(frozen=True)
class Grade:
    id: int
    name: str
    code: str
    sort_order: int
    stage: str | None


@dataclass(frozen=True)
class QuestionType:
    id: int
    name: str
    code: str
    sort_order: int


@dataclass(frozen=True)
class Difficulty:
    id: int
    name: str
    code: str
    sort_order: int
    level: int
    description: str | None
    ai_prompt: str | None = None


@dataclass(frozen=True)
class Quality:
    id: int
    name: str
    code: str
    sort_order: int


@dataclass(frozen=True)
class ExamType:
    id: int
    name: str
    code: str
    sort_order: int


@dataclass(frozen=True)
class ExamLevel:
    id: int
    name: str
    code: str
    sort_order: int


@dataclass(frozen=True)
class ExamOrg:
    id: int
    name: str
    org_type: str
    school_id: int | None


@dataclass(frozen=True)
class SubjectThought:
    id: int
    name: str
    code: str
    sort_order: int
    subject_id: int
    stage: str


@dataclass(frozen=True)
class SolutionMethod:
    id: int
    name: str
    code: str
    sort_order: int
    subject_id: int
    stage: str


@dataclass(frozen=True)
class CoreCompetency:
    id: int
    name: str
    code: str
    sort_order: int
    subject_id: int
    stage: str


@dataclass(frozen=True)
class Dictionaries:
    subjects: tuple[Subject, ...]
    grades: tuple[Grade, ...]
    question_types: tuple[QuestionType, ...]
    difficulties: tuple[Difficulty, ...]
    qualities: tuple[Quality, ...]
    exam_types: tuple[ExamType, ...] = ()
    exam_levels: tuple[ExamLevel, ...] = ()
    exam_orgs: tuple[ExamOrg, ...] = ()


@dataclass(frozen=True)
class NewOption:
    label: str
    content: str
    is_correct: bool = False


@dataclass(frozen=True)
class NewImage:
    belongs_to: str
    path: str
    alt: str | None = None
    sort_order: int = 0
    option_label: str | None = None
    tikz_code: str | None = None


@dataclass(frozen=True)
class NewSolution:
    content: str
    title: str | None = None
    is_primary: bool = False
    sort_order: int = 0


@dataclass(frozen=True)
class NewSupplement:
    namespace: str
    field_key: str
    field_value: str
    sort_order: int = 0


@dataclass(frozen=True)
class NewExam:
    year: int
    subject_id: int
    grade_id: int
    exam_type: str
    exam_level: str | None = None
    exam_org: str | None = None
    exam_org_type: str | None = None
    region_id: int | None = None
    month: int | None = None
    mock_round: int | None = None
    semester: str | None = None
    question_no: str | None = None
    school_ids: tuple[int, ...] = ()
    file_sha256: str | None = None
    file_name: str | None = None
    file_size: int | None = None
    imported_at: str | None = None
    source_batch_id: str | None = None


@dataclass(frozen=True)
class NewQuestion:
    """录入表单校验后的落库对象：所有外键都已解析成整数 id。"""

    stem: str
    subject_id: int
    question_type_id: int
    difficulty_id: int
    quality_id: int
    options: tuple[NewOption, ...] = ()
    answer: str = ""
    solution: str = ""
    solutions: tuple[NewSolution, ...] = ()
    remark: str = ""
    supplements: tuple[NewSupplement, ...] = ()
    images: tuple[NewImage, ...] = ()
    knowledge_point_ids: tuple[int, ...] = ()
    exam: NewExam | None = None


@dataclass(frozen=True)
class CreatedQuestion:
    id: str
    created: bool = True


@dataclass(frozen=True)
class KnowledgePoint:
    id: int
    name: str
    code: str
    sort_order: int
    subject_id: int
    parent_id: int | None
    question_count: int = 0
    # v24：拼音两列在建点 / 改名时落库，读侧直接搬字段（旧行缺列时为 None）。
    initials: str | None = None
    pinyin: str | None = None


@dataclass(frozen=True)
class KnowledgeNode:
    point: KnowledgePoint
    children: tuple["KnowledgeNode", ...] = ()


@dataclass(frozen=True)
class TextbookVersion:
    """教材版本（人教A版/统编版…）：与册次解耦的独立维度。"""

    id: int
    name: str
    code: str
    sort_order: int
    publisher: str | None
    subject_id: int
    stages: tuple[str, ...] = ()


@dataclass(frozen=True)
class Textbook:
    id: int
    name: str
    code: str
    sort_order: int
    publisher: str | None
    subject_id: int
    grade_id: int | None
    version_id: int | None = None
    volume_name: str | None = None


@dataclass(frozen=True)
class Chapter:
    id: int
    name: str
    code: str
    sort_order: int
    textbook_id: int
    parent_id: int | None


@dataclass(frozen=True)
class ChapterNode:
    chapter: Chapter
    children: tuple["ChapterNode", ...] = ()


@dataclass(frozen=True)
class TextbookTree:
    """章节树顶层节点：一册教材 → 章 → 节。"""

    textbook: Textbook
    chapters: tuple[ChapterNode, ...] = ()


@dataclass(frozen=True)
class LinkedKnowledgePoint:
    """桥表视角的知识点：sort_order 是关联行上的顺序，不是知识点字典自身的。"""

    id: int
    name: str
    code: str
    subject_id: int
    parent_id: int | None
    sort_order: int


@dataclass(frozen=True)
class Region:
    id: int
    name: str
    code: str
    level: int
    parent_id: int | None
    sort_order: int
    # v23：拼音落库，读侧直接取列；旧行是 NULL 时由 dict_pinyin 回退现算并记 warning。
    initials: str | None = None
    pinyin: str | None = None


@dataclass(frozen=True)
class Module:
    """学科模块：v18 新增的平级维度，一个模块下挂多条题干。"""

    id: int
    code: str
    name: str
    sort_order: int
    subject_id: int


@dataclass(frozen=True)
class ModuleStat:
    """模块 + 已挂知识点数：模块树的徽标数字，跨表计数在应用层拼。"""

    id: int
    code: str
    name: str
    sort_order: int
    subject_id: int
    point_count: int = 0


@dataclass(frozen=True)
class School:
    id: int
    name: str
    short_name: str
    code: str
    region: str | None
    region_id: int | None
    textbook_id: int | None
    # v23：全称与简称各一份拼音，建校 / 改名时落库，读侧直接取列。
    initials: str | None = None
    pinyin: str | None = None
    short_initials: str | None = None
    short_pinyin: str | None = None


@dataclass(frozen=True)
class ReferenceHit:
    table: str
    label: str
    column: str
    count: int


@dataclass(frozen=True)
class ImportReport:
    inserted: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Stem:
    """题干（两层模型的上层）：正文/题型格式/模块/来源卷都挂在题干上。"""

    id: str
    subject_id: int
    stem: str
    format_id: int
    module_id: int | None
    raw_id: str | None
    deleted_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class QuestionUsage:
    """讲义/组卷引用明细：一次引用一行，questions.usage_count 由触发器维护。"""

    id: int
    question_id: str
    doc_kind: str
    doc_id: str
    section: str | None
    position: int
    created_at: str


@dataclass(frozen=True)
class QuestionOption:
    id: int
    label: str
    content: str
    is_correct: bool


@dataclass(frozen=True)
class QuestionAnswer:
    content: str
    is_primary: bool
    sort_order: int


@dataclass(frozen=True)
class QuestionSolution:
    content: str
    is_primary: bool
    sort_order: int
    title: str | None = None


@dataclass(frozen=True)
class QuestionImage:
    belongs_to: str
    path: str
    alt: str | None
    sort_order: int
    option_id: int | None
    tikz_code: str | None = None


@dataclass(frozen=True)
class QuestionSupplement:
    namespace: str
    field_key: str
    field_value: str
    sort_order: int


@dataclass(frozen=True)
class QuestionExam:
    id: int
    year: int
    month: int | None
    subject_id: int
    grade_id: int
    exam_type: str
    exam_level: str | None
    exam_org_id: int | None
    exam_org_name: str | None
    region_id: int | None
    mock_round: int | None
    semester: str | None
    display_name: str
    question_no: str | None
    school_ids: tuple[int, ...] = ()
    school_names: tuple[str, ...] = ()
    file_sha256: str | None = None
    file_name: str | None = None
    file_size: int | None = None
    imported_at: str | None = None


@dataclass(frozen=True)
class QuestionSummary:
    id: str
    stem: str
    subject_id: int
    question_type: str
    difficulty: str
    quality: str
    deleted_at: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class QuestionRecord:
    id: str
    stem: str
    subject_id: int
    question_type: str
    difficulty: str
    quality: str
    deleted_at: str | None
    created_at: str
    updated_at: str
    options: tuple[QuestionOption, ...] = ()
    answers: tuple[QuestionAnswer, ...] = ()
    solutions: tuple[QuestionSolution, ...] = ()
    remarks: tuple[str, ...] = ()
    supplements: tuple[QuestionSupplement, ...] = ()
    images: tuple[QuestionImage, ...] = ()
    exams: tuple[QuestionExam, ...] = ()
    knowledge_points: tuple[KnowledgePoint, ...] = ()
    stem_id: str = ""
    ordinal: int = 1
    prompt: str = ""
    usage_count: int = 0


@dataclass(frozen=True)
class QuestionPage:
    items: tuple[QuestionSummary, ...]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class BuildReport:
    db_path: str
    created: bool
    counts: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class EngineStatus:
    db_path: str
    schema_version: int
    integrity: str
    foreign_key_violations: int
    table_count: int
    counts: dict[str, int] = field(default_factory=dict)
    integrity_checked: bool = False
