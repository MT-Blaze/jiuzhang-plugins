/**
 * ui_aux.js —— 辅助栏（sidebar.right）：模板管理、组件勾选、全参数与输出默认设置。
 *
 * 与画布帧共用同一份工作区配置；改动自动保存并通过 paper.config_changed 同步两帧。
 */
(function (global) {
  "use strict";

  function create(ctx) {
    var store = ctx.store;
    var state = store.state;
    var R = global.JzoPaperRender;
    var D = global.JzoPaperDefaults;
    var doc = global.document;
    var root = doc.getElementById("auxRoot");
    var esc = R.escapeHtml;

    function setPath(path, value) {
      var parts = path.split(".");
      var target = state.config;
      for (var i = 0; i < parts.length - 1; i += 1) {
        if (target[parts[i]] == null || typeof target[parts[i]] !== "object") target[parts[i]] = {};
        target = target[parts[i]];
      }
      target[parts[parts.length - 1]] = value;
    }

    function getPath(path) {
      var parts = path.split(".");
      var target = state.config;
      for (var i = 0; i < parts.length; i += 1) {
        if (target == null) return "";
        target = target[parts[i]];
      }
      return target;
    }

    function checkbox(path, label, extraClass) {
      var checked = Boolean(getPath(path));
      return '<label class="pg-check' + (extraClass ? " " + extraClass : "") + '"><input type="checkbox" data-aux-path="'
        + path + '" data-aux-type="bool"' + (checked ? " checked" : "") + "> " + esc(label) + "</label>";
    }

    function numberInput(path, label, min, max, step) {
      return '<label class="pg-field"><span>' + esc(label) + '</span><input class="pg-input" type="number" data-aux-path="'
        + path + '" data-aux-type="number" min="' + min + '" max="' + max + '" step="' + (step || 1)
        + '" value="' + esc(getPath(path)) + '"></label>';
    }

    function textInput(path, label, maxLength, placeholder) {
      return '<label class="pg-field"><span>' + esc(label) + '</span><input class="pg-input" type="text" data-aux-path="'
        + path + '" data-aux-type="string" maxlength="' + (maxLength || 80) + '" value="' + esc(getPath(path))
        + '" placeholder="' + esc(placeholder || "") + '"></label>';
    }

    function selectInput(path, label, options) {
      var value = String(getPath(path));
      return '<label class="pg-field"><span>' + esc(label) + '</span><select class="pg-select" data-aux-path="' + path
        + '" data-aux-type="string">' + options.map(function (opt) {
          return '<option value="' + esc(opt[0]) + '"' + (value === opt[0] ? " selected" : "") + ">" + esc(opt[1]) + "</option>";
        }).join("") + "</select></label>";
    }

    function listTextarea(path, label, hint, rows) {
      var value = getPath(path);
      var text = Array.isArray(value) ? value.join("\n") : "";
      return '<label class="pg-field pg-field-wide"><span>' + esc(label) + '</span><textarea class="pg-input pg-textarea" rows="'
        + (rows || 3) + '" data-aux-list="' + path + '" placeholder="' + esc(hint || "") + '">' + esc(text) + "</textarea></label>";
    }

    function templateCard(tpl, active) {
      var builtin = tpl.builtin;
      return `<div class="pg-aux-template${active ? " is-active" : ""}">
        <div class="pg-aux-template-main">
          <strong>${esc(tpl.name)}</strong>
          ${builtin ? '<span class="pg-tag">内置</span>' : '<span class="pg-tag">我的</span>'}
          ${active ? '<span class="pg-tag pg-tag-current">当前</span>' : ""}
          <p class="pg-help">${esc(tpl.description || "我的模板")}</p>
        </div>
        <div class="pg-aux-template-actions">
          <button type="button" class="pg-btn pg-btn-mini${active ? "" : " pg-btn-primary"}" data-template-apply="${esc(tpl.id)}">应用</button>
          ${builtin ? "" : '<button type="button" class="pg-btn pg-btn-mini" data-template-rename="' + esc(tpl.id) + '">重命名</button>'
            + '<button type="button" class="pg-btn pg-btn-mini pg-btn-danger-ghost" data-template-delete="' + esc(tpl.id) + '">删除</button>'}
        </div>
      </div>`;
    }

    function render() {
      if (!root) return;
      if (!state.config) {
        root.innerHTML = '<div class="pg-empty">正在读取组卷配置…</div>';
        return;
      }
      var c = state.config;
      var templates = store.templateList();
      var templateHtml = templates.map(function (tpl) {
        return templateCard(tpl, state.activeTemplateId === tpl.id);
      }).join("");
      var fontsLatin = [["times", "Times New Roman"], ["termes", "TeX Gyre Termes"], ["stix", "STIX Two"], ["xits", "XITS"],
        ["lm", "Latin Modern"], ["newcm", "New Computer Modern"], ["garamond", "EB Garamond"], ["pala", "Palatino"]];
      var fontsMath = [["stix", "STIX Two Math"], ["termes", "TeX Gyre Termes Math"], ["xits", "XITS Math"], ["newcm", "NewCM Math"]];
      var fontsCjk = [["fandol", "Fandol（TeX Live 自带）"], ["windows", "Windows 中文字体"], ["mac", "macOS 中文字体"], ["ubuntu", "Ubuntu 字体"]];
      var sections = c.components.sections;
      var labels = sections.labels;
      root.innerHTML = `
        <div class="pg-aux-head">
          <h2>组卷辅助栏</h2>
          <p class="pg-help">模板、组件与全参数按工作区持久化；改动自动保存并同步卷面。DOM 编辑卷面只近似呈现，字体与分页以「成品预览」为准。</p>
        </div>
        <section class="pg-aux-section">
          <h3>模板</h3>
          <div class="pg-aux-templates">${templateHtml}</div>
          <div class="pg-aux-actions">
            <button type="button" class="pg-btn pg-btn-primary pg-btn-mini" data-aux-action="save-template">基于当前复制另存</button>
            <button type="button" class="pg-btn pg-btn-mini" data-aux-action="import-json">导入 JSON</button>
            <button type="button" class="pg-btn pg-btn-mini" data-aux-action="export-json">导出 JSON</button>
          </div>
        </section>
        <section class="pg-aux-section">
          <h3>组件勾选</h3>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.cover.enabled", "卷头")}</div>
            <div class="pg-aux-sub">
              ${checkbox("components.cover.show_secret", "绝密★启用前")}
              ${checkbox("components.cover.show_exam_info", "考试信息行（页数/题数/满分/用时）")}
              ${textInput("components.cover.subject", "学科名", 24)}
              ${numberInput("components.cover.minutes", "考试用时（分钟）", 1, 600, 5)}
            </div>
          </div>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.notice.enabled", "注意事项")}</div>
            <div class="pg-aux-sub">
              ${textInput("components.notice.title", "标题", 24)}
              ${listTextarea("components.notice.items", "注意事项条目（每行一条）", "答卷前……", 4)}
            </div>
          </div>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.candidate.enabled", "考生信息")}</div>
            <div class="pg-aux-sub">
              ${selectInput("components.candidate.layout", "排布", [["inline", "同行"], ["block", "分行"]])}
              <label class="pg-field pg-field-wide"><span>字段（逗号分隔）</span>
                <input class="pg-input" type="text" data-aux-list="components.candidate.fields" value="${esc((c.components.candidate.fields || []).join("，"))}"></label>
            </div>
          </div>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.sections.enabled", "大题分区（按题型 + 分值说明）")}</div>
            <div class="pg-aux-sub">
              ${checkbox("components.sections.show_scores", "显示题分/说明")}
              ${checkbox("components.sections.show_description", "考试卷使用完整说明文案")}
              ${selectInput("components.sections.number_mode", "题号方式", [["continuous", "连续编号"], ["gaokao19", "19 题固定起点（1/9/12/15）"]])}
              <div class="pg-aux-label-grid">
                ${["single_choice", "multiple_choice", "fill_blank", "solution", "proof"].map(function (type) {
                  return textInput("components.sections.labels." + type, D.QUESTION_TYPE_NAMES[type] + "分区名", 24);
                }).join("")}
              </div>
              <p class="pg-help">大题顺序可在编辑卷面每个大题标题右侧用 ↑ / ↓ 调整；当前顺序：${esc(sections.order.join(" → "))}</p>
            </div>
          </div>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.questions.enabled", "题目区（必选）")}</div>
          </div>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.answer_area.enabled", "作答留白（解答题）")}</div>
            <div class="pg-aux-sub">
              ${checkbox("components.answer_area.show_space", "学生版显示留白")}
              ${numberInput("components.answer_area.solution_space_cm", "全卷默认留白（cm，0–30）", 0, 30, 0.5)}
              <p class="pg-help">单题可在左栏已选题卡或卷面悬浮条覆盖（支持 -1/-0.5/+0.5/+1 与按行数）。</p>
            </div>
          </div>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.page_header.enabled", "页眉")}</div>
            <div class="pg-aux-sub">${textInput("components.page_header.text", "页眉文案", 80)}</div>
          </div>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.page_footer.enabled", "页脚（第 X 页（共 Y 页））")}</div>
            <div class="pg-aux-sub">${textInput("components.page_footer.text", "页脚文案（可用 {page} / {pages}）", 100)}</div>
          </div>
          <div class="pg-aux-component">
            <div class="pg-aux-component-head">${checkbox("components.answer_sheet.enabled", "答题卡（A3 横版）")}</div>
            <div class="pg-aux-sub">
              ${textInput("components.answer_sheet.exam_title", "考试名称", 80)}
              ${textInput("components.answer_sheet.title", "答题卡标题", 60)}
              <label class="pg-field pg-field-wide"><span>信息栏字段（逗号分隔）</span>
                <input class="pg-input" type="text" data-aux-list="components.answer_sheet.fields" value="${esc((c.components.answer_sheet.fields || []).join("，"))}"></label>
              ${listTextarea("components.answer_sheet.notice_items", "答题卡注意事项（每行一条）", "", 3)}
            </div>
          </div>
        </section>
        <section class="pg-aux-section">
          <h3>全参数</h3>
          <h4>页面与页边距（A4）</h4>
          <div class="pg-aux-grid4">
            ${numberInput("page.margin_top", "上边距 cm", 0.8, 6, 0.1)}
            ${numberInput("page.margin_bottom", "下边距 cm", 0.8, 6, 0.1)}
            ${numberInput("page.margin_left", "左边距 cm", 0.8, 6, 0.1)}
            ${numberInput("page.margin_right", "右边距 cm", 0.8, 6, 0.1)}
          </div>
          <h4>字体</h4>
          <div class="pg-aux-grid3">
            ${selectInput("fonts.latin", "西文字体", fontsLatin)}
            ${selectInput("fonts.math", "数学字体", fontsMath)}
            ${selectInput("fonts.cjk", "中文字体", fontsCjk)}
          </div>
          <h4>字号 / 行距（bp，照搬参考默认）</h4>
          <div class="pg-aux-typo-grid">
            ${numberInput("typography.title_size", "主标题字号", 6, 60, 0.5)}
            ${numberInput("typography.title_leading", "主标题行距", 6, 80, 0.5)}
            ${numberInput("typography.subject_size", "学科字号", 6, 60, 0.5)}
            ${numberInput("typography.subject_leading", "学科行距", 6, 80, 0.5)}
            ${numberInput("typography.subtitle_size", "副标题字号", 6, 60, 0.5)}
            ${numberInput("typography.subtitle_leading", "副标题行距", 6, 80, 0.5)}
            ${numberInput("typography.section_size", "大题头字号", 6, 60, 0.5)}
            ${numberInput("typography.section_leading", "大题头行距", 6, 80, 0.5)}
            ${numberInput("typography.body_size", "正文字号", 6, 60, 0.5)}
            ${numberInput("typography.body_leading", "正文行距", 6, 80, 0.5)}
          </div>
          <h4>答案与默认分值</h4>
          <div class="pg-aux-grid3">
            ${selectInput("answer.mode", "集中答案版方式", [["with_questions", "题目＋答案"], ["answers_only", "单独答案"]])}
            ${checkbox("answer.append_to_paper", "集中答案附在学生版卷末")}
          </div>
          <div class="pg-aux-grid5">
            ${numberInput("scores.single_choice", "单选默认分", 0, 100, 1)}
            ${numberInput("scores.multiple_choice", "多选默认分", 0, 100, 1)}
            ${numberInput("scores.fill_blank", "填空默认分", 0, 100, 1)}
            ${numberInput("scores.solution", "解答默认分", 0, 100, 1)}
            ${numberInput("scores.proof", "证明默认分", 0, 100, 1)}
          </div>
          <h4>输出默认设置</h4>
          <div class="pg-aux-grid3">
            ${selectInput("output.default_view", "打开时默认视图", [["edit", "编辑卷面"], ["pdf", "成品预览"]])}
            ${selectInput("output.default_mode", "默认输出看式", [["student", "学生版"], ["explain", "解析版"], ["inplace", "答案原位版"], ["answers", "集中答案版"], ["sheet", "答题卡"]])}
            ${numberInput("output.zoom", "默认缩放（0.5–1.6）", 0.5, 1.6, 0.1)}
          </div>
        </section>
        <section class="pg-aux-section">
          <h3>输出环境</h3>
          <p class="pg-help">pandoc：${state.pandoc && state.pandoc.available ? esc(state.pandoc.message || "已就绪") : esc((state.pandoc && state.pandoc.message) || "检测中…")}</p>
          <p class="pg-help">TeX：成品预览与 PDF 由本机 XeLaTeX（exam-zh）编译；若编译失败会在成品预览区给出诊断。</p>
          <div class="pg-aux-actions">
            <button type="button" class="pg-btn pg-btn-primary" data-aux-action="sync">保存并同步到卷面</button>
          </div>
        </section>`;
    }

    function copyText(text) {
      try {
        if (global.navigator && global.navigator.clipboard && global.navigator.clipboard.writeText) {
          global.navigator.clipboard.writeText(text);
          return true;
        }
      } catch (error) { /* 回退 execCommand */ }
      try {
        var area = doc.createElement("textarea");
        area.value = text;
        area.style.position = "fixed";
        area.style.opacity = "0";
        doc.body.appendChild(area);
        area.select();
        var ok = doc.execCommand("copy");
        doc.body.removeChild(area);
        return ok;
      } catch (error) { return false; }
    }

    function bind() {
      if (!root) return;
      root.addEventListener("input", function (event) {
        var target = event.target;
        if (!target) return;
        var path = target.getAttribute("data-aux-path");
        if (path && target.getAttribute("data-aux-type") !== "bool" && target.tagName !== "SELECT") {
          var type = target.getAttribute("data-aux-type");
          setPath(path, type === "number" ? Number(target.value) : target.value);
          store.queueConfigSave(650, "aux");
        }
        var listPath = target.getAttribute("data-aux-list");
        if (listPath && target.tagName !== "SELECT") {
          var rawList = target.getAttribute("data-aux-list");
          var value = String(target.value || "");
          var items = rawList.indexOf("fields") >= 0 ? value.split(/[，,\n]/) : value.split(/\n/);
          items = items.map(function (item) { return item.trim(); }).filter(Boolean);
          if (rawList === "components.candidate.fields" || rawList === "components.answer_sheet.fields") {
            setPath(rawList, items);
          } else {
            setPath(rawList, items);
          }
          store.queueConfigSave(650, "aux");
        }
      });
      root.addEventListener("change", function (event) {
        var target = event.target;
        if (!target) return;
        var path = target.getAttribute("data-aux-path");
        if (path) {
          var type = target.getAttribute("data-aux-type");
          var value;
          if (type === "bool") value = target.checked;
          else if (type === "number") value = target.value === "" ? 0 : Number(target.value);
          else value = target.value;
          setPath(path, value);
          if (type === "bool" || target.tagName === "SELECT") {
            store.touchConfig({ source: "aux", parts: "aux", delay: 250 });
          } else {
            store.queueConfigSave(250, "aux");
          }
          return;
        }
        var listPath = target.getAttribute("data-aux-list");
        if (listPath && target.tagName === "SELECT") {
          var items = String(target.value || "").split(/[，,]/).map(function (item) { return item.trim(); }).filter(Boolean);
          setPath(listPath, items);
          store.touchConfig({ source: "aux", parts: "aux", delay: 250 });
        }
      });
      root.addEventListener("click", function (event) {
        var target = event.target;
        if (!target) return;
        var apply = target.closest("[data-template-apply]");
        if (apply) { store.applyTemplate(apply.getAttribute("data-template-apply")); return; }
        var rename = target.closest("[data-template-rename]");
        if (rename) {
          var renameId = rename.getAttribute("data-template-rename");
          var current = state.templates.filter(function (item) { return item.id === renameId; })[0];
          ctx.modal.open({
            title: "重命名模板", value: current ? current.name : "", maxLength: 24, confirmText: "保存名称",
            onConfirm: function (value) { if (value && value.trim()) store.renameTemplate(renameId, value); }
          });
          return;
        }
        var del = target.closest("[data-template-delete]");
        if (del) {
          var deleteId = del.getAttribute("data-template-delete");
          ctx.modal.open({
            title: "删除模板", message: "只删除这套「我的模板」，不影响当前卷面与题库。", input: false,
            danger: true, confirmText: "删除模板",
            onConfirm: function () { store.deleteTemplate(deleteId); }
          });
          return;
        }
        var action = target.closest("[data-aux-action]");
        if (!action) return;
        var name = action.getAttribute("data-aux-action");
        if (name === "save-template") {
          ctx.modal.open({
            title: "另存为我的模板",
            message: "把当前组件勾选与全部参数保存为工作区模板，可再次应用。",
            value: "我的组卷模板", maxLength: 24, confirmText: "保存模板",
            onConfirm: function (value) { store.saveAsTemplate(value || "我的组卷模板"); }
          });
        } else if (name === "export-json") {
          var json = store.exportTemplateJson();
          ctx.modal.open({
            title: "导出模板 JSON", message: "全选复制下方 JSON 保存到本地文件；可再次导入。",
            value: json, multiline: true, wide: true, confirmText: "复制并关闭",
            onConfirm: function (value) { if (copyText(value)) ctx.toast("已复制模板 JSON"); }
          });
        } else if (name === "import-json") {
          ctx.modal.open({
            title: "导入模板 JSON", message: "粘贴之前导出的 JSON；同 id 模板会分配新 id 追加，不覆盖已有模板。",
            value: "", multiline: true, wide: true, confirmText: "导入",
            validate: function (value) {
              try { JSON.parse(String(value || "")); return ""; } catch (error) { return "JSON 解析失败：" + error.message; }
            },
            onConfirm: function (value) {
              try { store.importTemplateJson(value); } catch (error) { ctx.toast(error.message); }
            }
          });
        } else if (name === "sync") {
          store.saveConfigNow({ source: "aux", force: true }).then(function () {
            ctx.toast("已保存配置并同步到卷面");
          }).catch(function (error) {
            ctx.toast("保存失败：" + store.errorText(error));
          });
        }
      });
    }

    return { render: render, bind: bind };
  }

  global.JzoPaperAux = { create: create };
})(window);
