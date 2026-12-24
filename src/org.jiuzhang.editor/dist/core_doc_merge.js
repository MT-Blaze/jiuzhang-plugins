/**
 * core_doc_merge.js —— 「保存类动作以现有文档为底合并」的唯一实现。
 *
 * 为什么单独成模块：主保存链（core_save.saveItem）、单题入库（ui_approve）、
 * 自动暂存（ui_batches）三条路都要把「表单/源码重建出来的那一半」盖到旧文档上。
 * 三处各写一份，早晚有一处先长出毛病——上一轮正是这个病：拿白名单重建整份文档，
 * tags / level / meta / taxonomy.knowledge_names / source.school_id 一律静默消失。
 *
 * 合并口径（一个字段都不新增，只决定「留谁」）：
 * - 以现有文档为底 clone 一份；没有底（新建题目）就从空对象起，行为与纯重建一致；
 * - 受管键（题面与表单能改的那些）由重建结果覆盖，重建里没有的受管键真删；
 * - taxonomy / source 只覆盖受管子键，其余子键（knowledge_names / school_id …）原样留着；
 * - 重建结果将来多出的顶层键照样覆盖，不因白名单没列而丢；
 * - 底里重建结果不认识的键（tags / meta / 自定义字段 …）逐字保留。
 */
(function (global) {
  "use strict";

  // 受管顶层键：这些键归题面与表单，重建结果说了算。
  var OWNED_KEYS = ["schema_version", "type", "stem", "stem_key", "prompt",
    "ordinal", "options", "answer", "solution", "solutions", "difficulty", "grade",
    "taxonomy", "source", "images", "extensions"];
  // taxonomy 的受管子键：教材 / 章 / 节 / 知识点 ID。
  var TAXONOMY_KEYS = ["textbook", "chapter", "section", "knowledge_point_ids"];
  // source 的受管子键：卷名 / 题号 / 类型 / 年份。
  var SOURCE_KEYS = ["paper_title", "question_no", "exam_type", "year"];

  /** 深拷贝一层文档：合并只读底、不改底（画布那份旧文档还要接着用）。 */
  function cloneDoc(value) {
    return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
  }

  function hasDocKey(object, key) {
    return Boolean(object) && Object.prototype.hasOwnProperty.call(object, key);
  }

  /** 只让 rebuilt 里列出的子键覆盖 base；其余子键（knowledge_names / school_id …）原样留着。 */
  function overlayDocPart(base, rebuilt, ownedKeys) {
    var out = base && typeof base === "object" && !Array.isArray(base) ? cloneDoc(base) : {};
    ownedKeys.forEach(function (key) {
      if (hasDocKey(rebuilt, key)) out[key] = cloneDoc(rebuilt[key]);
      else delete out[key];
    });
    return out;
  }

  // 契约 3.1 根上没有这些列：模块住在 extensions.org.jiuzhang.editor，题号住在
  // source.question_no，知识点住在 taxonomy。AI 旧结构若把它们留在根上，保存前
  // 一律摘掉（题号能救则迁回 source），免得后端整单 422。
  var LEGACY_ROOT_KEYS = ["module_code", "question_no", "knowledge_point_ids", "knowledge_names"];
  function legacyRootNo(doc) {
    if (!doc || typeof doc !== "object" || Array.isArray(doc) || !hasDocKey(doc, "question_no")) {
      return "";
    }
    return String(doc.question_no == null ? "" : doc.question_no).trim().slice(0, 20);
  }
  function stripLegacyRoot(doc) {
    if (!doc || typeof doc !== "object" || Array.isArray(doc)) return doc;
    LEGACY_ROOT_KEYS.forEach(function (key) {
      if (hasDocKey(doc, key)) delete doc[key];
    });
    return doc;
  }

  /** 在现有文档上覆盖受管字段，而不是用受管字段重建文档：非受管字段逐字保留。 */
  function mergeDoc(base, rebuilt) {
    var doc = base && typeof base === "object" && !Array.isArray(base) ? cloneDoc(base) : {};
    var legacyNo = legacyRootNo(doc);
    stripLegacyRoot(doc);
    if (!rebuilt || typeof rebuilt !== "object") {
      if (legacyNo) {
        if (!doc.source || typeof doc.source !== "object" || Array.isArray(doc.source)) doc.source = {};
        if (!doc.source.question_no) doc.source.question_no = legacyNo;
      }
      return doc;
    }
    OWNED_KEYS.forEach(function (key) {
      if (key === "taxonomy") {
        // 受管子键（教材/章/节/知识点 ID）按本次输入增删；knowledge_names 等非受管
        // 子键原样留着，别让一次保存把胶囊的中文名抹掉。
        var taxonomy = overlayDocPart(base && base.taxonomy, rebuilt.taxonomy, TAXONOMY_KEYS);
        if (Object.keys(taxonomy).length) doc.taxonomy = taxonomy;
        else delete doc.taxonomy;
        return;
      }
      if (key === "source") {
        // 受管子键（卷名/题号/类型/年份）清空时真删；school_id / exam_level 等
        // 非受管键仍逐字保留。
        var source = overlayDocPart(base && base.source, rebuilt.source, SOURCE_KEYS);
        if (Object.keys(source).length) doc.source = source;
        else delete doc.source;
        return;
      }
      if (hasDocKey(rebuilt, key)) doc[key] = cloneDoc(rebuilt[key]);
      else delete doc[key];
    });
    // 将来重建函数长出新的顶层字段：照样覆盖，不因白名单没列而丢。
    Object.keys(rebuilt).forEach(function (key) {
      if (OWNED_KEYS.indexOf(key) < 0) doc[key] = cloneDoc(rebuilt[key]);
    });
    stripLegacyRoot(doc);
    if (legacyNo) {
      if (!doc.source || typeof doc.source !== "object" || Array.isArray(doc.source)) doc.source = {};
      if (!doc.source.question_no) doc.source.question_no = legacyNo;
    }
    return doc;
  }

  /**
   * `level` 是 `difficulty` 的契约别名，两者不一致整题就不合契约。
   * 合并进来的旧 `level` 不会随本次难度覆盖而变，写库前必须对齐一次；
   * 文档里没有 `level` 就什么也不做（现行题库文档只写 difficulty）。
   */
  function alignLevelAlias(doc) {
    if (doc && typeof doc === "object" && hasDocKey(doc, "level") && hasDocKey(doc, "difficulty")) {
      doc.level = doc.difficulty;
    }
    return doc;
  }

  /**
   * 存成功之后把这一题的「上次存的那一份」对齐：答案换没换、来源标记还在不在，
   * 下一次保存都拿它当基线比。丢掉这一步，老师改完答案再存一次，旧标记会借
   * 旧文档原样复活——提示就永远撤不掉。
   */
  function rememberSaved(item, doc) {
    if (!item || !doc || typeof doc !== "object") return item;
    var next = Object.assign({}, item.question || {});
    if (doc.answer !== undefined) next.answer = doc.answer;
    if (doc.extensions && typeof doc.extensions === "object") next.extensions = doc.extensions;
    else delete next.extensions;
    item.question = next;
    return item;
  }

  global.JzoEditorDocMerge = {
    alignLevelAlias: alignLevelAlias,
    cloneDoc: cloneDoc,
    hasDocKey: hasDocKey,
    mergeDoc: mergeDoc,
    ownedKeys: OWNED_KEYS,
    rememberSaved: rememberSaved,
    overlayDocPart: overlayDocPart,
    sourceKeys: SOURCE_KEYS,
    taxonomyKeys: TAXONOMY_KEYS,
  };
})(window);
