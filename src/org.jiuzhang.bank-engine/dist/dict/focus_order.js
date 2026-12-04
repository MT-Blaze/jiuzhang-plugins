/**
 * 章 / 讲 / 考点三种序号的统一入口：中文序号展示，双击就地弹出一个数字框。
 * 1) 章号列   —— 「第一章」；
 * 2) 讲序号列 —— 「第一讲」；
 * 3) 考点N 标签格 —— 「考点一」。
 *
 * Enter / 失焦提交，越界夹到首末位，非整数提示且不改动，Esc 取消；
 * 输入框里始终是阿拉伯数字，展示与落库都由调用方的 label 与回调决定；
 * 写库与刷新由 focus_tree.js 的回调接回；单击 / 按键不冒泡，不会误触章 / 讲折叠。
 */
(function () {
  "use strict";

  var DIGITS = "零一二三四五六七八九";

  /** 1..999 → 中文序号；超出范围退回阿拉伯数字，保证不吞内容。 */
  function zh(num) {
    var n = Math.floor(Number(num));
    if (!isFinite(n) || n <= 0) return String(num);
    if (n < 10) return DIGITS.charAt(n);
    if (n < 20) return "十" + (n % 10 ? DIGITS.charAt(n % 10) : "");
    if (n < 100) {
      var tens = Math.floor(n / 10);
      var ones = n % 10;
      return DIGITS.charAt(tens) + "十" + (ones ? DIGITS.charAt(ones) : "");
    }
    if (n < 1000) {
      var hundreds = Math.floor(n / 100);
      var rest = n % 100;
      var out = DIGITS.charAt(hundreds) + "百";
      if (!rest) return out;
      if (rest < 10) return out + "零" + DIGITS.charAt(rest);
      return out + (rest < 20 ? "一" : "") + zh(rest);
    }
    return String(n);
  }

  function targetOf(spec, raw) {
    var current = spec.index + 1;
    if (raw === String(current)) return current;
    if (!/^\d+$/.test(raw)) return null;
    return Math.min(Math.max(parseInt(raw, 10), 1), spec.total);
  }

  function invalid(spec) {
    window.DcDialog.alert({
      title: spec.title || "序号无效",
      message: "请输入 1 到 " + spec.total + " 之间的整数。"
    });
  }

  function save(spec, position, restore, retry) {
    if (position === spec.index + 1) {
      restore();
      return;
    }
    window.DcClient.writeJson(spec.url, { position: position }, "PUT")
      .then(spec.onDone).catch(function (error) {
        restore();
        retry();
        spec.onFail(error);
      });
  }

  /** 序号格：平时显示 spec.label(当前序号)，双击就地变数字框，Esc / 提交后复原。 */
  function editable(td, spec) {
    var current = spec.index + 1;
    var shown = spec.label(current);
    function restore() { td.textContent = shown; }
    restore();
    td.classList.add("dc-focus-label-editable");
    td.title = spec.hint || "双击改序号";
    td.addEventListener("dblclick", function (event) {
      event.preventDefault();
      event.stopPropagation();
      open();
    });

    function open() {
      if (td.querySelector("input")) return;
      var input = document.createElement("input");
      input.type = "text";
      input.inputMode = "numeric";
      input.className = "dc-focus-order-input";
      input.value = String(current);
      input.setAttribute("aria-label", spec.ariaLabel ||
        "「" + spec.node.name + "」的序号，共 " + spec.total + " 个");
      td.textContent = "";
      td.appendChild(input);
      input.focus();
      input.select();
      var done = false;

      function finish(commit) {
        if (done) return;
        done = true;
        if (!commit) { restore(); return; }
        var position = targetOf(spec, input.value.trim());
        if (position == null) { restore(); invalid(spec); return; }
        save(spec, position, restore, function () { done = false; });
      }

      input.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          finish(true);
        } else if (event.key === "Escape") {
          event.preventDefault();
          event.stopPropagation();
          finish(false);
        }
      });
      input.addEventListener("blur", function () { finish(true); });
      input.addEventListener("click", function (event) { event.stopPropagation(); });
      input.addEventListener("dblclick", function (event) { event.stopPropagation(); });
    }
  }

  var KINDS = {
    chapter: {
      className: "dc-focus-chapter-order-cell",
      title: "章序号无效",
      hint: "双击改章序号",
      unit: "章序号",
      text: function (n) { return "第" + zh(n) + "章"; }
    },
    talk: {
      className: "dc-focus-talk-order-cell",
      title: "讲序号无效",
      hint: "双击改讲序号",
      unit: "讲序号",
      text: function (n) { return "第" + zh(n) + "讲"; }
    },
    point: {
      className: "dc-focus-label-cell",
      title: "考点序号无效",
      hint: "双击改考点序号",
      unit: "考点序号",
      text: function (n) { return "考点" + zh(n); }
    }
  };

  /** 三种序号格共用：spec 为空即空白格；否则显示中文序号并支持双击改序。 */
  function cell(kind, spec) {
    var meta = KINDS[kind];
    var td = document.createElement("td");
    td.className = "dc-focus-cell " + meta.className;
    if (!spec) return td;
    editable(td, {
      node: spec.node,
      index: spec.index,
      total: spec.total,
      title: meta.title,
      hint: meta.hint,
      ariaLabel: "「" + spec.name + "」的" + meta.unit + "，共 " + spec.total + " 个",
      label: meta.text,
      url: spec.url,
      onDone: spec.onDone,
      onFail: spec.onFail
    });
    return td;
  }

  window.DcFocusOrder = { zh: zh, editable: editable, cell: cell };
})();
