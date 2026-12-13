/**
 * ui_basket_rename.js —— 收集筐文件名就地改名（拆出 ui_intake.js，守住 1000 行线）。
 *
 * 单击文件名 → 换成输入框，预填完整文件名；Enter / 失焦提交，Esc 取消，空名不提交。
 * 改名同时落到 entry.name 与一份同内容新名字的 File 上，后端 source_name / 批次名才跟着换。
 */
(function (global) {
  "use strict";

  function create(deps) {
    var el = deps.el;
    var isBusy = deps.isBusy || function () { return false; };
    var rerender = deps.rerender || function () {};

    /** 改名真的落到上传：entry.name 是筐里显示与 ingest.files 的 name 字段。 */
    function renameEntry(entry, newName) {
      entry.name = newName;
      var file = entry.file;
      // 没有 File 构造：只改 entry.name；fileEntry 优先取它，上传名仍是新名。
      if (!file || typeof File !== "function") return;
      try {
        var wrapped = new File([file], newName, {
          type: file.type || entry.type || "",
          lastModified: file.lastModified || Date.now(),
        });
        if (file.jzoMeta) wrapped.jzoMeta = file.jzoMeta;  // 打回重入的元数据不能丢
        entry.file = wrapped;
      } catch (err) {
        // File 构造失败（极少见）：保留原 File，筐里仍是新名。
      }
    }

    function start(entry, titleEl) {
      if (isBusy()) return;              // 解析中不改名，免得批次名和筐里对不上
      if (titleEl.getAttribute("data-editing") === "1") return;
      titleEl.setAttribute("data-editing", "1");
      titleEl.className = "ed-basket-title ed-basket-editing";
      var input = el("input", "ed-basket-rename");
      input.type = "text";
      input.value = entry.name;
      input.setAttribute("aria-label", "重命名文件");
      titleEl.textContent = "";
      titleEl.appendChild(input);
      var settled = false;
      function finish(keep) {
        if (settled) return;
        settled = true;
        var next = String(input.value == null ? "" : input.value).trim();
        if (keep && next && next !== entry.name) renameEntry(entry, next);
        rerender();
      }
      input.addEventListener("click", function (event) { event.stopPropagation(); });
      input.addEventListener("keydown", function (event) {
        if (event.key !== "Enter" && event.key !== "Escape") return;
        event.preventDefault();
        // 提交后输入框已被重绘移除，再冒泡到收集筐的 keydown 会被当成「点框选文件」。
        event.stopPropagation();
        finish(event.key === "Enter");
      });
      input.addEventListener("blur", function () { finish(true); });
      if (typeof input.focus === "function") input.focus();
      if (typeof input.select === "function") input.select();
    }

    return { start: start };
  }

  global.JzoEditorBasketRename = { create: create };
})(window);
