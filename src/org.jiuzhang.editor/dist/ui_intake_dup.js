/**
 * ui_intake_dup.js —— 试卷级文件查重（v14）在收集筐里的那一块。
 *
 * 同一份文件字节（sha256 相同，文件名怎么改都不影响）已经导入过时，底座返回
 * skipped（原批次还有未审题报「已导入过」，原批次已录完报「已录过」）；
 * 这一行**不消失**，改成对应标记 +【仍要导入】。
 * 从 ui_intake.js 拆出来，守住 1000 行强制拆分线（PLUGIN_SPEC §2.8.1）；
 * 判据全在底座，插件只画与转交。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;
    var dock = deps.dock;
    var dockWarn = deps.dockWarn;
    var errorDetail = deps.errorDetail;
    var fileEntry = deps.fileEntry;
    var ingestEntries = deps.ingestEntries;
    var currentLayoutEngine = deps.currentLayoutEngine;
    var currentRecognizeEngine = deps.currentRecognizeEngine;
    var refreshBatches = deps.refreshBatches;
    var basketRemove = deps.basketRemove;
    var renderBasket = deps.renderBasket;
    var state = deps.state;
    var setBusy = deps.setBusy;
    var isBusy = deps.isBusy;
    var basketClear = deps.basketClear;

    /**
     * 被文件级查重挡下的那几份：留在收集筐里并打标，其余成功建批的照旧清掉。
     * 标记来源只有底座返回的 skipped（name + batch_id），插件不自己猜。
     */
    function keepSkippedInBasket(result) {
      var skipped = Array.isArray(result && result.skipped) ? result.skipped : [];
      if (!skipped.length) { basketClear(); return 0; }
      var byName = {};
      skipped.forEach(function (item) {
        var name = String((item && item.name) || "");
        if (name) byName[name] = item || {};
      });
      var kept = [];
      state.basket.forEach(function (entry) {
        if (!Object.prototype.hasOwnProperty.call(byName, entry.name)) return;
        var info = byName[entry.name];
        entry.duplicateBatch = String((info && info.batch_id) || "");
        entry.duplicateDone = Boolean(info && info.done);
        entry.duplicateApproved = Number((info && info.approved_count) || 0);
        kept.push(entry);
      });
      state.basket = kept;
      renderBasket();
      return kept.length;
    }

    /**
     * 【仍要导入】：只把这一份重新递一次，并带 meta.force_import。
     *
     * 为什么走 meta：插件拿不到宿主写令牌，force 这类顶层字段会被宿主 relay 挡掉；
     * meta 是宿主原样透传给后端的那一格，force_import 就是写在里面的私有标记，
     * 后端落批前会把它摘掉，不进公共元数据。
     */
    function reingest(entry) {
      if (!entry || !entry.file || isBusy()) return Promise.resolve(null);
      setBusy(true);
      renderBasket();
      return fileEntry(entry.file, entry.name).then(function (payload) {
        if (!payload) throw new Error("读取文件失败");
        payload.meta = Object.assign({}, payload.meta || {}, { force_import: true });
        return ingestEntries([payload], currentLayoutEngine(), currentRecognizeEngine());
      }).then(function (result) {
        if (result) {
          basketRemove(entry.id);
          refreshBatches();
          dock("已按【仍要导入】重新建批："
            + ((result.batch_ids || []).join("、") || "完成") + "。");
        }
        return result;
      }, function (error) {
        dockWarn("仍要导入失败：" + ((error && error.message) || "未知原因"),
          errorDetail(error));
        return null;
      }).then(function (value) {
        setBusy(false);
        renderBasket();
        return value;
      });
    }

    /** 把「已导入过 + 仍要导入」两件控件挂到收集筐那一行上。 */
    function appendNodes(item, entry) {
      var done = Boolean(entry.duplicateDone);
      var dup = el("span", "ed-basket-dup",
        (done ? "已录过（" : "已导入过（") + entry.duplicateBatch + "）");
      dup.title = done
        ? ("这套试卷已经录过（批次 " + entry.duplicateBatch + "，"
           + entry.duplicateApproved + " 道已入库），本次没有重复建批。点【仍要导入】确认要重录。")
        : ("同一份文件（sha256 相同）已经导入到批次 " + entry.duplicateBatch
           + "，那一批还有未审题，本次没有重复建批。点【仍要导入】确认要重录。");
      item.appendChild(dup);
      var again = el("button", "ed-basket-again", "仍要导入");
      again.type = "button";
      again.setAttribute("aria-label", "仍要导入 " + entry.name
        + "（原批次 " + entry.duplicateBatch + "）");
      again.addEventListener("click", function (event) {
        event.preventDefault();
        event.stopPropagation();
        reingest(entry);
      });
      item.appendChild(again);
    }

    return {
      appendNodes: appendNodes,
      keepSkippedInBasket: keepSkippedInBasket,
      reingest: reingest,
    };
  }

  global.JzoEditorIntakeDup = { create: create };
})(window);
