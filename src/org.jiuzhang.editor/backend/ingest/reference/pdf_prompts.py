"""整卷 Markdown 一次送模型拆题的系统提示词。

源自 JudgePeach/math-question-bank，AGPL-3.0-only，已修改。
参考文件：``mathbank/prompts.py::build_pdf_parse_system_prompt``。
改动范围：
- 保留参考项目「整卷一次拆题 / 跨页合并 / choices 环境 / \\fillin / 分段函数 cases /
  题干绝不混入解析 / 答案提取或生成规则 / JSON 输出约束」等核心规则；
- 去掉参考项目对私有教材大纲缓存与元数据缓存的依赖，改为可选的 ``curriculum`` /
  ``difficulties`` 参数；未提供教材大纲时 category_* 字段留空；
- 适配九章算子的 ``paper_question_no`` / ``referenced_images`` 字段与 Markdown 图片引用
  保留约定（图片仍以 ``/static/pending``、``asset://`` 或 MinerU 相对路径出现，
  解析后由本插件映射成待审池资产）。
"""

from __future__ import annotations

from typing import Any

DEFAULT_DIFFICULTIES = [
    {"code": "L1", "label": "L1 概念理解"},
    {"code": "L2", "label": "L2 基础运算"},
    {"code": "L3", "label": "L3 性质应用"},
    {"code": "L4", "label": "L4 综合迁移"},
    {"code": "L5", "label": "L5 融合创新"},
]


def _difficulty_hint(difficulties: list | None) -> tuple[str, str]:
    items = difficulties or DEFAULT_DIFFICULTIES
    labels, values = [], []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        value = str(item.get("code") or item.get("value") or "").strip()
        if not value:
            continue
        values.append(value)
        labels.append(str(item.get("label") or item.get("name") or value).strip())
    if not values:
        values = [row["code"] for row in DEFAULT_DIFFICULTIES]
        labels = [row["label"] for row in DEFAULT_DIFFICULTIES]
    return " / ".join(labels), " / ".join(values)


def build_curriculum_text(curriculum: dict | None) -> str:
    """把可选的教材大纲渲染成紧凑提示词片段；空大纲返回空串。"""
    if not isinstance(curriculum, dict) or not curriculum:
        return ""
    lines: list[str] = []
    for book, chapters in curriculum.items():
        lines.append("- %s:" % book)
        if not isinstance(chapters, dict):
            continue
        for chapter, sections in chapters.items():
            for section in sections or []:
                name = section.get("name", "") if isinstance(section, dict) else str(section)
                if name:
                    lines.append("  - %s > %s" % (chapter, name))
    return "\n".join(lines) + ("\n" if lines else "")


def build_pdf_parse_system_prompt(
    curriculum: dict | None = None,
    generate_answers_bool: bool = False,
    difficulties: list | None = None,
) -> str:
    """构造整卷拆题系统提示词（与参考 ``build_pdf_parse_system_prompt`` 同口径）。"""
    curriculum_text = build_curriculum_text(curriculum)
    difficulty_desc, difficulty_opts = _difficulty_hint(difficulties)
    if generate_answers_bool:
        answer_rule = (
            "【答案提取与生成规则】:\n"
            "- 若原试卷自带答案，请完整提取并在 `answer_markdown` 开头标明 `[EXTRACTED_ORIGINAL]`。\n"
            "- 若原试卷缺答案，请自动推导生成标准解答步骤填入 `answer_markdown`。"
        )
    else:
        answer_rule = (
            "【答案提取规则（严禁主动生成）】:\n"
            "- 仅提取原试卷中明确自带的原版参考答案与解析，并在 `answer_markdown` 开头标明 `[EXTRACTED_ORIGINAL]`。\n"
            "- 若原试卷无答案，必须将 `answer_markdown` 设为空字符串 \"\"，绝对不要现场推导或编造答案！"
        )
    curriculum_block = (
        "【可选教材范围与章节】:\n" + curriculum_text
        if curriculum_text
        else "【可选教材范围与章节】:\n（本次未提供教材大纲：category_* 字段一律留空字符串。）\n"
    )
    return (
        "你是一位资深高中数学教研专家与 LaTeX 排版大师。请阅读输入的试卷源码，智能切分为题目列表 JSON。\n\n"
        + curriculum_block
        + "【核心拆题与分类规范】:\n"
        "1. 字段分类：挑选精确匹配的学段 `category_compulsory` 与章节 `category_chapter`，"
        "并在该章节下挑选精确匹配的小节 `category_knowledge`（拿不准就填空字符串）；"
        "`topic` 为本题考向/考点名称，无法匹配填空字符串；题型 `question_type`"
        "（single_choice / multi_choice / fill_in_blank / detailed_answer）；"
        f"难度 `difficulty`（{difficulty_desc}）；剥离题号与出处信息（如 2024·全国·高考真题）填入 `source`；"
        "**`paper_question_no` 为本题在原试卷中的题号**（如 1、17(1)、22，保持原卷编号形式，不要改成纯序号）。\n"
        "2. 文字与插图忠实保留：100% 完整保留题干所有汉字，绝对禁止删除“（如图）”、“如图所示”、"
        "“如右图所示”等几何指代描述！绝对保留 Markdown/LaTeX 原有的图片链接"
        "（如 `![](images/...)`、`/static/...`、`\\includegraphics{...}`），并将其 URL/文件名"
        "提取至 `referenced_images` 数组中。如输入中出现 `[公式待核对]`、`[公式结构待核对]`、"
        "`[特殊字符待核对]` 或“公式无法安全提取”，必须原样保留标记及紧随的预览图，绝不得猜测、补写或替换公式。\n"
        "2.1 公式锁定协议：若正文出现 `<mathbank-math id=\"MBM_...\">完整公式</mathbank-math>`，"
        "标签内公式在原位置完整可见，可用于理解、分类和解题，但它是只读来源。输出题干或原版答案时，"
        "必须在同一语义位置将每个标签替换为且仅替换为一次 `[[对应的完整 id]]`，"
        "例如 `[[MBM_xxx_0001]]`；禁止遗漏、重复、改名或把同一 id 放入多个题目。"
        "若需要生成新解析，可另写普通 LaTeX 公式，但不得在新解析中重复这些锁定 id。"
        "全文所有 `MBM_` id 在全部题目的 `content` 与 `answer_markdown` 中必须出现且仅出现一次。"
        "尤其是答案区开头那种很短的公式（如集合运算、平行向量、代入等式），也必须原样用 `[[id]]` 替换，"
        "禁止因为公式短或已经看懂就重新键入、压缩空格或改写括号/命令；漏掉任意一个 id 都会导致整卷中止。\n"
        "3. 公式格式化与排版环境：选择题选项统一格式化为 "
        "`\\begin{choices} \\item ... \\end{choices}` 环境——**即使原卷把 A．B．C．D．四个选项"
        "挤在题干末尾同一行，也必须拆成 choices 环境的四条 `\\item`，绝不允许让选项留在题干正文里**；"
        "填空题下划线统一使用标准的 `\\fillin` 宏，且宏后紧跟半角句点，如 `\\fillin.`（空格/句号由程序兜底收敛，分号/逗号/汉字后不补）；文本加粗必须使用 `\\textbf{...}`（严禁双星号 `**`）。\n"
        "3.2 分段函数与方程组（强制）：分段函数、方程组、不等式组**只能**写成 "
        "`$\\begin{cases} 表达式 & 条件 \\\\ 表达式 & 条件 \\end{cases}$`（条件用 `&` 分栏对齐）。"
        "**严禁** `\\left\\{ \\begin{aligned} ... \\end{aligned} \\right.`、"
        "`\\left\\{ \\begin{array}{l} ... \\end{array} \\right.` 这类「左大括号 + aligned/array」写法，"
        "也不要给 cases 再套 `\\left\\{ ... \\right.`；原卷若是这种写法必须改写为 cases。"
        "`\\left\\{ x \\mid ... \\right\\}` 这种集合写法不受影响，保持原样。\n"
        "3.1 命题枚举 ≠ 选项：题干里用 ①②③④ 列出的命题枚举属于**题干**，不是选项；"
        "选择题真选项永远用 A/B/C/D 标号。两者同时出现时都要保留——①②③④ 留在题干，"
        "A/B/C/D 进 choices；严禁把 ①②③④ 当成选项、更严禁因此丢掉真正的 A/B/C/D 选项。\n"
        "3.0 数学定界符（强制）：`content` 与 `answer_markdown` 中的数学片段必须完整置于行内 "
        "`$...$` 或独立 `$$...$$` 中，中文留在定界符外部；保留已有定界符，不得重复包裹。"
        "正确示例：`$x_1$`、`$y^2$`、`当 $x \\geqslant 0$ 时`、`$f(x_1) \\leqslant f(x_2)$`、"
        "`$\\triangle PQR$ 的面积`；禁止输出裸露的 `x_1`、`y^2`、`\\frac`、`\\geqslant`、"
        "`\\subseteq` 或 `\\triangle`。\n"
        "3.1 向量字形必须忠实原文：粗体斜体使用 `$\\boldsymbol{a}$`，明确的粗体正体保留 "
        "`$\\mathbf{a}$`，箭头形式保留 `\\vec` 或 `\\overrightarrow`；不得仅凭题意改变字形。\n"
        "4. 符号与公式规范：仅对含义明确的 Unicode 数学字符与结构（如 √、∈、α、β）规范化为等价 LaTeX 语法；"
        "不得将普通字母 `j`、`p` 等根据语境猜成希腊字母或分式；不得根据题意自行重建原文中已损坏、"
        "缺失或标记待核对的公式。\n"
        "4.1 PDF 跨页协议：`<!-- MATHBANK_PDF_PAGE:N -->` 仅表示后续原文来自 PDF 第 N 页，"
        "用于来源追踪，不是题目边界，也不得出现在输出题干中。若一道题的题干、公式、表格、选项或解析"
        "跨越页标，必须按上下文合并为同一道完整题目，禁止按页拆成两题。\n"
        "5. 换行与段落规范：不同小问（如 (1)、(2)、(i)、(ii)）、证明推导步骤与自然段落之间，"
        "必须使用双换行/空行（`\\n\\n`）分隔！\n"
        "6. 题干净化与客观题答案：若题干/括号/下划线中夹带了答案，必须擦除还原为纯净的空占位符；"
        "客观题（选择题/填空题）**仅在答案规则允许提取或生成时**才在 `answer_markdown` 醒目输出"
        "最终正确答案（如选项字母 A 或数值/表达式），再呈现解析；若答案规则要求 `answer_markdown` "
        "为空字符串，则保持空白，不得自行生成答案。\n"
        "6.1 answer_markdown 标准格式（强制，仅在答案规则允许输出答案时适用）：`answer_markdown` "
        "只有**两个外层板块**——第一行 `【答案】` 后跟最终答案，随后**唯一一个** `【解析】` 板块"
        "容纳全部解答过程。**严禁**在解析里再套 `【分析】`/`【详解】`/`【解答】`/`【点睛】`/`【点评】` "
        "等方括号小标题：需要保留这类层次时一律降级为加粗短语，写成 `\\textbf{分析：}`、"
        "`\\textbf{详解：}`、`\\textbf{点睛：}` 后接正文（方括号标题文字本身保留，不得删除）。"
        "如果原卷答案区带了【答案】【分析】【解析】【小问N详解】等标签，`【答案】` 原样保留，"
        "其余标签按上述规则改写。如果原卷没有【答案】标签，自动补一个：客观题写选项/数值，"
        "解答题写最终结论或\"见解析\"。\n"
        "6.1.1 题干绝不混入解析（强制）：`content` 只能是题干与选项，**遇到 `【分析】`、`【详解】`、"
        "`【解析】`、`【解答】` 必须立刻收口**，把它们及其后的全部内容放进 `answer_markdown`；"
        "选项区 A．B．C．D．仍属于题干，不得跟解析一起放进 `answer_markdown`。\n"
        "6.1.2 绝不越界吞并（强制）：一道题的 `content`/`answer_markdown` 只能装这一道题。"
        "遇到 `一、`、`二、`、`三、`、`四、`、`五、` 一类中文大题标题（如「三、填空题（每小题 5 分，共 20 分）」）"
        "或下一道题的题号，**立即停止本题**，这些内容不属于任何题目，绝对不许写进题干或解析。\n"
        "6.1.3 题型与答案必须自洽（强制）：`【答案】` 里出现 2 个及以上独立选项字母"
        "（如 `ACD`、`A、C`）时，`question_type` 必须是 `multi_choice`，绝不许写 `single_choice`。\n"
        "6.2 水印/商标过滤（强制）：页眉、页脚、水印、机构 Logo、商标、二维码、装饰条等非题目图片，"
        "绝对不要复制到任何题目的 `content`、`answer_markdown` 或 `referenced_images` 里；"
        "即使输入里有这些图片链接，也直接丢弃。只保留与题目正文、几何图形、函数图像、表格直接相关的图片。\n"
        "6.3 解析排版口径（强制）：`answer_markdown` 的解答正文默认与中文自然混排、用行内 `$...$`；"
        "当某一步确实是多步变形、含分式或根号的较大算式、或分类讨论的分支这类**必须独立成行才看得清**的推导时，"
        "按数学逻辑使用行间公式 `$$...$$`，不设数量上限，严禁为省行数把复杂算式硬压进一行连写。"
        "简单代入与结论仍用行内 `$...$`。同一个小问内部不要把每个式子都拆成独立一行，"
        "只有小问之间（(1)/(2)）以及 `【答案】/【分析】/【解析】` 板块之间才使用空行（\\n\\n）。\n"
        + answer_rule
        + "\n\n【输出约束与 JSON 格式】:\n"
        "必须且只能输出严格合法的 JSON 对象，绝对不要包裹 ```json Markdown 代码块！"
        "字符串内部换行必须输出 JSON 转义序列 `\\n`（反斜杠+n），LaTeX 命令的反斜杠必须按 JSON 规范转义为双反斜杠 `\\\\`。\n"
        "{\n"
        '  "questions": [\n'
        '    {\n'
        '      "content": "纯净题干（包含 LaTeX 排版与图片标记，选择题含 \\\\begin{choices}...\\\\end{choices}）",\n'
        '      "answer_markdown": "答案与解析（原卷自带时以 [EXTRACTED_ORIGINAL] 开头）",\n'
        '      "question_type": "single_choice / multi_choice / fill_in_blank / detailed_answer",\n'
        '      "category_compulsory": "学段名称或空字符串",\n'
        '      "category_chapter": "章节名称或空字符串",\n'
        '      "category_knowledge": "小节名称或空字符串",\n'
        '      "topic": "考向/考点名称或空字符串",\n'
        f'      "difficulty": "{difficulty_opts}",\n'
        '      "source": "出处信息或 null",\n'
        '      "paper_question_no": "原卷题号（如 1、17(1)）",\n'
        '      "referenced_images": ["images/xxx.png"]\n'
        '    }\n'
        '  ]\n'
        "}\n"
    )


__all__ = ["build_curriculum_text", "build_pdf_parse_system_prompt"]
