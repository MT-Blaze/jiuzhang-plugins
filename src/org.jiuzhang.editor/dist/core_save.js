/**
 * core_save.js —— plugin.js 的「落库」小节抽出来的独立模块
 * （PLUGIN_SPEC §2.8.1：任何插件 JS 单文件不超过 1000 行）。
 *
 * 依赖一律由 create(deps) 交进来，模块不认全局、也不碰宿主 DOM。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var coreState = deps.coreState;
    var DIFFICULTY_VALUES = coreState.DIFFICULTY_VALUES;
    var DRAFT_META_KEY = coreState.DRAFT_META_KEY;
    var OPTION_KEYS = coreState.OPTION_KEYS;
    var STEM_MAX = coreState.STEM_MAX;
    var POINT_LIMIT = coreState.POINT_LIMIT;
    var TYPE_VALUES = coreState.TYPE_VALUES;
    var defaultEntry = deps.defaultEntry;
    var defaultsOf = deps.defaultsOf;
    var dock = deps.dock;
    var hostCall = deps.hostCall;
    var keepExtensions = deps.keepExtensions;
    var markDirty = deps.markDirty;
    var panel = coreState.panel;
    var panelSay = deps.panelSay;
    var parseExamSource = deps.parseExamSource;
    var pushReceipt = deps.pushReceipt;
    var queueWorklistSave = deps.queueWorklistSave;
    var state = coreState.state;
    var metricsEl = deps.dom.metricsEl;
    var panelMetricsEl = deps.dom.panelMetricsEl;
    var panelStatusEl = deps.dom.panelStatusEl;
    var panelMetaGradeEl = deps.dom.panelMetaGradeEl;
    var panelMetaSubjectEl = deps.dom.panelMetaSubjectEl;
    var panelMetaExamTypeEl = deps.dom.panelMetaExamTypeEl;
    var panelMetaExamLevelEl = deps.dom.panelMetaExamLevelEl;
    var panelMetaMonthEl = deps.dom.panelMetaMonthEl;
    var panelMetaMockRoundEl = deps.dom.panelMetaMockRoundEl;
    var panelMetaSemesterEl = deps.dom.panelMetaSemesterEl;
    var savedEl = deps.dom.savedEl;

  // ---------- 落库（辅助栏发起；命令面走同一份实现，绝不让两处各写一套） ----------
  var metaTimer = 0;

  /** 契约的学校主键：school_id / school_ids 只收 sch_ 形状，别的值写进去会被底座判不合规。 */
  var SCHOOL_ID_RE = /^sch_[A-Za-z0-9_-]{4,40}$/;

  /** 窄口径取字：null / 对象一律当空串，只认字符串与数字，前后空白去掉。 */
  function textOf(value) {
    var type = typeof value;
    if (type !== "string" && type !== "number") return "";
    return String(value).trim();
  }

  /** 缺值/坏值兜底中性档 L3；精简测试只给单档字典时退回该档。 */
  function fallbackDifficulty() {
    if (global.JzoEditorRules) return global.JzoEditorRules.fallbackDifficulty(DIFFICULTY_VALUES);
    if (DIFFICULTY_VALUES.indexOf("L3") >= 0) return "L3";
    return DIFFICULTY_VALUES[0] || "";
  }

  /** 难度 code 只按 dict_difficulties 校验；字典未到时先原样保留，别把 L5 改成 L1。 */
  function difficultyCode(value) {
    var code = String(value == null ? "" : value).trim().slice(0, 8);
    if (!code) return fallbackDifficulty();
    if (!DIFFICULTY_VALUES.length || DIFFICULTY_VALUES.indexOf(code) >= 0) return code;
    return fallbackDifficulty();
  }

  // ---------- 3.0 两层字段：题干引用 / 问法 / 小问序号 / 模块 ----------

  /** stem_key 的形状：s_ + 8–64 位 [A-Za-z0-9_-]（契约 STEM_KEY_RE）。由题目 id 派生。 */
  function stemKeyOf(value) {
    var raw = String(value == null ? "" : value).replace(/^[qp]_/, "");
    raw = raw.replace(/[^A-Za-z0-9_-]/g, "").slice(0, 64);
    if (!raw) raw = "00000000";
    if (raw.length < 8) raw = (raw + "00000000").slice(0, 8);
    return "s_" + raw;
  }

  /** 新题 id 由引擎签发：先按草稿里现有的题号派生，读回已有 stem_key 时原样沿用。 */
  function stemKeyFor(item, meta) {
    var stored = meta && typeof meta.stem_key === "string" ? meta.stem_key.trim() : "";
    if (/^s_[A-Za-z0-9_-]{8,64}$/.test(stored)) return stored;
    var candidates = [
      item && item.savedId,
      item && item.question && item.question.id,
      item && item.key
    ];
    for (var index = 0; index < candidates.length; index += 1) {
      var value = String(candidates[index] == null ? "" : candidates[index]);
      if (value) return stemKeyOf(value);
    }
    return stemKeyOf("");
  }

  /** prompt：问法文字；单问法题按契约允许空串，多小问时由老师填这一问的问法。 */
  function promptOf(value) {
    return String(value == null ? "" : value).trim().slice(0, 5000);
  }

  /** ordinal：第几小问，契约 1–99；没填就是单问法 1。 */
  function ordinalOf(value) {
    var raw = String(value == null ? "" : value).trim();
    if (!raw) return 1;
    var number = Math.floor(Number(raw));
    if (!isFinite(number) || number < 1 || number > 99) return 1;
    return number;
  }

  /** 小问序号/共几问的输入校验：空着算合法（按单问法 1），填了就必须是 1–99 的整数。 */
  function ordinalInputOk(value) {
    var raw = String(value == null ? "" : value).trim();
    if (!raw) return true;
    if (!/^\d{1,2}$/.test(raw)) return false;
    var number = Number(raw);
    return number >= 1 && number <= 99;
  }

  function moduleCodeOf(value) {
    return String(value == null ? "" : value).trim().slice(0, 64);
  }

  function lettersFrom(text, type) {
    var letters = String(text == null ? "" : text).toUpperCase().replace(/[^A-H]/g, "");
    var unique = [];
    for (var index = 0; index < letters.length; index += 1) {
      if (unique.indexOf(letters.charAt(index)) < 0) unique.push(letters.charAt(index));
    }
    return type === "single_choice" ? unique.slice(0, 1) : unique.slice(0, 8);
  }

  /**
   * 答案正文的机械口径（与后端 answer_extract 同源）：选择题按字母，其余按
   * content / final。只用来比「这次存的答案跟上次是不是同一颗」，不参与落库。
   */
  function answerTextOf(answer) {
    if (answer == null) return "";
    if (typeof answer === "string") return answer.trim();
    if (typeof answer !== "object") return String(answer).trim();
    var keys = Array.isArray(answer.choice_keys) ? answer.choice_keys : [];
    var letters = [];
    keys.forEach(function (key) {
      var one = String(key == null ? "" : key).trim();
      if (one) letters.push(one.toUpperCase());
    });
    if (letters.length) return letters.join("");
    var value = answer.content != null ? answer.content : answer.final;
    return String(value == null ? "" : value).trim();
  }

  /**
   * 这次保存要不要作废来源标记（2026-12-08 主公裁，判据不新增字段）：
   * 答案内容与上次存的不一样，且这次不是 AI 写回 —— 老师手工改过答案，原来的
   * 「解析抽 / AI 推算」已经说不清这一颗的来历，删掉标记回到「未知」。
   * 「AI 写回」看 item.source 与 item.aiSource 是否相等：AI 落地那一刻两者相同，
   * 老师一动源码就不再相同。
   */
  function answerSourceStale(item, doc) {
    if (!item || !item.question) return false;
    if (item.aiSource != null && String(item.source || "") === String(item.aiSource)) {
      return false;
    }
    var own = (item.question.extensions || {})["org.jiuzhang.editor"];
    if (!own || typeof own !== "object" || !own.answer_from) return false;
    return answerTextOf(item.question.answer) !== answerTextOf(doc.answer);
  }

  /** 元数据只认宿主代持的草稿；两帧谁先写都无所谓，读的时候都是同一份。 */
  function metaFor(item, override) {
    var stored = panel.meta[item.key] || {};
    var meta = {};
    // 草稿里没有这一题时，用题目自己的默认值打底：自动存草稿是「静默」的动作，
    // 绝不能顺手把年级与来源抹掉——老师没碰过表单不等于他不要这些。
    var fallback = defaultEntry({ defaults: defaultsOf(item) });
    Object.keys(fallback).forEach(function (key) { meta[key] = fallback[key]; });
    var taxonomy = (item.question || {}).taxonomy || {};
    meta.knowledge_point_ids = Array.isArray(taxonomy.knowledge_point_ids)
      ? taxonomy.knowledge_point_ids.slice(0, POINT_LIMIT) : [];
    // 胶囊显示中文名：名称映射随题目回显，缺失时才退回 code。
    meta.knowledge_names = Object.assign({}, taxonomy.knowledge_names || {});
    Object.keys(stored).forEach(function (key) { meta[key] = stored[key]; });
    // 浏览器草稿可能早于服务端/AI 元数据回填与 AI 识别写落盘：草稿里还是空模块/空知识点，
    // 题目文档却已有值时，以题目文档为准，避免旧草稿把已标好的元数据洗掉。
    var extEditor = ((item.question || {}).extensions || {})["org.jiuzhang.editor"] || {};
    if (!textOf(meta.module_code) && textOf(fallback.module_code)) {
      meta.module_code = fallback.module_code;
      if (!textOf(meta.module_source) && textOf(extEditor.module_source)) {
        meta.module_source = extEditor.module_source;
      }
    }
    var fallbackIds = Array.isArray(fallback.knowledge_point_ids)
      ? fallback.knowledge_point_ids : [];
    var storedIds = Array.isArray(meta.knowledge_point_ids) ? meta.knowledge_point_ids : [];
    if (!storedIds.length && fallbackIds.length) {
      meta.knowledge_point_ids = fallbackIds.slice(0, POINT_LIMIT);
      if (!meta.knowledge_names || !Object.keys(meta.knowledge_names).length) {
        meta.knowledge_names = Object.assign({}, fallback.knowledge_names || {});
      }
    }
    if (override) Object.keys(override).forEach(function (key) { meta[key] = override[key]; });
    return meta;
  }

  function questionFromParsed(item, parsed, meta) {
    var question = item.question || {};
    var type = TYPE_VALUES.indexOf(meta.type) >= 0 ? meta.type : parsed.type;
    var parsedChoice = parsed.type === "single_choice" || parsed.type === "multiple_choice";
    // 源码已经明确读出选择题（有 \begin{choices} 或题干作答位）时，占位题沿用的旧
    // 元数据 solution/fill_blank 不许把它盖回解答题，否则选项会被整体丢掉。
    if (parsedChoice && !(type === "single_choice" || type === "multiple_choice")) {
      type = parsed.type;
    }
    // 题型双重判定（标题优先、答案字母数兜底）：源码已判为多选时，旧的 single_choice
    // 元数据不许把两个以上答案字母截成一个——那正是多选被录成单选的病根。
    if (type === "single_choice" && parsed.type === "multiple_choice") type = "multiple_choice";
    var doc = {
      schema_version: "2.0",
      type: type,
      stem: parsed.stem,
      // 3.0 根字段：题干引用 / 问法 / 小问序号（旧 2.0 文档里可选，写库端归一后必填）。
      stem_key: stemKeyFor(item, meta),
      prompt: promptOf(meta.prompt),
      ordinal: ordinalOf(meta.ordinal)
    };
    var isChoice = type === "single_choice" || type === "multiple_choice";
    if (isChoice) {
      var baseOptions = Array.isArray(question.options) ? question.options : [];
      var knownImages = Array.isArray(question.images) ? question.images : [];
      var knownImageById = {};
      knownImages.forEach(function (image) {
        if (image && image.id) knownImageById[String(image.id)] = image;
      });
      var safeOptionUri = function (image) {
        if (!image || typeof image !== "object") return "";
        var candidates = [image.tikz_uri, image.uri, image.path];
        for (var i = 0; i < candidates.length; i++) {
          var candidate = String(candidates[i] == null ? "" : candidates[i]).trim();
          if (!candidate) continue;
          if (candidate.indexOf("/static/uploads/") === 0 || candidate.indexOf("/static/pending/") === 0
              || candidate.indexOf("/static/pool/") === 0 || candidate.indexOf("/static/icons/") === 0
              || candidate.indexOf("/static/assets/") === 0
              || (candidate.indexOf("asset://") === 0 && candidate.length > 8)) return candidate;
        }
        return "";
      };
      var imageIdForUri = function (uri) {
        var wanted = String(uri || "").trim();
        if (!wanted) return "";
        for (var i = 0; i < knownImages.length; i++) {
          var image = knownImages[i];
          if (!image || !image.id) continue;
          if (safeOptionUri(image) === wanted) return String(image.id);
        }
        return "";
      };
      if (parsed.choices.length || !baseOptions.length) {
        doc.options = parsed.choices.map(function (content, position) {
          var key = OPTION_KEYS[position] || "A";
          var rawContent = String(content == null ? "" : content);
          var foundIds = [];
          rawContent = rawContent.replace(/!\[[^\]]*\]\(\s*([^)]*?)\s*\)/g, function (whole, uri) {
            var id = imageIdForUri(uri);
            if (!id) return whole;
            if (foundIds.indexOf(id) < 0) foundIds.push(id);
            return "";
          }).trim();
          var option = { key: key, content: rawContent };
          // 源码里出现的选项图地址转回 image_ids；没有地址的旧识别图继续按标号继承。
          var base = baseOptions.filter(function (candidate) {
            return candidate && String(candidate.key || "").toUpperCase() === key;
          })[0] || baseOptions[position];
          var baseIds = base && Array.isArray(base.image_ids) ? base.image_ids : [];
          var legacyIds = baseIds.filter(function (id) {
            return !safeOptionUri(knownImageById[String(id)]);
          });
          var mergedIds = foundIds.concat(legacyIds.filter(function (id) {
            return foundIds.indexOf(id) < 0;
          }));
          if (mergedIds.length) {
            option.image_ids = mergedIds.slice(0, 4);
          }
          return option;
        });
      } else {
        // 识别结果带了选项配图但源码还没拆出 choices 时，保留已同步的选项而不是让
        // 受管键 options 被空重建覆盖删掉。
        doc.options = baseOptions.map(function (option) {
          return Object.assign({}, option);
        });
      }
    }
    var letters = lettersFrom(parsed.answer, type);
    if (isChoice) {
      // 自动切题先出选项、答案留给老师补：空 choice_keys 过不了契约（至少一项），
      // 这种时候干脆不带 answer——保存/入库允许空答案，等老师补或由 AI 解析补。
      if (letters.length) {
        doc.answer = { kind: "choice", choice_keys: letters, final: letters.join("") };
      }
    } else {
      var value = String(parsed.answer == null ? "" : parsed.answer);
      doc.answer = { kind: type === "fill_blank" ? "expression" : "text", content: value, final: value };
    }
    var parsedSolutions = (Array.isArray(parsed.solutions) ? parsed.solutions : [])
      .filter(function (entry) {
        return entry && typeof entry === "object"
          && String(entry.content == null ? "" : entry.content).trim();
      })
      .map(function (entry, position) {
        var title = String(entry.title == null ? "" : entry.title).trim().slice(0, 80);
        var item = {
          content: String(entry.content).trim(),
          is_primary: position === 0
        };
        if (title) item.title = title;
        return item;
      });
    if (parsedSolutions.length) {
      doc.solution = parsedSolutions[0].content;
      if (parsedSolutions.length > 1 || parsedSolutions[0].title) {
        doc.solutions = parsedSolutions;
      }
    } else if (parsed.analysis) {
      doc.solution = parsed.analysis;
    }
    doc.difficulty = difficultyCode(meta.difficulty);
    if (meta.grade) doc.grade = String(meta.grade).trim().slice(0, 20);
    var taxonomy = {};
    ["textbook", "chapter", "section"].forEach(function (field) {
      var text = String(meta[field] == null ? "" : meta[field]).trim();
      if (text) taxonomy[field] = text.slice(0, 64);
    });
    // 编码归后端解析：前端只挡空值与超长，不再用本地正则白名单静默丢合法 code。
    function pointIdsOf(value) {
      return (Array.isArray(value) ? value : []).map(function (id) {
        return String(id == null ? "" : id).trim();
      }).filter(function (id) {
        return id && id.length <= 64;
      }).slice(0, POINT_LIMIT);
    }
    // 键始终写出（哪怕是空数组）：保存时「键在但为空」= 老师明确清空关系。
    taxonomy.knowledge_point_ids = pointIdsOf(meta.knowledge_point_ids);
    if (Object.keys(taxonomy).length) doc.taxonomy = taxonomy;
    var source = {};
    if (meta.paper_title) source.paper_title = String(meta.paper_title).trim().slice(0, 120);
    if (meta.question_no) source.question_no = String(meta.question_no).trim().slice(0, 20);
    if (meta.exam_type) source.exam_type = String(meta.exam_type).trim().slice(0, 64);
    var year = Number(meta.year);
    if (year >= 1900 && year <= 2100) source.year = Math.floor(year);
    var baseSource = question.source && typeof question.source === "object" ? question.source : {};
    if (baseSource.region) source.region = String(baseSource.region).slice(0, 64);
    if (baseSource.school) source.school = String(baseSource.school).slice(0, 64);
    // 考试主体（body / school_id / school_ids）：表单那一格优先，表单里没有就沿用题目自己的。
    // 「画布直接存主库」与「已入库题再编辑」时表单里根本没有这一格；不补就是把它洗掉。
    var body = textOf(meta.body) || textOf(baseSource.body);
    if (body) source.body = body.slice(0, 64);
    var schoolId = textOf(meta.school_id) || textOf(baseSource.school_id);
    if (SCHOOL_ID_RE.test(schoolId)) source.school_id = schoolId;
    var schoolIds = [];
    var rawIds = Array.isArray(meta.school_ids) && meta.school_ids.length
      ? meta.school_ids : baseSource.school_ids;
    (Array.isArray(rawIds) ? rawIds : []).forEach(function (id) {
      var one = textOf(id);
      if (SCHOOL_ID_RE.test(one) && schoolIds.indexOf(one) < 0 && schoolIds.length < 24) {
        schoolIds.push(one);
      }
    });
    if (schoolIds.length) source.school_ids = schoolIds;
    if (Object.keys(source).length) doc.source = source;
    if (Array.isArray(question.images) && question.images.length) doc.images = question.images.slice(0, 32);
    var extras = keepExtensions(question.extensions);
    // 底座新增题目的写路径只从 extensions 认年级（core-bank.grade → org.jiuzhang.editor → legacy），
    // 契约根字段 grade 在 create 通道里没人读——沿用 v1 录题插件的键双写一次，否则年级落库即丢。
    var editorExt = extras["org.jiuzhang.editor"] || {};
    if (doc.grade) editorExt.grade = doc.grade;
    // 模块是题干级字段，3.0 的 Question 根上没有这一列：先随插件扩展键落库，
    // 引擎 v18 写入端接上 dim_modules 后即生效（不改契约）。
    var moduleCode = moduleCodeOf(meta.module_code);
    if (moduleCode) editorExt.module_code = moduleCode;
    // 最小多小问能力：老师填了「共几问」就留个分组线索（v18 建题干组时按它归并）。
    var subCount = Math.floor(Number(meta.sub_count));
    if (subCount >= 1 && subCount <= 99) editorExt.sub_count = subCount;
    // 老师手工改过答案：来源说法作废，删掉 answer_from（无标记＝未知）。
    // 只在要删的时候复制一份，免得改到题目自己那份 extensions。
    if (answerSourceStale(item, doc)) {
      editorExt = Object.assign({}, editorExt);
      delete editorExt.answer_from;
    }
    if (Object.keys(editorExt).length) extras["org.jiuzhang.editor"] = editorExt;
    // 删掉 answer_from 之后这一格可能就空了：必须把空壳一起摘掉，否则上面那个
    // 「非空才覆盖」的写法会让原来那份（带标记的）对象原样留在 extras 里。
    else delete extras["org.jiuzhang.editor"];
    if (Object.keys(extras).length) doc.extensions = extras;
    return doc;
  }

  /**
   * 引擎 v2 的录题文档：字段名与 35 表一一对应，旧的 extensions 不再参与。
   * 题目号由引擎签发；这里只交“老师填了什么”，知识点用字典 code。
   */
  function engineFromDoc(doc, meta, item) {
    var batch = panel.batchMeta || {};
    var subject = panelMetaSubjectEl ? String(panelMetaSubjectEl.value || "").trim() : "";
    var grade = panelMetaGradeEl ? String(panelMetaGradeEl.value || "").trim() : "";
    var engine = {
      type: doc.type,
      stem: doc.stem,
      difficulty: difficultyCode(doc.difficulty),
      quality: String(meta.quality || "NORMAL"),
      subject: subject || String(batch.subject || "数学"),
      grade: grade || String(batch.grade || doc.grade || ""),
      answer: doc.answer,
      solution: doc.solution || "",
      options: doc.options || []
    };
    if (Array.isArray(doc.solutions) && doc.solutions.length) {
      engine.solutions = doc.solutions;
    }
    // 3.0 必填：题干引用 / 问法文字 / 小问序号（引擎 v18 写入端直接吃这三列）。
    engine.stem_key = doc.stem_key || stemKeyFor(item, meta);
    engine.prompt = promptOf(doc.prompt != null ? doc.prompt : meta.prompt);
    engine.ordinal = ordinalOf(doc.ordinal != null ? doc.ordinal : meta.ordinal);
    // 模块是题干级字段，随同一个创建载荷上行；当前引擎忽略未知键，
    // v18 接上 dim_modules / stem_exams 后即生效。
    var moduleCode = moduleCodeOf(meta.module_code);
    if (moduleCode) engine.module_code = moduleCode;
    // 模块的扩展落点随创建载荷一起上行：兼容读回端从 question_extensions 回显。
    var extras = doc.extensions && typeof doc.extensions === "object" ? doc.extensions : null;
    if (extras && Object.keys(extras).length) engine.extensions = extras;
    var taxonomy = doc.taxonomy || {};
    if (Array.isArray(taxonomy.knowledge_point_ids) && taxonomy.knowledge_point_ids.length) {
      engine.knowledge_point_ids = taxonomy.knowledge_point_ids.slice(0, POINT_LIMIT);
    }
    if (Array.isArray(doc.images) && doc.images.length) engine.images = doc.images;
    var source = doc.source || {};
    var examType = panelMetaExamTypeEl
      ? String(panelMetaExamTypeEl.value || "").trim()
      : String(source.exam_type || batch.exam_type || "").trim();
    var examLevel = panelMetaExamLevelEl
      ? String(panelMetaExamLevelEl.value || "").trim()
      : String(source.exam_level || batch.exam_level || "").trim();
    // 全国统考没有「参考地区」与「考试主体」：前端收起时也确保不把旧值带进卷子。
    var national = examLevel === "全国统考";
    var out = {
      exam_type: examType,
      region: national ? "" : String(source.region || batch.region || ""),
      question_no: source.question_no || ""
    };
    if (examLevel) out.exam_level = examLevel;
    if (source.paper_title) out.paper_title = String(source.paper_title);
    var year = Number(source.year || batch.year);
    if (year >= 1900 && year <= 2100) out.year = Math.floor(year);
    var org = national ? "" : String(source.exam_org_name || batch.body || "").trim();
    if (org) out.exam_org_name = org.slice(0, 120);
    var month = panelMetaMonthEl ? panelMetaMonthEl.value : (source.month || batch.month);
    if (examType === "月考" && Number(month) >= 1 && Number(month) <= 12) {
      out.month = Math.floor(Number(month));
    }
    var round = panelMetaMockRoundEl
      ? panelMetaMockRoundEl.value : (source.mock_round || batch.mock_round);
    if ((examType === "模拟考" || examType === "模考")
        && Number(round) >= 1 && Number(round) <= 10) {
      out.mock_round = Math.floor(Number(round));
    }
    var semester = panelMetaSemesterEl
      ? String(panelMetaSemesterEl.value || "").trim()
      : String(source.semester || batch.semester || "").trim();
    // 学期不再按考试类型清空：开学考/月考/期中考/期末考都可能带学期，
    // 只有输入框真的空着时才不写。
    if (semester === "上学期" || semester === "下学期") {
      out.semester = semester;
    }
    var schoolIds = Array.isArray(source.school_ids) ? source.school_ids.slice()
      : (Array.isArray(batch.school_ids) ? batch.school_ids.slice() : []);
    if (schoolIds.length) {
      out.school_ids = schoolIds.map(function (id) { return String(id); }).filter(Boolean);
    }
    if (doc.source || examType || examLevel || out.year || out.exam_org_name) engine.source = out;
    return engine;
  }

  /** 保存前的最小校验：先把源码认全，再逐条对照契约的硬边界，问题一律用老师看得懂的话说。 */
  function validateForSave(doc, parsed, meta, options) {
    var creating = Boolean(options && options.creating);
    var problems = [];
    parsed.errors.forEach(function (text) { problems.push("源码：" + text); });
    if (!doc.stem) problems.push("题干不能为空");
    if (doc.stem.length > STEM_MAX) problems.push("题干过长（上限 " + STEM_MAX + " 字）");
    if (TYPE_VALUES.indexOf(doc.type) < 0) {
      problems.push("题库只收单选、多选、填空、解答、证明五类题型，当前判为「" + (doc.type || "未知") + "」");
    }
    var isChoice = doc.type === "single_choice" || doc.type === "multiple_choice";
    // 2026-12-16 口径：答案与解析都允许为空（原卷/识别结果可能没印答案），存待审与
    // 保存入库一律放行；只在已经填了答案字母时校验它与选项、单/多选题型相符。
    if (isChoice) {
      if (!doc.options || doc.options.length < 2) problems.push("选择题至少要两个选项");
      var keys = (doc.options || []).map(function (option) { return option.key; });
      var letters = (doc.answer && doc.answer.choice_keys) || [];
      letters.forEach(function (letter) {
        if (keys.indexOf(letter) < 0) problems.push("答案 " + letter + " 没有对应选项");
      });
      if (letters.length) {
        if (doc.type === "single_choice" && letters.length !== 1) problems.push("单选题答案只能有一个字母");
        if (doc.type === "multiple_choice" && letters.length < 2) problems.push("多选题答案至少两个字母");
      }
    }
    var rawYear = String(meta.year == null ? "" : meta.year).trim();
    if (rawYear && !doc.source) problems.push("年份要写 1900–2100 的四位数");
    // v18：新建题必须落模块；小问序号只收 1–99，共几问只收 1–99。
    if (creating && !moduleCodeOf(meta.module_code)) {
      problems.push("请选择模块（v18 强制字段 module_code，讲义按模块选节要靠它）");
    }
    if (!ordinalInputOk(meta.ordinal)) problems.push("小问序号只能填 1–99 的数字");
    if (!ordinalInputOk(meta.sub_count)) problems.push("共几问只能填 1–99 的数字");
    var solutionList = Array.isArray(doc.solutions) ? doc.solutions : [];
    if (solutionList.length > 8) problems.push("解析最多 8 条");
    solutionList.forEach(function (entry, position) {
      if (!entry || typeof entry !== "object") return;
      var content = String(entry.content == null ? "" : entry.content);
      if (!content.trim()) problems.push("第 " + (position + 1) + " 条解析不能为空");
      else if (content.length > STEM_MAX) {
        problems.push("第 " + (position + 1) + " 条解析过长（上限 " + STEM_MAX + " 字）");
      }
      if (String(entry.title == null ? "" : entry.title).length > 80) {
        problems.push("第 " + (position + 1) + " 条解析标题过长（上限 80 字）");
      }
    });
    return problems;
  }

  /** 放行时的非阻断提示：闸门是靠「解析非空」过的，答案那格空着。 */
  var ANSWER_FROM_SOLUTION_NOTE = "答案为空，已用解析替代";

  /** 这一题是靠解析放过的吗？返回非阻断提示数组，空数组表示答案本来就有。 */
  function saveNotes(doc) {
    var notes = [];
    if (!doc) return notes;
    var answer = doc.answer || null;
    var hasAnswer = Boolean(answer) && (
      (Array.isArray(answer.choice_keys) && answer.choice_keys.length > 0)
      || String(answer.content == null ? "" : answer.content).trim().length > 0
    );
    var hasSolution = String(doc.solution == null ? "" : doc.solution).trim().length > 0;
    if (!hasAnswer && hasSolution) notes.push(ANSWER_FROM_SOLUTION_NOTE);
    return notes;
  }

  /** 提示数组 → 括号后缀；空数组给空串，答案本来就齐的题话术一个字都不多。 */
  function noteSuffix(notes) {
    return (notes && notes.length) ? "（" + notes.join("；") + "）" : "";
  }

  function saveItem(item, meta, mode) {
    var parsed = parseExamSource(item.source);
    // 以现有文档为底合并：questionFromParsed 只认题面与表单能改的那几个键，
    // 直接拿它当整份文档，就是把 tags / meta / taxonomy.knowledge_names /
    // source.school_id 这些非受管字段静默抹掉。新建题目没有底，行为与纯重建一致。
    var doc = global.JzoEditorDocMerge.mergeDoc(item.question, questionFromParsed(item, parsed, meta || {}));
    // 难度别名对齐：并进来的旧 level 不跟着本次难度变，契约会判「与 difficulty 不一致」。
    global.JzoEditorDocMerge.alignLevelAlias(doc);
    var updating = mode !== "variant" && item.savedId && item.status === "stored";
    var problems = validateForSave(doc, parsed, meta || {}, { creating: !updating });
    if (problems.length) {
      return Promise.reject({ code: "LOCAL_INVALID", message: problems.join("；"), retryable: false });
    }
    // 放行不等于答案齐了：答案空着靠解析过的，回执里要如实说一句。
    var notes = saveNotes(doc);
    var payload = { question: doc };
    if (updating) payload.id = item.savedId;
    // 不带 sources：契约的「没给就保持原样」保住一题多卷的其余原卷，
    // 阶段 2 的辅助栏只有一张原卷输入，不能拿它去覆盖老师挂好的整组来源。
    // 新题一律走 v2 引擎：主表与从表由底座分步落库；已保存的旧题仍走旧库更新，
    // 避免拿引擎字段去改旧 17 表记录。
    if (!updating) payload.question = engineFromDoc(doc, meta || {}, item);
    var method = updating ? "bank.update" : "bank.engine_create";
    return hostCall(method, payload).then(function (result) {
      var id = (result && result.id) || (updating ? item.savedId : "");
      if (mode !== "variant") {
        item.savedId = id;
        item.status = "stored";
        item.dirty = false;
        // 基线跟着刚存的那一份走：下一次保存的「上次答案」才是真的上次。
        global.JzoEditorDocMerge.rememberSaved(item, doc);
        if (state.slot === "stage.center") {
          markDirty();
          queueWorklistSave();
        }
        pushReceipt({ key: item.key, id: id, action: updating ? "update" : "create", mode: mode });
        showSaved(id, updating, notes);
      } else {
        pushReceipt({ key: item.key, id: id, action: "create", mode: "variant" });
        dock("录题工作台另存了派生变式：" + id + "（原题未动）" + noteSuffix(notes));
        // 变式号必须留在状态位上：话术区随后会被画布回投的选区盖掉，只靠文本没法复查
        if (panelMetricsEl) panelMetricsEl.setAttribute("data-variant-id", id || "");
        panelSay("已另存为新题 " + id + "，原题仍是 " + (item.savedId || "未保存的那一题") + "。", "ok", "saved");
      }
      return { question_id: id, created: !updating, parent_id: item.savedId || "" };
    });
  }

  /** 保存后的回显：画布只报题号，辅助栏把状态徽章、按钮与详情话术一起改到位。 */
  function showSaved(id, updating, notes) {
    var suffix = noteSuffix(notes);
    if (state.slot === "stage.center") {
      if (savedEl) {
        savedEl.hidden = false;
        savedEl.textContent = "已保存 " + id;
        savedEl.setAttribute("data-id", id || "");
      }
      if (metricsEl) metricsEl.setAttribute("data-saved-id", id || "");
      dock("录题工作台把" + (updating ? "修改后的" : "新的") + "题目写进了题库：" + id + suffix);
      return;
    }
    if (panelStatusEl) {
      panelStatusEl.textContent = "● 已保存";
      panelStatusEl.setAttribute("data-status", "stored");
    }
    if (panelMetricsEl) {
      panelMetricsEl.setAttribute("data-saved-id", id || "");
      panelMetricsEl.setAttribute("data-save-state", updating ? "updated" : "created");
    }
    panelSay((updating ? "已更新题目 " : "已保存新题 ") + id + "。" + suffix, "ok", updating ? "updated" : "created");
  }

  function loadMetaDraft() {
    return hostCall("draft.load", { key: DRAFT_META_KEY }).then(function (result) {
      var value = result && result.value;
      if (value && typeof value === "object") panel.meta = value;
      return panel.meta;
    }).catch(function () { return {}; });
  }

  function saveMetaDraft() {
    hostCall("draft.save", { key: DRAFT_META_KEY, value: panel.meta })
      .catch(function () { /* 存不下就算了 */ });
  }

  /**
   * 画布题块里就地改了一格元数据：先读一次宿主代持的最新草稿，再把这一个键并进去、立刻落盘。
   *
   * 为什么先读再写：草稿是两帧共写的同一份，画布只持有自己那一半的快照；
   * 直接拿本地快照整份覆盖，会把辅助栏刚写进去的别的题抹掉。
   * 一次改动一个来回，量级是毫秒级，老师感觉不到。
   */
  /**
   * 把合并后的元数据同步回内存里的题目文档：老师清空模块/知识点后，
   * 下一次 metaFor 的「草稿空则回退题目文档」不会再把它认成旧草稿补回来。
   */
  function syncItemMeta(item, meta) {
    if (!item || typeof item !== "object" || !meta || typeof meta !== "object") return;
    var question = item.question && typeof item.question === "object"
      ? Object.assign({}, item.question) : {};
    var extensions = question.extensions && typeof question.extensions === "object"
      ? Object.assign({}, question.extensions) : {};
    var editor = extensions["org.jiuzhang.editor"] && typeof extensions["org.jiuzhang.editor"] === "object"
      ? Object.assign({}, extensions["org.jiuzhang.editor"]) : {};
    var moduleCode = moduleCodeOf(meta.module_code);
    if (moduleCode) {
      editor.module_code = moduleCode;
      if (textOf(meta.module_source)) editor.module_source = textOf(meta.module_source);
    } else {
      delete editor.module_code;
      delete editor.module_source;
    }
    if (Object.keys(editor).length) extensions["org.jiuzhang.editor"] = editor;
    else delete extensions["org.jiuzhang.editor"];
    if (Object.keys(extensions).length) question.extensions = extensions;
    else delete question.extensions;
    var taxonomy = question.taxonomy && typeof question.taxonomy === "object"
      ? Object.assign({}, question.taxonomy) : {};
    var ids = (Array.isArray(meta.knowledge_point_ids) ? meta.knowledge_point_ids : [])
      .map(function (id) { return textOf(id); })
      .filter(Boolean).slice(0, POINT_LIMIT);
    if (ids.length) {
      taxonomy.knowledge_point_ids = ids;
      if (meta.knowledge_names && typeof meta.knowledge_names === "object") {
        taxonomy.knowledge_names = Object.assign({}, meta.knowledge_names);
      }
    } else {
      delete taxonomy.knowledge_point_ids;
      delete taxonomy.knowledge_names;
    }
    if (Object.keys(taxonomy).length) question.taxonomy = taxonomy;
    else delete question.taxonomy;
    item.question = question;
  }

  function applyMetaPatch(item, patch) {
    var key = String((item && item.key) || "");
    if (!key) return Promise.resolve({});
    return loadMetaDraft().then(function () {
      var merged = metaFor(item, patch || {});
      panel.meta[key] = merged;
      syncItemMeta(item, merged);
      saveMetaDraft();
      return merged;
    });
  }

  function queueMetaSave() {
    window.clearTimeout(metaTimer);
    metaTimer = window.setTimeout(saveMetaDraft, 250);
    // 元数据一落草稿，琥珀灯就得重算：判断与描边都在 ui_amber 那一份里，这里只喊一声。
    if (deps.repaintPanel) deps.repaintPanel();
  }

  /** 退场/关页面前把压在延时里的公共元数据落地：延时的主人归本模块，别处不许摸。 */
  function flushMetaDraft() {
    if (!metaTimer) return;
    window.clearTimeout(metaTimer);
    metaTimer = 0;
    saveMetaDraft();
  }

  /** 画布侧的命令面保存：元数据从宿主代持的草稿里读，与辅助栏用的是同一份。 */
  function saveViaCommand(mode) {
    var item = state.items[state.active];
    if (!item) return Promise.reject(new Error("画布里没有当前题目"));
    return loadMetaDraft().then(function () {
      return saveItem(item, metaFor(item, {}), mode);
    });
  }

    return {
      applyMetaPatch: applyMetaPatch,
      engineFromDoc: engineFromDoc,
      flushMetaDraft: flushMetaDraft,
      lettersFrom: lettersFrom,
      loadMetaDraft: loadMetaDraft,
      metaFor: metaFor,
      metaTimer: metaTimer,
      questionFromParsed: questionFromParsed,
      queueMetaSave: queueMetaSave,
      saveItem: saveItem,
      saveMetaDraft: saveMetaDraft,
      saveNotes: saveNotes,
      saveViaCommand: saveViaCommand,
      showSaved: showSaved,
      validateForSave: validateForSave,
    };
  }

  global.JzoEditorSave = { create: create };
})(window);
