-- 九章题库结构（schema version 21）
-- 46 张纯正关系表：v18 起两层题干模型——stems 1─n questions，属性跟载体走。
-- v20：知识点改挂模块（knowledge_module_map），章节与模块的关系由知识点派生，不建第三张映射表。
-- v21：模块字典按高考题型板块重做成 10 条；教材抓来的知识点种子整体作废（表保留、口径空表）。
-- 所有嵌套结构拆为关系行，文本字段只存 Markdown/LaTeX 原文。
-- SQLite 外键开关按连接生效，读写前必须先执行 PRAGMA foreign_keys = ON。
-- 外键动作全部收敛为 RESTRICT（保护被引用数据）或 CASCADE（随父行清理从表）。
-- 命名规范：平铺字典 dict_，业务维度 dim_（树状维度与强绑定学科年级的维度一律 dim_），
--           题目从表 question_，多对多桥接 _map。

PRAGMA foreign_keys = ON;

BEGIN;
-- [功能注释] 学科字典：存学科名称与编码，是教材、知识点等学科维度的根
CREATE TABLE dict_subjects (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 学科名称，展示给用户看的业务词汇，全局唯一
    name       TEXT NOT NULL UNIQUE,
    -- [字段注释] 学科编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0
);
-- [功能注释] 年级字典：存年级名称、编码与学段，供教材与题目来源定位年级
CREATE TABLE dict_grades (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 年级名称，展示给用户看的业务词汇，全局唯一
    name       TEXT NOT NULL UNIQUE,
    -- [字段注释] 年级编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 学段，只能是 小学 / 初中 / 高中 / 全学段，不许为空
    stage      TEXT NOT NULL CHECK (stage IN ('小学', '初中', '高中', '全学段'))
);
-- [功能注释] 题型字典：存选择题、填空题等题型枚举
CREATE TABLE dict_question_types (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 题型名称，如选择题、填空题，全局唯一
    name       TEXT NOT NULL UNIQUE,
    -- [字段注释] 题型编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0
);
-- [功能注释] 难度字典：存认知五阶名称、编码、等级、说明与 AI 判定提示词，供题目难度定位
CREATE TABLE dict_difficulties (
    id          INTEGER PRIMARY KEY,
    -- [字段注释] 难度名称，展示给用户看的业务词汇，全局唯一
    name        TEXT NOT NULL UNIQUE,
    -- [字段注释] 难度编码，系统底层唯一标识，不随名称更改
    code        TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order  INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 难度等级，固定 1-5 的整数刻度，全局唯一，供难度排序与筛选
    level       INTEGER NOT NULL UNIQUE CHECK (level BETWEEN 1 AND 5),
    -- [字段注释] 难度说明，用于详细解释该认知层级的考查侧重点
    description TEXT,
    -- [字段注释] AI 判定提示词，提供给流水线大模型进行难度打标的专属量化指令
    ai_prompt   TEXT
);
-- [功能注释] 题目质量字典：存经典题、普通题、烂题的质量分档，供题目质量定位
CREATE TABLE dict_question_qualities (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 质量分档名称，经典题 / 普通题 / 烂题，全局唯一
    name       TEXT NOT NULL UNIQUE,
    -- [字段注释] 质量分档编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0
);
-- [功能注释] 考试类型字典：11 个平级大类 = 高考 / 学业水平 / 模拟考 / 期中 / 期末 / 月考 / 周测 / 开学考
-- + v18 新增 竞赛 / 强基计划 / 自主招生；不建父子体系（不给本表加 parent_id）
-- 轮次（一模/二模）落 exams.mock_round，考试范围（全国 / 省级 / 市级 / 区县 / 学校）落 exams.exam_level_id
CREATE TABLE dict_exam_types (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 考试类型名称，展示给用户看的业务词汇，全局唯一
    name       TEXT NOT NULL UNIQUE,
    -- [字段注释] 考试类型编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0
);
-- [功能注释] 考试层级字典：全国统考 / 省级联考 / 省内统考 / 市级联考 / 市级统考 / 区县统考 / 学校统考
CREATE TABLE dict_exam_levels (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 考试层级名称，展示给用户看的业务词汇，全局唯一
    name       TEXT NOT NULL UNIQUE,
    -- [字段注释] 考试层级编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0
);
-- [功能注释] 考试主体字典：承接联考联盟、教育局、考试院、学校等组织；学校主体可回挂 dim_schools
CREATE TABLE dict_exam_orgs (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 考试主体名称，如 T8联盟 / 哈尔滨市教育局 / 哈三中，全局唯一
    name       TEXT NOT NULL UNIQUE,
    -- [字段注释] 主体类型，限定学校 / 联考联盟 / 地市级 / 省级 / 国家级 / 区县级 / 其他
    org_type   TEXT NOT NULL DEFAULT '其他'
               CHECK (org_type IN ('学校', '联考联盟', '地市级', '省级', '国家级', '区县级', '其他')),
    -- [字段注释] 主体是具体学校时回挂学校外键，联盟 / 教育局等组织为空
    school_id  INTEGER REFERENCES dim_schools(id) ON DELETE RESTRICT
);
-- [功能注释] 行政区划字典：按国标 GB/T 2260 存省、地、县三级行政区划，外加全国 / 东三省两个宏观叶子节点
CREATE TABLE dim_regions (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 行政区划名称；省 / 地两级只留核心地名（如“黑龙江”“哈尔滨”），县级用原行政区划名（如“肇州县”）
    name       TEXT NOT NULL,
    -- [字段注释] 国标 GB/T 2260 行政区划代码，六位数字，全局唯一；宏观节点用 000000 / 000001
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 区划层级，0 表示全国 / 东三省等宏观叶子，1 表示省级，2 表示地级，3 表示县级
    level      INTEGER NOT NULL CHECK (level IN (0, 1, 2, 3)),
    -- [字段注释] 父级区划外键；省级与宏观节点为空，地级指向所属省级，县级指向地级（直辖市下辖区与省直管县级市指向省级）
    parent_id  INTEGER REFERENCES dim_regions(id) ON DELETE RESTRICT,
    -- [字段注释] 排序序号，同一父级内按行政顺序排列，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 名称的拼音首字母串（小写、无声调），建库 / 迁移时一次算好落库，运行时只读
    initials   TEXT,
    -- [字段注释] 名称的全拼串（小写、无声调），建库 / 迁移时一次算好落库，运行时只读
    pinyin     TEXT,
    CHECK (
        (level IN (0, 1) AND parent_id IS NULL)
        OR (level IN (2, 3) AND parent_id IS NOT NULL)
    )
);

CREATE UNIQUE INDEX ux_dim_regions_sibling_name
    ON dim_regions (COALESCE(parent_id, 0), name);
CREATE INDEX ix_dim_regions_parent ON dim_regions (parent_id);
-- v23：拼音落库后按前缀查（老师打字母找区划），普通索引足够。
CREATE INDEX ix_dim_regions_pinyin ON dim_regions (pinyin);
-- 学校字典：textbook_id 表示该校主用教材版本，与题目来源章节版本互通
-- [功能注释] 学校字典：存学校全称、简称、地区及主用教材版本，供题目来源标注学校
CREATE TABLE dim_schools (
    id          INTEGER PRIMARY KEY,
    -- [字段注释] 学校全称，展示给用户看的完整业务名称，全局唯一
    name        TEXT NOT NULL UNIQUE,
    -- [字段注释] 学校简称，用于题目来源等场景的快捷展示，同一地区内唯一
    short_name  TEXT NOT NULL,
    -- [字段注释] 学校编码，系统底层唯一标识，不随名称更改
    code        TEXT NOT NULL UNIQUE,
    -- [字段注释] 所属地区（只填核心地名，严禁带省/市/自治区后缀），用于题目来源的时空标注，可为空
    region      TEXT,
    -- [字段注释] 所属行政区划外键，指向 dim_regions，旧数据未匹配时可为空
    region_id   INTEGER REFERENCES dim_regions(id) ON DELETE RESTRICT,
    textbook_id INTEGER REFERENCES dim_textbooks(id) ON DELETE RESTRICT,
    -- [字段注释] 学校全称的拼音首字母串（小写、无声调），建校 / 改名时算一次落库
    initials        TEXT,
    -- [字段注释] 学校全称的全拼串（小写、无声调），建校 / 改名时算一次落库
    pinyin          TEXT,
    -- [字段注释] 学校简称的拼音首字母串（小写、无声调），改简称时同步更新
    short_initials  TEXT,
    -- [字段注释] 学校简称的全拼串（小写、无声调），改简称时同步更新
    short_pinyin    TEXT,
    UNIQUE (region, short_name)
);
-- [功能注释] 教材版本字典：只存纯净版本名（人教A版/统编版），严禁把册次拼进版本名
CREATE TABLE dim_textbook_versions (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 版本名称，如人教A版、人教B版、苏教版，同一学科内唯一
    name       TEXT NOT NULL,
    -- [字段注释] 版本编码，系统底层唯一标识，按学科隔离（含学科后缀）
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于全局设置【教材版本】下拉框的展示顺序
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 出版社名称，如人民教育出版社，可为空
    publisher  TEXT,
    subject_id INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    UNIQUE (subject_id, name)
);
-- [功能注释] 教材册字典：version_id 显式指向版本，volume_name 只存册次（必修一/七年级上册）
CREATE TABLE dim_textbooks (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 完整书名，保留版本与册次的原始全称，用于来源展示
    name       TEXT NOT NULL,
    -- [字段注释] 教材版本编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于同版本内册次的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 出版社名称，记录教材的出版机构，可为空
    publisher  TEXT,
    subject_id INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    grade_id   INTEGER REFERENCES dict_grades(id) ON DELETE RESTRICT,
    -- [字段注释] 所属版本外键，指向 dim_textbook_versions
    version_id INTEGER REFERENCES dim_textbook_versions(id) ON DELETE RESTRICT,
    -- [字段注释] 纯册次名，如必修一、选择性必修第一册、七年级上册，不得含版本名
    volume_name TEXT,
    UNIQUE (subject_id, name)
);
-- 教材章节字典：parent_id 自关联，父节点为章，子节点为节
-- [功能注释] 教材章节字典：parent_id 自关联成“章 -> 节”，供题目来源定位章节
CREATE TABLE dim_textbook_chapters (
    id          INTEGER PRIMARY KEY,
    -- [字段注释] 章节名称，同一教材同一父节点下唯一
    name        TEXT NOT NULL,
    -- [字段注释] 章节编码，系统底层唯一标识，不随名称更改
    code        TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于同级章节的展示顺序，数值越小越靠前
    sort_order  INTEGER NOT NULL DEFAULT 0,
    textbook_id INTEGER NOT NULL REFERENCES dim_textbooks(id) ON DELETE CASCADE,
    parent_id   INTEGER REFERENCES dim_textbook_chapters(id) ON DELETE RESTRICT,
    CHECK (parent_id IS NULL OR parent_id <> id)
);

CREATE UNIQUE INDEX ux_dim_textbook_chapters_sibling_name
    ON dim_textbook_chapters (textbook_id, COALESCE(parent_id, 0), name);
-- [功能注释] 知识点字典：parent_id 自关联成“函数 -> 性质 -> 奇偶性”层级，供题目绑定底层概念
CREATE TABLE dim_knowledge_points (
    id          INTEGER PRIMARY KEY,
    -- [字段注释] 知识点名称，展示给用户看的业务词汇，同一学科同一父节点下唯一
    name        TEXT NOT NULL,
    -- [字段注释] 知识点编码，系统底层唯一标识，不随名称更改，全局唯一
    code        TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于同级知识点的展示顺序，数值越小越靠前
    sort_order  INTEGER NOT NULL DEFAULT 0,
    subject_id  INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    parent_id   INTEGER REFERENCES dim_knowledge_points(id) ON DELETE RESTRICT,
    -- [字段注释] 知识点名称的拼音首字母串（小写、无声调），建点 / 改名时算一次落库
    initials    TEXT,
    -- [字段注释] 知识点名称的全拼串（小写、无声调），建点 / 改名时算一次落库
    pinyin      TEXT,
    CHECK (parent_id IS NULL OR parent_id <> id)
);

-- 唯一性按学科隔离：不同学科允许出现同名知识点
CREATE UNIQUE INDEX ux_dim_knowledge_points_sibling_name
    ON dim_knowledge_points (subject_id, COALESCE(parent_id, 0), name);
-- [功能注释] 考点字典：存讲义标题与组卷抓手，一个考点可跨多个知识点
-- 年级不落冗余外键：通过 chapter_id → 教材章节 → 教材版本继承年级
CREATE TABLE dim_exam_points (
    id          INTEGER PRIMARY KEY,
    -- [字段注释] 考点名称，展示给用户看的业务词汇，同一学科内唯一
    name        TEXT NOT NULL,
    -- [字段注释] 考点编码，系统底层唯一标识，不随名称更改，全局唯一
    code        TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于讲义与组卷列表的展示顺序，数值越小越靠前
    sort_order  INTEGER NOT NULL DEFAULT 0,
    subject_id  INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    -- [字段注释] 考点所属教材节次，精确锚定考点在教材中的位置，可为空
    chapter_id  INTEGER REFERENCES dim_textbook_chapters(id) ON DELETE RESTRICT,
    -- [字段注释] 考点说明，用于前端展示讲义标题与考查边界，可为空
    description TEXT,
    UNIQUE (subject_id, name)
);
-- [功能注释] 模块字典：v18 引入、v21 按高考题型板块定稿（集合与常用逻辑用语 /
-- 函数与导数 / 三角函数与解三角形 … 共 10 条）；一个模块下挂多条题干，平级字典，不建树
CREATE TABLE dim_modules (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 模块名称，同一学科内唯一
    name       TEXT NOT NULL,
    -- [字段注释] 模块编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于讲义选节的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 所属学科外键
    subject_id INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    UNIQUE (subject_id, name)
);
-- [功能注释] 知识点与考点关联表：一个考点可串联多个知识点，二者多对多
CREATE TABLE knowledge_exam_map (
    knowledge_point_id INTEGER NOT NULL
                       REFERENCES dim_knowledge_points(id) ON DELETE RESTRICT,
    exam_point_id  INTEGER NOT NULL
                       REFERENCES dim_exam_points(id) ON DELETE RESTRICT,
    -- [字段注释] 考点内辅助知识点标签的展示顺序，同一考点内 0..n-1，数值越小越靠前
    sort_order         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (knowledge_point_id, exam_point_id)
) WITHOUT ROWID;
-- [功能注释] 章节与知识点关联表：教材物理目录不写入知识点树，二者经此桥表多对多
CREATE TABLE chapter_knowledge_map (
    chapter_id         INTEGER NOT NULL
                       REFERENCES dim_textbook_chapters(id) ON DELETE RESTRICT,
    knowledge_point_id INTEGER NOT NULL
                       REFERENCES dim_knowledge_points(id) ON DELETE RESTRICT,
    -- [字段注释] 章节内知识点的展示顺序，同一章节内 0..n-1，数值越小越靠前
    sort_order         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chapter_id, knowledge_point_id)
) WITHOUT ROWID;
-- [功能注释] 知识点与模块关联表：v20 起知识点挂学科模块，二者多对多；
-- 一个知识点可挂多个模块，也可一个都不挂（非数学学科暂时没有模块）。
-- 章节与模块不直接映射：章节 → 知识点 → 模块，关系由本桥表派生。
CREATE TABLE knowledge_module_map (
    module_id          INTEGER NOT NULL
                       REFERENCES dim_modules(id) ON DELETE RESTRICT,
    knowledge_point_id INTEGER NOT NULL
                       REFERENCES dim_knowledge_points(id) ON DELETE RESTRICT,
    -- [字段注释] 模块内知识点的展示顺序，同一模块内 0..n-1，数值越小越靠前
    sort_order         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (module_id, knowledge_point_id)
) WITHOUT ROWID;
-- ===== 主表区：业务实体与事实表，不是维度字典 =====
-- [功能注释] 试卷主表（业务事实表）：只存考试属性；卷名落 name 实体列，不再只靠动态拼装
-- v18：新增 name 卷名实体列；地区保持粗粒度单值落 region_id，不建地区映射表
-- v19：删掉 volume_code（册次）列，卷不再记录册次
CREATE TABLE exams (
    id            INTEGER PRIMARY KEY,
    -- [字段注释] 卷名，可选；竞赛的联赛/夏令营/集训队靠它区分，最长 120 字符
    name          TEXT,
    -- [字段注释] 试卷年份，限定 1900-2100
    year          INTEGER NOT NULL CHECK (year BETWEEN 1900 AND 2100),
    -- [字段注释] 参考地区外键（粗粒度单值，全国/省级/地市级节点），旧数据未匹配时可为空
    region_id     INTEGER REFERENCES dim_regions(id) ON DELETE RESTRICT,
    -- [字段注释] 考试主体外键，T8联盟 / 教育局 / 考试院 / 学校等，可为空
    exam_org_id   INTEGER REFERENCES dict_exam_orgs(id) ON DELETE RESTRICT,
    -- [字段注释] 考试层级外键，全国统考 / 省级联考 / 省内统考 / 市级联考 / 市级统考 / 区县统考 / 学校统考
    exam_level_id INTEGER REFERENCES dict_exam_levels(id) ON DELETE RESTRICT,
    -- [字段注释] 试卷月份，仅月考等按月份命名的考试使用，可为空
    month         INTEGER CHECK (month IS NULL OR month BETWEEN 1 AND 12),
    -- [字段注释] 考试类型外键，指向考试类型字典的 11 个平级大类
    exam_type_id  INTEGER NOT NULL REFERENCES dict_exam_types(id) ON DELETE RESTRICT,
    -- [字段注释] 模考轮次，1 表示一模、2 表示二模，非模考为空
    mock_round    INTEGER CHECK (mock_round IS NULL OR mock_round BETWEEN 1 AND 10),
    -- [字段注释] 年级外键，每张试卷必须归属一个年级
    grade_id      INTEGER NOT NULL REFERENCES dict_grades(id) ON DELETE RESTRICT,
    -- [字段注释] 学期，仅期中/期末使用，限定上学期 / 下学期，可为空
    semester      TEXT CHECK (semester IS NULL OR semester IN ('上学期', '下学期')),
    -- [字段注释] 学科外键，每张试卷必须归属一个学科
    subject_id    INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    -- [字段注释] 导入源文件 SHA-256，用于查重与溯源，可为空
    file_sha256   TEXT,
    -- [字段注释] 导入源文件名，可为空
    file_name     TEXT,
    -- [字段注释] 导入源文件字节数，可为空
    file_size     INTEGER,
    -- [字段注释] 导入时间（UTC ISO8601 字符串），可为空
    imported_at   TEXT
);
-- [功能注释] 导入批次表：记录每次入库的流水线版本、起止时间与状态
CREATE TABLE ingest_batches (
    id               INTEGER PRIMARY KEY,
    -- [字段注释] 入库流水线的版本号，用于追溯本次导入所用的解析器版本
    pipeline_version TEXT NOT NULL,
    -- [字段注释] 本批次开始导入的时间，默认取当前 UTC 时间
    started_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- [字段注释] 本批次结束导入的时间，仍未结束时为空
    finished_at      TEXT,
    -- [字段注释] 批次状态，限定 pending / running / completed / failed
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    -- [字段注释] 批次备注，记录本次导入的补充说明，可为空
    note             TEXT
);
-- [功能注释] 原始题目表：保留导入原文与内容哈希，是题目溯源链的起点
CREATE TABLE raw_questions (
    id           TEXT PRIMARY KEY,
    batch_id     INTEGER NOT NULL REFERENCES ingest_batches(id) ON DELETE RESTRICT,
    -- [字段注释] 导入时的原始题目文本，保持原样不做清洗
    raw_content  TEXT NOT NULL,
    -- [字段注释] 原文内容的哈希值，用于查重与溯源比对
    content_hash TEXT NOT NULL,
    -- [字段注释] 解析状态，限定 pending / parsed / failed
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending', 'parsed', 'failed')),
    -- [字段注释] 解析失败时的错误信息，解析成功时为空
    error        TEXT,
    -- [字段注释] 该记录的创建时间，默认取当前 UTC 时间
    created_at   TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
-- [功能注释] 题干主表（两层模型的上层）：正文 / 题型格式 / 模块 / 来源批次都挂题干
-- 一个题干可派生多条问法（questions）；自编题不挂卷（stem_exams 无行）
CREATE TABLE stems (
    id             TEXT PRIMARY KEY
                   CHECK (length(id) > 2 AND substr(id, 1, 2) = 's_'),
    -- [字段注释] 学科外键，问法从题干继承，不在 questions 冗余
    subject_id     INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    -- [字段注释] 题干/情境正文，只存 Markdown/LaTeX 原文
    stem           TEXT NOT NULL,
    -- [字段注释] 题型格式外键；选择题只有一问，选项挂题干
    format_id      INTEGER NOT NULL
                   REFERENCES dict_question_types(id) ON DELETE RESTRICT,
    -- [字段注释] 模块外键；usable 题干必填，导入初期可为空
    module_id      INTEGER REFERENCES dim_modules(id) ON DELETE RESTRICT,
    -- [字段注释] 导入批次原文外键，手工自编题为空
    raw_id         TEXT REFERENCES raw_questions(id) ON DELETE RESTRICT,
    -- [字段注释] 软删除时间，为空表示题干有效
    deleted_at     TEXT DEFAULT NULL,
    -- [字段注释] 该记录的创建时间，默认取当前 UTC 时间
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- [字段注释] 该记录最近一次更新的时间
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- [字段注释] 题干发布态；题干层不设打标状态机
    status         TEXT NOT NULL DEFAULT 'published'
                   CHECK (status IN ('draft', 'published', 'archived')),
    -- [字段注释] 乐观锁修订号；每次覆盖写加一
    revision       INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    -- [字段注释] 录入者署名，未填为空
    author         TEXT,
    -- [字段注释] 原始契约版本号，导出时原样带回
    schema_version TEXT
);
-- [功能注释] 选项从表：选择题选项挂题干，正确标记也在题干侧，随题干级联清理
CREATE TABLE stem_options (
    id           INTEGER PRIMARY KEY,
    stem_id      TEXT NOT NULL REFERENCES stems(id) ON DELETE CASCADE,
    -- [字段注释] 选项标号，如 A / B / C / D，同一题干内唯一
    option_label TEXT NOT NULL,
    -- [字段注释] 选项内容原文，允许 Markdown/LaTeX
    content      TEXT NOT NULL,
    -- [字段注释] 是否正确选项，1 表示正确，0 表示错误
    is_correct   INTEGER NOT NULL DEFAULT 0 CHECK (is_correct IN (0, 1)),
    -- [字段注释] 选项展示排序，数值越小越靠前
    sort_order   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (stem_id, option_label),
    UNIQUE (stem_id, id)
);
-- [功能注释] 题干与试卷关系：题干与试卷多对多，卷内题号属整题；v18 无分值列
-- 自编题 = 本表无行（固定口径：不设题源类型字段）
CREATE TABLE stem_exams (
    stem_id     TEXT NOT NULL REFERENCES stems(id) ON DELETE CASCADE,
    exam_id     INTEGER NOT NULL REFERENCES exams(id) ON DELETE RESTRICT,
    -- [字段注释] 整题在该试卷中的题号，可为空
    question_no TEXT,
    PRIMARY KEY (stem_id, exam_id)
) WITHOUT ROWID;
-- [功能注释] 题目主表（两层模型的下层 = 问法）：问法/序号/难度/质量与使用计数
-- 属性跟载体走：题干属性在 stems，问法级属性才在这里；v18 删除 score 分值列
CREATE TABLE questions (
    id             TEXT PRIMARY KEY
                   CHECK (length(id) > 2 AND substr(id, 1, 2) = 'q_'),
    -- [字段注释] 所属题干外键；题干删除时问法级联清理
    stem_id        TEXT NOT NULL REFERENCES stems(id) ON DELETE CASCADE,
    -- [字段注释] 同一题干下的问法序号，1..99，题干内唯一
    ordinal        INTEGER NOT NULL DEFAULT 1 CHECK (ordinal BETWEEN 1 AND 99),
    -- [字段注释] 问法文字（如「求…」「证明…」）；单问法题可为空串
    prompt         TEXT NOT NULL DEFAULT '',
    -- [字段注释] 难度外键，禁止为空；v18 起统一 L1–L5 五阶
    difficulty_id  INTEGER NOT NULL
                   REFERENCES dict_difficulties(id) ON DELETE RESTRICT,
    -- [字段注释] 题目质量分档外键，无数据库默认值，写入时必须由调用方显式提供
    quality_id     INTEGER NOT NULL
                   REFERENCES dict_question_qualities(id) ON DELETE RESTRICT,
    -- [字段注释] 被编入讲义/组卷的次数，由 question_usage 触发器自动加减
    usage_count    INTEGER NOT NULL DEFAULT 0 CHECK (usage_count >= 0),
    -- [字段注释] 软删除时间，为空表示问法有效，非空表示已标记删除
    deleted_at     TEXT DEFAULT NULL,
    -- [字段注释] 该记录的创建时间，默认取当前 UTC 时间
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- [字段注释] 该记录最近一次更新的时间
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    -- [字段注释] 契约 2.0 的发布状态；供审核与导出还原
    status         TEXT NOT NULL DEFAULT 'published'
                   CHECK (status IN ('draft', 'published', 'archived')),
    -- [字段注释] 乐观锁修订号；每次覆盖写加一
    revision       INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
    -- [字段注释] 录入者署名，未填为空
    author         TEXT,
    -- [字段注释] 原始契约版本号，导出时原样带回
    schema_version TEXT,
    UNIQUE (stem_id, ordinal)
);
-- [功能注释] 图片从表：按槽位分属两层——题干/选项图挂题干，答案/解析图挂问法
CREATE TABLE question_images (
    id          INTEGER PRIMARY KEY,
    stem_id     TEXT REFERENCES stems(id) ON DELETE CASCADE,
    question_id TEXT REFERENCES questions(id) ON DELETE CASCADE,
    -- [字段注释] 图片归属位置，限定题干 / 选项 / 答案 / 解析
    belongs_to  TEXT NOT NULL
                CHECK (belongs_to IN ('stem', 'option', 'answer', 'solution')),
    option_id   INTEGER,
    -- [字段注释] 原图文件路径，指向项目资源目录；该文件是老师资产，任何情况下都不删除
    path        TEXT NOT NULL,
    -- [功能注释] LaTeX/TikZ 源码；非空时前端优先渲染为矢量图，为空则回退显示 path 原图
    tikz_code   TEXT,
    -- [字段注释] 图片替代文本（无障碍/防裂图用，可为空）
    alt         TEXT,
    -- [字段注释] 图片在所属位置内的展示排序，数值越小越靠前
    sort_order  INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 该记录的创建时间，默认取当前 UTC 时间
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
);
-- 答案从表：答案彻底脱离主表，is_primary 标记主答案
-- [功能注释] 答案从表：存答案原文与主答案标记，一道题可有多条答案
CREATE TABLE question_answers (
    id             INTEGER PRIMARY KEY,
    question_id    TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    -- [字段注释] 答案形态，choice 时 answer_content 存正确选项字母（如 A / AC）
    answer_kind    TEXT NOT NULL DEFAULT 'text'
                   CHECK (answer_kind IN ('choice', 'text', 'expression', 'proof')),
    -- [字段注释] 答案原文，允许 Markdown/LaTeX
    answer_content TEXT NOT NULL,
    -- [字段注释] 是否主答案，1 表示主答案，同一题最多一条
    is_primary     INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
    -- [字段注释] 多条答案的展示排序，数值越小越靠前
    sort_order     INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 该记录的创建时间，默认取当前 UTC 时间
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE UNIQUE INDEX ux_question_answers_primary
    ON question_answers (question_id) WHERE is_primary = 1;
-- 备注：1 对 1，只存 remark 原文
-- [功能注释] 题目备注从表：与题目 1 对 1，只存备注原文
CREATE TABLE question_remarks (
    question_id TEXT PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    -- [字段注释] 备注原文，与题目 1 对 1，只存 Markdown/LaTeX 原文
    remark      TEXT NOT NULL
);
-- 解析从表：完整解析原文，不再写入主表；方法/思想/素养统一由解析侧关联表承载
-- [功能注释] 解析从表：存完整解析原文，支持一题多解
CREATE TABLE question_solutions (
    id          INTEGER PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    -- [字段注释] 解析原文，允许 Markdown/LaTeX
    content     TEXT NOT NULL,
    -- [字段注释] 是否主解析，1 表示主解析，同一题最多一条
    is_primary  INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0, 1)),
    -- [字段注释] 多种解法的展示排序，数值越小越靠前
    sort_order  INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 该记录的创建时间，默认取当前 UTC 时间
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE UNIQUE INDEX ux_question_solutions_primary
    ON question_solutions (question_id) WHERE is_primary = 1;
-- 题目补充从表：思路、分析、易错点、点睛等教研杂项，按命名空间行存储，不使用嵌套格式
-- [功能注释] 题目补充从表：存思路、分析、易错点、点睛等教研杂项，不写入主表
CREATE TABLE question_supplements (
    id          INTEGER PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    -- [字段注释] 补充内容的命名空间，如思路 / 分析 / 易错点 / 点睛
    namespace   TEXT NOT NULL,
    -- [字段注释] 命名空间内的字段名，同一题目同一命名空间内唯一
    field_key   TEXT NOT NULL,
    -- [字段注释] 补充字段的原文内容，允许 Markdown/LaTeX
    field_value TEXT NOT NULL,
    -- [字段注释] 同一题目补充内容的展示排序，数值越小越靠前
    sort_order  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (question_id, namespace, field_key)
);
-- [功能注释] 讲义/组卷引用明细：一次引用一行，questions.usage_count 由触发器维护
-- 重新生成/重排 = 同一 doc 删后整体重写，幂等；不把引用明细塞进 JSON
CREATE TABLE question_usage (
    id          INTEGER PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    -- [字段注释] 引用载体类型：讲义 handout / 组卷 paper
    doc_kind    TEXT NOT NULL CHECK (doc_kind IN ('handout', 'paper')),
    -- [字段注释] 讲义或组卷的外部标识
    doc_id      TEXT NOT NULL,
    -- [字段注释] 节次（讲义节 / 大题），可为空
    section     TEXT,
    -- [字段注释] 文档内位置，同一 doc 内唯一
    position    INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 该记录的创建时间，默认取当前 UTC 时间
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
-- [功能注释] 打标状态：题目独立生命周期 imported → mapped → graded → reviewed → usable
CREATE TABLE question_tag_states (
    question_id      TEXT PRIMARY KEY REFERENCES questions(id) ON DELETE CASCADE,
    -- [字段注释] 打标状态，由触发器初始化为 imported，服务层逐步推进
    state            TEXT NOT NULL DEFAULT 'imported'
                     CHECK (state IN ('imported', 'mapped', 'graded', 'reviewed', 'usable')),
    -- [字段注释] 状态最近一次变更时间
    state_updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
-- [功能注释] 题目与考点关联表：题目直接挂靠考点，支撑按考点一键组卷与生成讲义
CREATE TABLE question_exam_map (
    question_id       TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    exam_point_id INTEGER NOT NULL
                      REFERENCES dim_exam_points(id) ON DELETE RESTRICT,
    PRIMARY KEY (question_id, exam_point_id)
) WITHOUT ROWID;
-- [功能注释] 题目与知识点关联表：题目直接绑定底层概念，支撑概念级检索与统计
CREATE TABLE question_knowledge_map (
    question_id        TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    knowledge_point_id INTEGER NOT NULL
                       REFERENCES dim_knowledge_points(id) ON DELETE RESTRICT,
    PRIMARY KEY (question_id, knowledge_point_id)
) WITHOUT ROWID;
-- [功能注释] 试卷与学校关联表：一张联考卷可同时关联多所学校，多对多拆行
CREATE TABLE exam_school_map (
    exam_id   INTEGER NOT NULL REFERENCES exams(id) ON DELETE RESTRICT,
    school_id INTEGER NOT NULL REFERENCES dim_schools(id) ON DELETE RESTRICT,
    PRIMARY KEY (exam_id, school_id)
) WITHOUT ROWID;
-- [功能注释] 学科思想字典：存学科思想名称与编码，供解析思想关联引用
CREATE TABLE dict_subject_thoughts (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 学科思想名称，展示给用户看的业务词汇，同学科同学段内唯一
    name       TEXT NOT NULL,
    -- [字段注释] 学科思想编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 所属学科外键，区分数学思想、物理守恒思想、化学平衡思想等
    subject_id INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    -- [字段注释] 所属学段：小学 / 初中 / 高中 / 全学段，不许为空
    stage      TEXT NOT NULL DEFAULT '全学段'
               CHECK (stage IN ('小学', '初中', '高中', '全学段')),
    UNIQUE (subject_id, name, stage)
);
-- [功能注释] 解题方法字典：存解题方法名称与编码，供解析方法关联引用
CREATE TABLE dict_solution_methods (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 解题方法名称，展示给用户看的业务词汇，同学科同学段内唯一
    name       TEXT NOT NULL,
    -- [字段注释] 解题方法编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 所属学科外键，区分数学、物理、化学等学科的方法体系
    subject_id INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    -- [字段注释] 所属学段：小学 / 初中 / 高中 / 全学段，不许为空
    stage      TEXT NOT NULL DEFAULT '全学段'
               CHECK (stage IN ('小学', '初中', '高中', '全学段')),
    UNIQUE (subject_id, name, stage)
);
-- [功能注释] 核心素养字典：存核心素养名称与编码，供解析素养关联引用
CREATE TABLE dict_core_competencies (
    id         INTEGER PRIMARY KEY,
    -- [字段注释] 核心素养名称，展示给用户看的业务词汇，同学科同学段内唯一
    name       TEXT NOT NULL,
    -- [字段注释] 核心素养编码，系统底层唯一标识，不随名称更改
    code       TEXT NOT NULL UNIQUE,
    -- [字段注释] 排序序号，用于前端下拉框或列表的展示顺序，数值越小越靠前
    sort_order INTEGER NOT NULL DEFAULT 0,
    -- [字段注释] 所属学科外键，区分各学科核心素养体系
    subject_id INTEGER NOT NULL REFERENCES dict_subjects(id) ON DELETE RESTRICT,
    -- [字段注释] 所属学段：小学 / 初中 / 高中 / 全学段，不许为空
    stage      TEXT NOT NULL DEFAULT '全学段'
               CHECK (stage IN ('小学', '初中', '高中', '全学段')),
    UNIQUE (subject_id, name, stage)
);
-- [功能注释] 解析与学科思想关联表：解析与学科思想多对多，解析删除时级联清理
CREATE TABLE solution_thought_map (
    solution_id INTEGER NOT NULL
                REFERENCES question_solutions(id) ON DELETE CASCADE,
    thought_id  INTEGER NOT NULL
                REFERENCES dict_subject_thoughts(id) ON DELETE RESTRICT,
    PRIMARY KEY (solution_id, thought_id)
) WITHOUT ROWID;
-- [功能注释] 解析与解题方法关联表：解析与解题方法多对多，解析删除时级联清理
CREATE TABLE solution_method_map (
    solution_id INTEGER NOT NULL
                REFERENCES question_solutions(id) ON DELETE CASCADE,
    method_id   INTEGER NOT NULL
                REFERENCES dict_solution_methods(id) ON DELETE RESTRICT,
    PRIMARY KEY (solution_id, method_id)
) WITHOUT ROWID;
-- [功能注释] 解析与核心素养关联表：解析与核心素养多对多，解析删除时级联清理
CREATE TABLE solution_competency_map (
    solution_id   INTEGER NOT NULL
                  REFERENCES question_solutions(id) ON DELETE CASCADE,
    competency_id INTEGER NOT NULL
                  REFERENCES dict_core_competencies(id) ON DELETE RESTRICT,
    PRIMARY KEY (solution_id, competency_id)
) WITHOUT ROWID;

CREATE INDEX ix_dim_textbooks_subject ON dim_textbooks (subject_id);
CREATE INDEX ix_dim_textbooks_grade ON dim_textbooks (grade_id);
CREATE INDEX ix_dim_textbooks_version ON dim_textbooks (version_id);
CREATE INDEX ix_dim_textbook_versions_subject
    ON dim_textbook_versions (subject_id);
CREATE INDEX ix_dim_textbook_chapters_textbook
    ON dim_textbook_chapters (textbook_id);
CREATE INDEX ix_dim_textbook_chapters_parent ON dim_textbook_chapters (parent_id);
CREATE INDEX ix_dim_schools_short ON dim_schools (short_name);
-- v23：学校拼音落库（前缀查询用），与区划同一套口径。
CREATE INDEX ix_dim_schools_pinyin ON dim_schools (pinyin);
CREATE INDEX ix_dim_schools_region ON dim_schools (region_id);
CREATE INDEX ix_dim_schools_textbook ON dim_schools (textbook_id);
CREATE INDEX ix_exams_lookup
    ON exams (year, month, subject_id, grade_id, exam_type_id);
CREATE INDEX ix_exams_org ON exams (exam_org_id);
CREATE INDEX ix_exams_level ON exams (exam_level_id);
CREATE INDEX ix_exams_file_sha256 ON exams (file_sha256);
CREATE INDEX ix_exam_school_map_school ON exam_school_map (school_id);
CREATE INDEX ix_dict_exam_orgs_school ON dict_exam_orgs (school_id);
CREATE INDEX ix_dim_knowledge_points_subject
    ON dim_knowledge_points (subject_id);
CREATE INDEX ix_dim_knowledge_points_parent
    ON dim_knowledge_points (parent_id);
-- v24：知识点拼音落库（老师打字母找知识点），与区划 / 学校同一套口径。
CREATE INDEX ix_dim_knowledge_points_initials
    ON dim_knowledge_points (initials);
CREATE INDEX ix_dim_knowledge_points_pinyin
    ON dim_knowledge_points (pinyin);
CREATE INDEX ix_dim_exam_points_subject
    ON dim_exam_points (subject_id);
CREATE INDEX ix_dim_exam_points_chapter
    ON dim_exam_points (chapter_id);
CREATE INDEX ix_dim_modules_subject ON dim_modules (subject_id);
CREATE INDEX ix_dict_subject_thoughts_subject
    ON dict_subject_thoughts (subject_id);
CREATE INDEX ix_dict_subject_thoughts_stage
    ON dict_subject_thoughts (stage);
CREATE INDEX ix_dict_solution_methods_subject
    ON dict_solution_methods (subject_id);
CREATE INDEX ix_dict_solution_methods_stage
    ON dict_solution_methods (stage);
CREATE INDEX ix_dict_core_competencies_subject
    ON dict_core_competencies (subject_id);
CREATE INDEX ix_dict_core_competencies_stage
    ON dict_core_competencies (stage);
CREATE INDEX ix_ingest_batches_status ON ingest_batches (status);
CREATE INDEX ix_raw_questions_batch ON raw_questions (batch_id);
CREATE INDEX ix_raw_questions_status ON raw_questions (status);
CREATE INDEX ix_raw_questions_content_hash ON raw_questions (content_hash);
CREATE INDEX ix_stems_subject ON stems (subject_id);
CREATE INDEX ix_stems_format ON stems (format_id);
CREATE INDEX ix_stems_module ON stems (module_id);
CREATE INDEX ix_stems_deleted ON stems (deleted_at);
CREATE INDEX ix_stem_options_stem ON stem_options (stem_id);
CREATE INDEX ix_stem_exams_exam ON stem_exams (exam_id);
CREATE INDEX ix_questions_stem ON questions (stem_id);
CREATE INDEX ix_questions_difficulty ON questions (difficulty_id);
CREATE INDEX ix_questions_quality ON questions (quality_id);
CREATE INDEX ix_questions_deleted ON questions (deleted_at);
CREATE INDEX ix_question_images_stem ON question_images (stem_id);
CREATE INDEX ix_question_images_question ON question_images (question_id);
CREATE INDEX ix_question_answers_question ON question_answers (question_id);
CREATE INDEX ix_question_solutions_question ON question_solutions (question_id);
CREATE INDEX ix_question_supplements_question ON question_supplements (question_id);
CREATE UNIQUE INDEX ux_question_usage_slot
    ON question_usage (doc_kind, doc_id, position);
CREATE INDEX ix_question_usage_question ON question_usage (question_id);
CREATE INDEX ix_question_tag_states_state ON question_tag_states (state);
CREATE INDEX ix_knowledge_exam_map_exam_point
    ON knowledge_exam_map (exam_point_id);
CREATE INDEX ix_chapter_knowledge_map_knowledge_point
    ON chapter_knowledge_map (knowledge_point_id);
CREATE INDEX ix_knowledge_module_map_knowledge_point
    ON knowledge_module_map (knowledge_point_id);
CREATE INDEX ix_question_exam_map_exam_point
    ON question_exam_map (exam_point_id);
CREATE INDEX ix_question_knowledge_map_knowledge_point
    ON question_knowledge_map (knowledge_point_id);
CREATE INDEX ix_solution_thought_map_thought
    ON solution_thought_map (thought_id);
CREATE INDEX ix_solution_method_map_method
    ON solution_method_map (method_id);
CREATE INDEX ix_solution_competency_map_competency
    ON solution_competency_map (competency_id);

-- 外部内容 FTS5：v18 起题干正文迁到 stems，只索引题干；答案与解析在从表
CREATE VIRTUAL TABLE stems_fts USING fts5(
    stem,
    content = 'stems',
    content_rowid = 'rowid',
    tokenize = 'unicode61'
);

CREATE TRIGGER trg_stems_fts_insert AFTER INSERT ON stems BEGIN
    INSERT INTO stems_fts (rowid, stem)
    VALUES (new.rowid, new.stem);
END;

CREATE TRIGGER trg_stems_fts_delete AFTER DELETE ON stems BEGIN
    INSERT INTO stems_fts (stems_fts, rowid, stem)
    VALUES ('delete', old.rowid, old.stem);
END;

CREATE TRIGGER trg_stems_fts_update AFTER UPDATE OF stem ON stems BEGIN
    INSERT INTO stems_fts (stems_fts, rowid, stem)
    VALUES ('delete', old.rowid, old.stem);
    INSERT INTO stems_fts (rowid, stem)
    VALUES (new.rowid, new.stem);
END;

-- 引用明细自动记账：usage 行增删即同步增减 questions.usage_count，不直接改计数
CREATE TRIGGER trg_question_usage_insert AFTER INSERT ON question_usage BEGIN
    UPDATE questions
    SET usage_count = usage_count + 1
    WHERE id = new.question_id;
END;

CREATE TRIGGER trg_question_usage_delete AFTER DELETE ON question_usage BEGIN
    UPDATE questions
    SET usage_count = usage_count - 1
    WHERE id = old.question_id;
END;

-- 打标状态机初始化：问法落库即进 imported，后续状态由服务层推进
CREATE TRIGGER trg_questions_tag_state_init AFTER INSERT ON questions BEGIN
    INSERT INTO question_tag_states (question_id, state)
    VALUES (new.id, 'imported');
END;

-- [功能注释] 题目的插件私有扩展：按反向域名命名空间 + 点分叶子键逐行落库，
-- 字典/列表层层展开成行，不把复合结构塞进单个 JSON 文本列
CREATE TABLE question_extensions (
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    namespace   TEXT NOT NULL,
    ext_key     TEXT NOT NULL,
    ext_type    TEXT NOT NULL
                CHECK (ext_type IN ('str', 'int', 'float', 'bool', 'null', 'dict', 'list')),
    ext_value   TEXT,
    PRIMARY KEY (question_id, namespace, ext_key)
);

CREATE INDEX ix_question_extensions_ns_key
    ON question_extensions (namespace, ext_key);

-- [功能注释] 旧大纲教材 ID（tb_xxxxxxxx）→ v2 教材主键的最小映射；
-- 三个入口（教材清单 / 大纲树 / 工作区偏好）共用这一份对照
CREATE TABLE legacy_textbook_map (
    legacy_id   TEXT PRIMARY KEY,
    textbook_id INTEGER NOT NULL
                REFERENCES dim_textbooks(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    UNIQUE (textbook_id)
);

-- [功能注释] 题库导入的元信息（来源包名、导入时间等），键值均为文本
CREATE TABLE bank_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- [功能注释] 考点树：同步 / 一轮 / 二轮三棵互不相干的考点树，tree 列区分归属，
-- parent_id 自引用合树；节点只存名称与排序，不把树结构塞进 JSON 文本列
CREATE TABLE exam_focus_nodes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    tree       TEXT NOT NULL
               CHECK (tree IN ('sync', 'round1', 'round2')),
    parent_id  INTEGER REFERENCES exam_focus_nodes(id) ON DELETE CASCADE,
    name       TEXT NOT NULL
               CHECK (length(trim(name)) BETWEEN 1 AND 120),
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE INDEX ix_exam_focus_nodes_tree_parent
    ON exam_focus_nodes (tree, parent_id, sort_order, id);

-- 同一棵树里同一个父节点下不许重名：根节点统一按 parent 0 参与比较
CREATE UNIQUE INDEX ux_exam_focus_nodes_tree_sibling_name
    ON exam_focus_nodes (tree, coalesce(parent_id, 0), name);

PRAGMA user_version = 25;

COMMIT;
