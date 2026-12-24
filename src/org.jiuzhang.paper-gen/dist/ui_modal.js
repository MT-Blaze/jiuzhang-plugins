/**
 * ui_modal.js —— 插件内对话框（改题文、模板命名、JSON 导入导出）。
 * 具备焦点陷阱、Esc 关闭与关闭后焦点恢复；不依赖宿主弹窗脚本。
 */
(function (global) {
  "use strict";

  function create(deps) {
    deps = deps || {};
    var root = deps.root || global.document;
    var modalEl = root.getElementById("pgModal");
    var titleEl = root.getElementById("pgModalTitle");
    var bodyEl = root.getElementById("pgModalBody");
    var errorEl = root.getElementById("pgModalError");
    var confirmBtn = root.getElementById("pgModalConfirm");
    var cancelBtn = root.getElementById("pgModalCancel");
    var closeBtn = root.getElementById("pgModalClose");
    var cardEl = root.getElementById("pgModalCard");
    var active = null;
    var lastFocus = null;

    function close(result) {
      if (!active) return;
      var current = active;
      active = null;
      modalEl.hidden = true;
      modalEl.setAttribute("aria-hidden", "true");
      bodyEl.textContent = "";
      errorEl.textContent = "";
      errorEl.hidden = true;
      if (lastFocus && typeof lastFocus.focus === "function") {
        try { lastFocus.focus({ preventScroll: true }); } catch (error) { lastFocus.focus(); }
      }
      lastFocus = null;
      if (current.resolve) current.resolve(result);
    }

    function focusables() {
      if (!cardEl) return [];
      return Array.prototype.slice.call(cardEl.querySelectorAll(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )).filter(function (node) { return node.offsetParent !== null; });
    }

    function onKeydown(event) {
      if (!active) return;
      if (event.key === "Escape") {
        event.preventDefault();
        close(null);
        return;
      }
      if (event.key === "Tab") {
        var items = focusables();
        if (!items.length) return;
        var first = items[0];
        var last = items[items.length - 1];
        if (event.shiftKey && root.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && root.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    }

    function showError(text) {
      if (!errorEl) return;
      errorEl.textContent = text || "";
      errorEl.hidden = !text;
    }

    function submit() {
      if (!active) return;
      var value = null;
      if (active.opts.multiline) {
        var area = root.getElementById("pgModalInput");
        value = area ? area.value : "";
      } else if (active.opts.input !== false) {
        var input = root.getElementById("pgModalInput");
        value = input ? input.value : "";
      }
      if (active.opts.validate) {
        var problem = active.opts.validate(value);
        if (problem) { showError(problem); return; }
      }
      if (typeof active.opts.onConfirm === "function") {
        var outcome = active.opts.onConfirm(value);
        if (outcome === false) return;
      }
      close(value);
    }

    function open(opts) {
      if (active) close(null);
      var options = opts || {};
      return new Promise(function (resolve) {
        lastFocus = root.activeElement;
        active = { opts: options, resolve: resolve };
        titleEl.textContent = options.title || "提示";
        var html = "";
        if (options.message) html += '<p class="pg-modal-message">' + global.JzoPaperRender.escapeHtml(options.message) + "</p>";
        if (options.multiline) {
          html += '<textarea id="pgModalInput" class="pg-input pg-textarea" spellcheck="false" placeholder="'
            + global.JzoPaperRender.escapeHtml(options.placeholder || "") + '">'
            + global.JzoPaperRender.escapeHtml(options.value || "") + "</textarea>";
        } else if (options.input !== false) {
          html += '<input id="pgModalInput" class="pg-input" type="text" maxlength="' + (options.maxLength || 80)
            + '" value="' + global.JzoPaperRender.escapeHtml(options.value || "") + '" placeholder="'
            + global.JzoPaperRender.escapeHtml(options.placeholder || "") + '">';
        }
        if (options.extraHtml) html += options.extraHtml;
        bodyEl.innerHTML = html;
        errorEl.hidden = true;
        errorEl.textContent = "";
        confirmBtn.textContent = options.confirmText || "确定";
        cancelBtn.textContent = options.cancelText || "取消";
        confirmBtn.hidden = options.hideConfirm === true;
        cancelBtn.hidden = options.hideCancel === true;
        confirmBtn.className = "pg-btn " + (options.danger ? "pg-btn-danger" : "pg-btn-primary");
        modalEl.hidden = false;
        modalEl.setAttribute("aria-hidden", "false");
        if (cardEl) cardEl.classList.toggle("pg-modal-wide", options.wide === true);
        var focusTarget = root.getElementById("pgModalInput") || confirmBtn || cancelBtn;
        if (focusTarget && focusTarget.focus) window.setTimeout(function () { focusTarget.focus(); }, 0);
      });
    }

    if (confirmBtn) confirmBtn.addEventListener("click", submit);
    if (cancelBtn) cancelBtn.addEventListener("click", function () { close(null); });
    if (closeBtn) closeBtn.addEventListener("click", function () { close(null); });
    if (modalEl) modalEl.addEventListener("click", function (event) {
      if (event.target === modalEl) close(null);
    });
    global.addEventListener("keydown", onKeydown);

    return { open: open, close: function () { close(null); } };
  }

  global.JzoPaperModal = { create: create };
})(window);
