"""v18 迁移用到的全部 DDL 与列校验清单。

v19 删除 exams.volume_code 后，这里直接按 v19 的 exams 形状建表：v17 库一步升到 v19 时
不再「先补列再删列」，避免多一次无意义的整表重建。

单独成文件是为了守住 500 行红线；这里只放字面量，不放任何流程逻辑。
"""

from __future__ import annotations

SAVEPOINT = "migrate_v18"
VERSION = 18
BACKUP_SUFFIX = ".pre-v18.bak"
TEMP_PREFIX = "v18_"

DIM_MODULES_DDL = """
CREATE TABLE dim_modules (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL,
    code       TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    subject_id INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    UNIQUE (subject_id, name)
)
"""

EXAMS_DDL = """
CREATE TABLE exams (
    id            INTEGER PRIMARY KEY,
    name          TEXT,
    year          INTEGER NOT NULL CHECK (year BETWEEN 1900 AND 2100),
    region_id     INTEGER REFERENCES dim_regions(id) ON DELETE RESTRICT,
    exam_org_id   INTEGER REFERENCES dict_exam_orgs(id) ON DELETE RESTRICT,
    exam_level_id INTEGER REFERENCES dict_exam_levels(id) ON DELETE RESTRICT,
    month         INTEGER CHECK (month IS NULL OR month BETWEEN 1 AND 12),
    exam_type_id  INTEGER NOT NULL REFERENCES dict_exam_types(id) ON DELETE RESTRICT,
    mock_round    INTEGER CHECK (mock_round IS NULL OR mock_round BETWEEN 1 AND 10),
    grade_id      INTEGER NOT NULL REFERENCES dict_grades(id) ON DELETE RESTRICT,
    semester      TEXT CHECK (semester IS NULL OR semester IN ('上学期', '下学期')),
    subject_id    INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    file_sha256   TEXT,
    file_name     TEXT,
    file_size     INTEGER,
    imported_at   TEXT
)
"""

EXAM_SCHOOL_MAP_DDL = """
CREATE TABLE exam_school_map (
    exam_id   INTEGER NOT NULL REFERENCES exams(id) ON DELETE RESTRICT,
    school_id INTEGER NOT NULL REFERENCES dim_schools(id) ON DELETE RESTRICT,
    PRIMARY KEY (exam_id, school_id)
) WITHOUT ROWID
"""

STEMS_DDL = """
CREATE TABLE stems (
    id             TEXT PRIMARY KEY
                   CHECK (length(id) > 2 AND substr(id, 1, 2) = 's_'),
    subject_id     INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    stem           TEXT NOT NULL,
    format_id      INTEGER NOT NULL
                   REFERENCES dict_question_types(id) ON DELETE RESTRICT,
    module_id      INTEGER REFERENCES dim_modules(id) ON DELETE RESTRICT,
    raw_id         TEXT REFERENCES raw_questions(id) ON DELETE RESTRICT,
    deleted_at     TEXT DEFAULT NULL,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    status         TEXT NOT NULL DEFAULT 'published'
                   CHECK (status IN ('draft', 'published', 'archived')),
    revision       INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    author         TEXT,
    schema_version TEXT
)
"""

STEM_OPTIONS_DDL = """
CREATE TABLE stem_options (
    id           INTEGER PRIMARY KEY,
    stem_id      TEXT NOT NULL REFERENCES stems(id) ON DELETE CASCADE,
    option_label TEXT NOT NULL,
    content      TEXT NOT NULL,
    is_correct   INTEGER NOT NULL DEFAULT 0 CHECK (is_correct IN (0, 1)),
    sort_order   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (stem_id, option_label),
    UNIQUE (stem_id, id)
)
"""

STEM_EXAMS_DDL = """
CREATE TABLE stem_exams (
    stem_id     TEXT NOT NULL REFERENCES stems(id) ON DELETE CASCADE,
    exam_id     INTEGER NOT NULL REFERENCES exams(id) ON DELETE RESTRICT,
    question_no TEXT,
    PRIMARY KEY (stem_id, exam_id)
) WITHOUT ROWID
"""

QUESTIONS_DDL = """
CREATE TABLE questions (
    id             TEXT PRIMARY KEY
                   CHECK (length(id) > 2 AND substr(id, 1, 2) = 'q_'),
    stem_id        TEXT NOT NULL REFERENCES stems(id) ON DELETE CASCADE,
    ordinal        INTEGER NOT NULL DEFAULT 1 CHECK (ordinal BETWEEN 1 AND 99),
    prompt         TEXT NOT NULL DEFAULT '',
    difficulty_id  INTEGER NOT NULL
                   REFERENCES dict_difficulties(id) ON DELETE RESTRICT,
    quality_id     INTEGER NOT NULL
                   REFERENCES dict_question_qualities(id) ON DELETE RESTRICT,
    usage_count    INTEGER NOT NULL DEFAULT 0 CHECK (usage_count >= 0),
    deleted_at     TEXT DEFAULT NULL,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    status         TEXT NOT NULL DEFAULT 'published'
                   CHECK (status IN ('draft', 'published', 'archived')),
    revision       INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    author         TEXT,
    schema_version TEXT,
    UNIQUE (stem_id, ordinal)
)
"""

QUESTION_ANSWERS_DDL = """
CREATE TABLE question_answers (
    id             INTEGER PRIMARY KEY,
    question_id    TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    answer_kind    TEXT NOT NULL DEFAULT 'text'
                   CHECK (answer_kind IN ('choice', 'text', 'expression', 'proof')),
    answer_content TEXT NOT NULL,
    is_primary     INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
    sort_order     INTEGER NOT NULL DEFAULT 0,
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
)
"""

QUESTION_SOLUTIONS_DDL = """
CREATE TABLE question_solutions (
    id          INTEGER PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    content     TEXT NOT NULL,
    is_primary  INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
)
"""

QUESTION_REMARKS_DDL = """
CREATE TABLE question_remarks (
    question_id TEXT PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    remark      TEXT NOT NULL
)
"""

QUESTION_SUPPLEMENTS_DDL = """
CREATE TABLE question_supplements (
    id          INTEGER PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    namespace   TEXT NOT NULL,
    field_key   TEXT NOT NULL,
    field_value TEXT NOT NULL,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (question_id, namespace, field_key)
)
"""

QUESTION_IMAGES_DDL = """
CREATE TABLE question_images (
    id          INTEGER PRIMARY KEY,
    stem_id     TEXT REFERENCES stems(id) ON DELETE CASCADE,
    question_id TEXT REFERENCES questions(id) ON DELETE CASCADE,
    belongs_to  TEXT NOT NULL
                CHECK (belongs_to IN ('stem', 'option', 'answer', 'solution')),
    option_id   INTEGER,
    path        TEXT NOT NULL,
    tikz_code   TEXT,
    alt         TEXT,
    sort_order  INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (
        (belongs_to IN ('stem', 'option')
            AND stem_id IS NOT NULL AND question_id IS NULL)
        OR (belongs_to IN ('answer', 'solution')
            AND question_id IS NOT NULL AND stem_id IS NULL)
    ),
    CHECK ((belongs_to = 'option') = (option_id IS NOT NULL)),
    FOREIGN KEY (stem_id, option_id)
        REFERENCES stem_options (stem_id, id) ON DELETE CASCADE
)
"""

QUESTION_KNOWLEDGE_MAP_DDL = """
CREATE TABLE question_knowledge_map (
    question_id        TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    knowledge_point_id INTEGER NOT NULL
                       REFERENCES dim_knowledge_points(id) ON DELETE RESTRICT,
    PRIMARY KEY (question_id, knowledge_point_id)
) WITHOUT ROWID
"""

QUESTION_USAGE_DDL = """
CREATE TABLE question_usage (
    id          INTEGER PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    doc_kind    TEXT NOT NULL CHECK (doc_kind IN ('handout', 'paper')),
    doc_id      TEXT NOT NULL,
    section     TEXT,
    position    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
)
"""

QUESTION_TAG_STATES_DDL = """
CREATE TABLE question_tag_states (
    question_id      TEXT PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    state            TEXT NOT NULL DEFAULT 'imported'
                     CHECK (state IN ('imported', 'mapped', 'graded', 'reviewed', 'usable')),
    state_updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
)
"""

# 旧题目模块（v17 形状）——v18 全部删除后按新定义重建
LEGACY_QUESTION_TABLES: tuple[str, ...] = (
    "question_images",
    "question_answers",
    "question_solutions",
    "question_remarks",
    "question_supplements",
    "question_knowledge_map",
    "question_exams",
    "question_options",
    "question_statistics",
    "questions",
)

# 需要搬数据并改名的新表：新名 → (旧名, DDL)
REBUILT_QUESTION_TABLES: tuple[tuple[str, str, str], ...] = (
    ("questions", "questions", QUESTIONS_DDL),
    ("question_answers", "question_answers", QUESTION_ANSWERS_DDL),
    ("question_solutions", "question_solutions", QUESTION_SOLUTIONS_DDL),
    ("question_remarks", "question_remarks", QUESTION_REMARKS_DDL),
    ("question_supplements", "question_supplements", QUESTION_SUPPLEMENTS_DDL),
    ("question_images", "question_images", QUESTION_IMAGES_DDL),
    ("question_knowledge_map", "question_knowledge_map", QUESTION_KNOWLEDGE_MAP_DDL),
)

NEW_TABLES: tuple[tuple[str, str], ...] = (
    ("dim_modules", DIM_MODULES_DDL),
    ("stems", STEMS_DDL),
    ("stem_options", STEM_OPTIONS_DDL),
    ("stem_exams", STEM_EXAMS_DDL),
    ("question_usage", QUESTION_USAGE_DDL),
    ("question_tag_states", QUESTION_TAG_STATES_DDL),
)

CREATE_INDEX_SQL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS ix_dim_modules_subject ON dim_modules (subject_id)",
    "CREATE INDEX IF NOT EXISTS ix_stems_subject ON stems (subject_id)",
    "CREATE INDEX IF NOT EXISTS ix_stems_format ON stems (format_id)",
    "CREATE INDEX IF NOT EXISTS ix_stems_module ON stems (module_id)",
    "CREATE INDEX IF NOT EXISTS ix_stems_deleted ON stems (deleted_at)",
    "CREATE INDEX IF NOT EXISTS ix_stem_options_stem ON stem_options (stem_id)",
    "CREATE INDEX IF NOT EXISTS ix_stem_exams_exam ON stem_exams (exam_id)",
    "CREATE INDEX IF NOT EXISTS ix_questions_stem ON questions (stem_id)",
    "CREATE INDEX IF NOT EXISTS ix_questions_difficulty "
    "ON questions (difficulty_id)",
    "CREATE INDEX IF NOT EXISTS ix_questions_quality ON questions (quality_id)",
    "CREATE INDEX IF NOT EXISTS ix_questions_deleted ON questions (deleted_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_question_answers_primary "
    "ON question_answers (question_id) WHERE is_primary = 1",
    "CREATE INDEX IF NOT EXISTS ix_question_answers_question "
    "ON question_answers (question_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_question_solutions_primary "
    "ON question_solutions (question_id) WHERE is_primary = 1",
    "CREATE INDEX IF NOT EXISTS ix_question_solutions_question "
    "ON question_solutions (question_id)",
    "CREATE INDEX IF NOT EXISTS ix_question_supplements_question "
    "ON question_supplements (question_id)",
    "CREATE INDEX IF NOT EXISTS ix_question_images_stem "
    "ON question_images (stem_id)",
    "CREATE INDEX IF NOT EXISTS ix_question_images_question "
    "ON question_images (question_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_question_usage_slot "
    "ON question_usage (doc_kind, doc_id, position)",
    "CREATE INDEX IF NOT EXISTS ix_question_usage_question "
    "ON question_usage (question_id)",
    "CREATE INDEX IF NOT EXISTS ix_question_tag_states_state "
    "ON question_tag_states (state)",
    "CREATE INDEX IF NOT EXISTS ix_question_knowledge_map_knowledge_point "
    "ON question_knowledge_map (knowledge_point_id)",
    "CREATE INDEX IF NOT EXISTS ix_exams_lookup "
    "ON exams (year, month, subject_id, grade_id, exam_type_id)",
    "CREATE INDEX IF NOT EXISTS ix_exams_org ON exams (exam_org_id)",
    "CREATE INDEX IF NOT EXISTS ix_exams_level ON exams (exam_level_id)",
    "CREATE INDEX IF NOT EXISTS ix_exams_file_sha256 ON exams (file_sha256)",
    "CREATE INDEX IF NOT EXISTS ix_exam_school_map_school "
    "ON exam_school_map (school_id)",
)

STEMS_FTS_DDL = """
CREATE VIRTUAL TABLE IF NOT EXISTS stems_fts USING fts5(
    stem,
    content = 'stems',
    content_rowid = 'rowid',
    tokenize = 'unicode61'
)
"""

TRIGGER_SQL: tuple[str, ...] = (
    "CREATE TRIGGER IF NOT EXISTS trg_stems_fts_insert "
    "AFTER INSERT ON stems BEGIN "
    "INSERT INTO stems_fts (rowid, stem) VALUES (new.rowid, new.stem); END",
    "CREATE TRIGGER IF NOT EXISTS trg_stems_fts_delete "
    "AFTER DELETE ON stems BEGIN "
    "INSERT INTO stems_fts (stems_fts, rowid, stem) "
    "VALUES ('delete', old.rowid, old.stem); END",
    "CREATE TRIGGER IF NOT EXISTS trg_stems_fts_update "
    "AFTER UPDATE OF stem ON stems BEGIN "
    "INSERT INTO stems_fts (stems_fts, rowid, stem) "
    "VALUES ('delete', old.rowid, old.stem); "
    "INSERT INTO stems_fts (rowid, stem) VALUES (new.rowid, new.stem); END",
    "CREATE TRIGGER IF NOT EXISTS trg_question_usage_insert "
    "AFTER INSERT ON question_usage BEGIN "
    "UPDATE questions SET usage_count = usage_count + 1 "
    "WHERE id = new.question_id; END",
    "CREATE TRIGGER IF NOT EXISTS trg_question_usage_delete "
    "AFTER DELETE ON question_usage BEGIN "
    "UPDATE questions SET usage_count = usage_count - 1 "
    "WHERE id = old.question_id; END",
    "CREATE TRIGGER IF NOT EXISTS trg_questions_tag_state_init "
    "AFTER INSERT ON questions BEGIN "
    "INSERT INTO question_tag_states (question_id, state) "
    "VALUES (new.id, 'imported'); END",
)

EXPECTED_COLUMNS: dict[str, set[str]] = {
    "dim_modules": {"id", "name", "code", "sort_order", "subject_id"},
    "exams": {
        "id", "name", "year", "region_id", "exam_org_id", "exam_level_id",
        "month", "exam_type_id", "mock_round", "grade_id", "semester",
        "subject_id", "file_sha256", "file_name", "file_size", "imported_at",
    },
    "stems": {
        "id", "subject_id", "stem", "format_id", "module_id", "raw_id",
        "deleted_at", "created_at", "updated_at", "status", "revision",
        "author", "schema_version",
    },
    "stem_options": {
        "id", "stem_id", "option_label", "content", "is_correct", "sort_order",
    },
    "stem_exams": {"stem_id", "exam_id", "question_no"},
    "questions": {
        "id", "stem_id", "ordinal", "prompt", "difficulty_id", "quality_id",
        "usage_count", "deleted_at", "created_at", "updated_at", "status",
        "revision", "author", "schema_version",
    },
    "question_answers": {
        "id", "question_id", "answer_kind", "answer_content", "is_primary",
        "sort_order", "created_at",
    },
    "question_solutions": {
        "id", "question_id", "content", "is_primary", "sort_order", "created_at",
    },
    "question_remarks": {"question_id", "remark"},
    "question_supplements": {
        "id", "question_id", "namespace", "field_key", "field_value",
        "sort_order",
    },
    "question_images": {
        "id", "stem_id", "question_id", "belongs_to", "option_id", "path",
        "tikz_code", "alt", "sort_order", "created_at",
    },
    "question_usage": {
        "id", "question_id", "doc_kind", "doc_id", "section", "position",
        "created_at",
    },
    "question_tag_states": {"question_id", "state", "state_updated_at"},
}
