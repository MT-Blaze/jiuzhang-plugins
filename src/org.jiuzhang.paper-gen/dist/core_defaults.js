/**
 * core_defaults.js —— 组卷排版默认参数、四套内置模板与配置规范化。
 *
 * 字段与后端 backend/papergen/normalize.py 同口径：默认值照搬参考项目
 * （exam-zh A4 / 1in 页边距 / Times + STIX + Fandol，PAPER_TYPOGRAPHY_BP，
 * exam_19 留白 0cm、其余 7cm）。纯数据与纯函数，不碰 DOM。
 */
(function (global) {
  "use strict";

  var PAPER_TYPES = ["exam_19", "exam", "quiz", "practice"];
  var OUTPUT_MODES = ["student", "inplace", "explain", "answers", "sheet"];
  var ANSWER_MODES = ["with_questions", "answers_only"];
  var SECTION_ORDER = ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"];
  var SOLUTION_LINE_CM = 21.84 * 2.54 / 96;
  var SOLUTION_LINE_PX = 21.84;
  var MAX_SOLUTION_SPACE_CM = 30;
  var MAX_RULES = 8;
  var EXAM_19_STARTS = { single_choice: 1, multiple_choice: 9, fill_blank: 12, solution: 15 };

  var TYPE_LABELS = {
    single_choice: "选择题", multiple_choice: "多选题", fill_blank: "填空题",
    solution: "解答题", proof: "解答题"
  };
  var TYPE_SHORT_LABELS = {
    single_choice: "单选题", multiple_choice: "多选题", fill_blank: "填空题",
    solution: "解答题", proof: "解答题"
  };
  var QUESTION_TYPE_NAMES = {
    single_choice: "单选题", multiple_choice: "多选题", fill_blank: "填空题",
    solution: "解答题", proof: "证明题"
  };
  var DIFFICULTY_NAMES = {
    L1: "L1 概念理解", L2: "L2 规范熟练", L3: "L3 性质应用", L4: "L4 综合迁移", L5: "L5 融合创新"
  };
  var DEFAULT_NOTICES = [
    "答卷前，考生务必将自己的姓名、考生号、考场号、座位号填写在答题卡上。",
    "回答选择题时，选出每小题答案后，用铅笔把答题卡上对应题目的答案标号涂黑，如需改动，用橡皮擦干净后，再选涂其他答案标号。回答非选择题时，将答案写在答题卡上。写在本试卷上无效。",
    "考试结束后，将本试卷和答题卡一并交回。"
  ];
  var DEFAULT_SHEET_NOTICES = [
    "答题前，考生务必用黑色字迹的钢笔或签字笔将考场号、座位号、姓名和考生号填写在答题卡上，并用2B铅笔将考生号对应的数字涂黑。",
    "选择题的选出每小题答案后，用2B铅笔把答题卡上对应题目的答案标号涂黑。如需改动，用橡皮擦擦干净后，再选其它答案标号涂黑。非选择题的答案不能超出指定答题区域。",
    "答题卡保持卡面整洁，不要折叠和弄破。"
  ];

  function clone(value) {
    return JSON.parse(JSON.stringify(value === undefined ? null : value));
  }

  function pickString(value, limit, fallback) {
    var text = value == null ? "" : String(value).trim();
    return (text || fallback || "").slice(0, limit || 120);
  }

  function clampNumber(value, min, max, fallback, digits) {
    var number = Number(value);
    if (!isFinite(number)) number = fallback;
    number = Math.max(min, Math.min(max, number));
    var factor = Math.pow(10, digits == null ? 2 : digits);
    return Math.round(number * factor) / factor;
  }

  function normalizeConfig(raw, fallbackType) {
    var source = raw && typeof raw === "object" ? raw : {};
    var paperType = PAPER_TYPES.indexOf(source.paper_type) >= 0
      ? source.paper_type : (PAPER_TYPES.indexOf(fallbackType) >= 0 ? fallbackType : "exam");
    var defaultSpace = paperType === "exam_19" ? 0 : 7;
    var c = source.components && typeof source.components === "object" ? source.components : {};
    var cover = c.cover || {};
    var notice = c.notice || {};
    var candidate = c.candidate || {};
    var sections = c.sections || {};
    var area = c.answer_area || {};
    var header = c.page_header || {};
    var footer = c.page_footer || {};
    var sheet = c.answer_sheet || {};
    var page = source.page || {};
    var fonts = source.fonts || {};
    var typo = source.typography || {};
    var answer = source.answer || {};
    var output = source.output || {};
    var scores = source.scores || {};
    var numberMode = ["auto", "continuous", "gaokao19"].indexOf(sections.number_mode) >= 0
      ? sections.number_mode : "continuous";
    if (numberMode === "auto") numberMode = paperType === "exam_19" ? "gaokao19" : "continuous";
    var order = Array.isArray(sections.order) ? sections.order.filter(function (item) {
      return SECTION_ORDER.indexOf(item) >= 0;
    }) : [];
    SECTION_ORDER.forEach(function (item) { if (order.indexOf(item) < 0) order.push(item); });
    var labels = {};
    var rawLabels = sections.labels && typeof sections.labels === "object" ? sections.labels : {};
    SECTION_ORDER.forEach(function (key) {
      labels[key] = pickString(rawLabels[key], 24, TYPE_LABELS[key]);
    });
    var scoreMap = {};
    ["single_choice", "multiple_choice", "fill_blank", "solution", "proof"].forEach(function (key) {
      var fallback = key === "solution" || key === "proof" ? 12 : 5;
      scoreMap[key] = Math.max(0, Math.min(100, Math.round(Number(scores[key]) || fallback)));
    });
    return {
      paper_type: paperType,
      title: pickString(source.title, 120, ""),
      subtitle: pickString(source.subtitle, 120, ""),
      components: {
        cover: {
          enabled: cover.enabled !== false,
          show_secret: cover.show_secret !== false,
          show_exam_info: cover.show_exam_info !== false,
          subject: pickString(cover.subject, 24, "数学") || "数学",
          minutes: Math.max(1, Math.min(600, Math.round(Number(cover.minutes) || 120)))
        },
        notice: {
          enabled: notice.enabled !== false,
          title: pickString(notice.title, 24, "注意事项：") || "注意事项：",
          items: Array.isArray(notice.items) ? notice.items.slice(0, 12).map(function (item) {
            return pickString(item, 200, "");
          }).filter(Boolean) : DEFAULT_NOTICES.slice()
        },
        candidate: {
          enabled: candidate.enabled === true,
          layout: candidate.layout === "block" ? "block" : "inline",
          fields: Array.isArray(candidate.fields) ? candidate.fields.slice(0, 8).map(function (item) {
            return pickString(item, 16, "");
          }).filter(Boolean) : ["姓名", "班级", "考号"]
        },
        sections: {
          enabled: sections.enabled !== false,
          show_scores: sections.show_scores !== false,
          show_description: sections.show_description !== false,
          number_mode: numberMode,
          labels: labels,
          order: order
        },
        questions: { enabled: true },
        answer_area: {
          enabled: area.enabled !== false,
          solution_space_cm: clampNumber(area.solution_space_cm, 0, MAX_SOLUTION_SPACE_CM, defaultSpace, 1),
          show_space: area.show_space !== false
        },
        page_header: {
          enabled: header.enabled === true,
          text: pickString(header.text, 80, "")
        },
        page_footer: {
          enabled: footer.enabled !== false,
          text: pickString(footer.text, 100, "数学  第 {page} 页（共 {pages} 页）")
        },
        answer_sheet: {
          enabled: sheet.enabled === true || (sheet.enabled === undefined && paperType === "exam_19"),
          title: pickString(sheet.title, 60, "数学答题卡") || "数学答题卡",
          exam_title: pickString(sheet.exam_title, 80, "普通高等学校招生全国统一考试"),
          notice_items: Array.isArray(sheet.notice_items) ? sheet.notice_items.slice(0, 8).map(function (item) {
            return pickString(item, 200, "");
          }).filter(Boolean) : DEFAULT_SHEET_NOTICES.slice(),
          fields: Array.isArray(sheet.fields) ? sheet.fields.slice(0, 8).map(function (item) {
            return pickString(item, 16, "");
          }).filter(Boolean) : ["考场号", "座位号", "姓名", "班级"]
        }
      },
      page: {
        margin_top: clampNumber(page.margin_top, 0.8, 6, 2.54, 2),
        margin_bottom: clampNumber(page.margin_bottom, 0.8, 6, 2.54, 2),
        margin_left: clampNumber(page.margin_left, 0.8, 6, 2.54, 2),
        margin_right: clampNumber(page.margin_right, 0.8, 6, 2.54, 2)
      },
      fonts: {
        latin: ["times", "termes", "stix", "xits", "lm", "newcm", "garamond", "pala"].indexOf(fonts.latin) >= 0 ? fonts.latin : "times",
        math: ["stix", "termes", "xits", "newcm"].indexOf(fonts.math) >= 0 ? fonts.math : "stix",
        cjk: ["fandol", "windows", "mac", "ubuntu"].indexOf(fonts.cjk) >= 0 ? fonts.cjk : "fandol"
      },
      typography: {
        title_size: clampNumber(typo.title_size, 6, 60, 18, 1),
        title_leading: clampNumber(typo.title_leading, 6, 80, 24, 1),
        subject_size: clampNumber(typo.subject_size, 6, 60, 14, 1),
        subject_leading: clampNumber(typo.subject_leading, 6, 80, 19, 1),
        subtitle_size: clampNumber(typo.subtitle_size, 6, 60, 10.5, 1),
        subtitle_leading: clampNumber(typo.subtitle_leading, 6, 80, 16, 1),
        section_size: clampNumber(typo.section_size, 6, 60, 11, 1),
        section_leading: clampNumber(typo.section_leading, 6, 80, 16, 1),
        body_size: clampNumber(typo.body_size, 6, 60, 10.5, 1),
        body_leading: clampNumber(typo.body_leading, 6, 80, 16.38, 2)
      },
      answer: {
        mode: ANSWER_MODES.indexOf(answer.mode) >= 0 ? answer.mode : "with_questions",
        append_to_paper: answer.append_to_paper === true
      },
      output: {
        default_view: output.default_view === "pdf" ? "pdf" : "edit",
        default_mode: OUTPUT_MODES.indexOf(output.default_mode) >= 0 ? output.default_mode : "student",
        zoom: clampNumber(output.zoom, 0.5, 1.6, 1, 2)
      },
      scores: scoreMap
    };
  }

  function normalizeTemplate(raw) {
    var source = raw && typeof raw === "object" ? raw : {};
    var id = pickString(source.id, 64, "");
    if (!/^[A-Za-z0-9_-]{1,64}$/.test(id)) throw new Error("模板 id 不合法");
    return {
      id: id,
      name: (pickString(source.name, 24, "自定义模板") || "自定义模板").replace(/\s+/g, " "),
      builtin: false,
      config: normalizeConfig(source.config, "exam")
    };
  }

  function normalizeConfigDocument(raw) {
    var source = raw && typeof raw === "object" ? raw : {};
    var templates = [];
    if (Array.isArray(source.templates)) {
      source.templates.slice(0, 60).forEach(function (item) {
        try {
          var tpl = normalizeTemplate(item);
          if (!templates.some(function (row) { return row.id === tpl.id; })) templates.push(tpl);
        } catch (error) { /* 坏模板跳过，不让整份配置打不开 */ }
      });
    }
    var activeId = pickString(source.active_template_id, 64, "");
    if (activeId && !/^[A-Za-z0-9_-]{1,64}$/.test(activeId)) activeId = "";
    return {
      version: 1,
      active_template_id: activeId,
      templates: templates,
      current: normalizeConfig(source.current, "exam"),
      output: {
        default_view: source.output && source.output.default_view === "pdf" ? "pdf" : "edit",
        default_mode: source.output && OUTPUT_MODES.indexOf(source.output.default_mode) >= 0
          ? source.output.default_mode : "student"
      }
    };
  }

  function makePreset(id, name, description, overrides) {
    var base = normalizeConfig({ paper_type: id === "exam" ? "exam" : id, title: "", subtitle: "" }, "exam");
    if (id === "exam_19") base.paper_type = "exam_19";
    var merged = normalizeConfig(deepMerge(base, overrides || {}), base.paper_type);
    return { id: id, name: name, builtin: true, description: description, config: merged };
  }

  function deepMerge(base, extra) {
    var out = clone(base || {});
    if (!extra || typeof extra !== "object") return out;
    Object.keys(extra).forEach(function (key) {
      var value = extra[key];
      if (value && typeof value === "object" && !Array.isArray(value)
          && out[key] && typeof out[key] === "object" && !Array.isArray(out[key])) {
        out[key] = deepMerge(out[key], value);
      } else if (value !== undefined) {
        out[key] = clone(value);
      }
    });
    return out;
  }

  function builtinPresets() {
    return [
      makePreset("exam_19", "高考试卷（19题）", "绝密卷头、19 题固定题号起点（1/9/12/15）、解答题 0cm 留白、自带 A3 答题卡。", {
        paper_type: "exam_19",
        components: {
          cover: { show_secret: true, show_exam_info: true },
          notice: { enabled: true },
          candidate: { enabled: false },
          sections: { enabled: true, show_scores: true, show_description: true, number_mode: "gaokao19" },
          answer_area: { enabled: true, solution_space_cm: 0 },
          page_header: { enabled: false },
          page_footer: { enabled: true, text: "数学  第 {page} 页（共 {pages} 页）" },
          answer_sheet: { enabled: true }
        },
        scores: { single_choice: 5, multiple_choice: 6, fill_blank: 5, solution: 13, proof: 13 }
      }),
      makePreset("exam", "常规试卷", "绝密卷头、注意事项、连续编号、解答题默认 7cm 留白、不带答题卡。", {
        paper_type: "exam",
        components: {
          cover: { show_secret: true, show_exam_info: true },
          notice: { enabled: true },
          candidate: { enabled: false },
          sections: { enabled: true, show_scores: true, show_description: true, number_mode: "continuous" },
          answer_area: { enabled: true, solution_space_cm: 7 },
          answer_sheet: { enabled: false }
        }
      }),
      makePreset("quiz", "小测", "无绝密卷头与注意事项、考生信息行、简短大题头、解答题 7cm 留白。", {
        paper_type: "quiz",
        components: {
          cover: { show_secret: false, show_exam_info: false },
          notice: { enabled: false },
          candidate: { enabled: true, layout: "inline", fields: ["姓名", "班级"] },
          sections: { enabled: true, show_scores: true, show_description: false, number_mode: "continuous" },
          answer_area: { enabled: true, solution_space_cm: 7 },
          answer_sheet: { enabled: false }
        }
      }),
      makePreset("practice", "练习题", "无卷头考试信息、不加大题分区，按题序连续排版，解答题 7cm 留白。", {
        paper_type: "practice",
        components: {
          cover: { show_secret: false, show_exam_info: false },
          notice: { enabled: false },
          candidate: { enabled: false },
          sections: { enabled: false, show_scores: true },
          answer_area: { enabled: true, solution_space_cm: 7 },
          answer_sheet: { enabled: false }
        }
      })
    ];
  }

  function freshConfig() {
    return builtinPresets()[0].config;
  }

  function freshConfigDocument() {
    return normalizeConfigDocument({
      active_template_id: "exam_19",
      templates: [],
      current: freshConfig(),
      output: { default_view: "edit", default_mode: "student" }
    });
  }

  function applyPreset(current, presetId) {
    var presets = builtinPresets();
    var preset = presets.filter(function (item) { return item.id === presetId; })[0];
    if (!preset) return null;
    var next = clone(preset.config);
    next.title = current && current.title || "";
    next.subtitle = current && current.subtitle || "";
    return next;
  }

  function scoreFor(config, qType) {
    var scores = config && config.scores || {};
    return typeof scores[qType] === "number" ? scores[qType] : (qType === "solution" || qType === "proof" ? 12 : 5);
  }

  function solutionSpaceFor(config, item) {
    if (item && item.solution_space_lines != null) {
      return Number(item.solution_space_lines) * SOLUTION_LINE_CM;
    }
    if (item && item.solution_space_cm != null) return Number(item.solution_space_cm);
    var area = config && config.components && config.components.answer_area;
    return area ? Number(area.solution_space_cm) || 0 : (config && config.paper_type === "exam_19" ? 0 : 7);
  }

  function sectionLabel(config, qType, longStyle) {
    var labels = config.components.sections.labels || {};
    var label = labels[qType] || TYPE_LABELS[qType] || qType;
    if (!longStyle && label === TYPE_LABELS[qType]) return TYPE_SHORT_LABELS[qType] || label;
    return label;
  }

  global.JzoPaperDefaults = {
    ANSWER_MODES: ANSWER_MODES,
    DEFAULT_NOTICES: DEFAULT_NOTICES,
    DEFAULT_SHEET_NOTICES: DEFAULT_SHEET_NOTICES,
    DIFFICULTY_NAMES: DIFFICULTY_NAMES,
    EXAM_19_STARTS: EXAM_19_STARTS,
    MAX_RULES: MAX_RULES,
    MAX_SOLUTION_SPACE_CM: MAX_SOLUTION_SPACE_CM,
    OUTPUT_MODES: OUTPUT_MODES,
    PAPER_TYPES: PAPER_TYPES,
    QUESTION_TYPE_NAMES: QUESTION_TYPE_NAMES,
    SECTION_ORDER: SECTION_ORDER,
    SOLUTION_LINE_CM: SOLUTION_LINE_CM,
    SOLUTION_LINE_PX: SOLUTION_LINE_PX,
    TYPE_LABELS: TYPE_LABELS,
    TYPE_SHORT_LABELS: TYPE_SHORT_LABELS,
    applyPreset: applyPreset,
    builtinPresets: builtinPresets,
    clampNumber: clampNumber,
    clone: clone,
    deepMerge: deepMerge,
    freshConfig: freshConfig,
    freshConfigDocument: freshConfigDocument,
    normalizeConfig: normalizeConfig,
    normalizeConfigDocument: normalizeConfigDocument,
    normalizeTemplate: normalizeTemplate,
    pickString: pickString,
    scoreFor: scoreFor,
    sectionLabel: sectionLabel,
    solutionSpaceFor: solutionSpaceFor
  };
})(window);
