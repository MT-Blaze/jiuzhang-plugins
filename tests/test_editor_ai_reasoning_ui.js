/**
 * API 配置页「思考档位」控件回归（Node 直跑，不依赖浏览器）。
 *
 *   node tests/test_editor_ai_reasoning_ui.js
 *
 * 钉住：思考档位按 assignment.reasoning_options 渲染并回填；拉取模型后按模型
 * 刷新 datalist；保存 payload 带 reasoning_effort；回读不一致必须报错。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");

const ROOT = path.resolve(__dirname, "..");
global.window = global;

class FakeNode {
  constructor(tag) {
    this.tagName = String(tag || "").toUpperCase();
    this.children = [];
    this.attrs = Object.create(null);
    this.listeners = Object.create(null);
    this.value = "";
    this.className = "";
    this.id = "";
    this.type = "";
    this.disabled = false;
    this.maxLength = 0;
    this._text = "";
  }
  get textContent() { return this._text; }
  set textContent(value) {
    this._text = String(value == null ? "" : value);
    if (this._text === "") this.children = [];
  }
  appendChild(child) { this.children.push(child); return child; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null; }
  removeAttribute(name) { delete this.attrs[name]; }
  addEventListener(type, handler) { this.listeners[type] = handler; }
  click() { if (this.listeners.click) this.listeners.click({ target: this }); }
  fire(type) { if (this.listeners[type]) this.listeners[type]({ target: this }); }
}

function walk(node, out = []) {
  out.push(node);
  node.children.forEach((child) => walk(child, out));
  return out;
}

function findByText(root, text) {
  return walk(root).find((node) => node.textContent === text);
}

function buildDom() {
  const ids = Object.create(null);
  ["epAiName", "epAiBase", "epAiKey", "epAiConfigMsg", "epAiPoolList", "epAiAssignList"]
    .forEach((id) => { const node = new FakeNode("div"); node.id = id; ids[id] = node; });
  return {
    ids,
    createElement(tag) { return new FakeNode(tag); },
    getElementById(id) { return ids[id] || null; },
  };
}

loadCopilot();
let cluster;
let modelResult;
let assignReply;
const assignCalls = [];
const docks = [];
const warns = [];
let dom;
let copilot;

function loadCopilot() {
  new Function("window", fs.readFileSync(
    path.join(ROOT, "src/org.jiuzhang.editor/dist/ui_ai_copilot.js"), "utf8"))(global);
}

function setup() {
  dom = buildDom();
  global.document = dom;
  cluster = {
    tasks: [
      { key: "ocr", label: "视觉识别(OCR)" },
      { key: "mineru", label: "MinerU 云端解析" },
    ],
    accounts: [{ id: "acc_0123456789", name: "DS", base_url: "https://ygxnhzy.cn/v1", configured: true }],
    assignments: {
      ocr: {
        account_id: "acc_0123456789", account_name: "DS",
        model: "DeepSeek-V4.1-Flash", reasoning_effort: "high",
        reasoning_options: ["low", "high", "max"], ready: true,
      },
      mineru: {
        account_id: "acc_0123456789", account_name: "DS", model: "mineru",
        reasoning_effort: "", reasoning_options: [], ready: true,
      },
    },
  };
  modelResult = {
    ok: true, host: "ygxnhzy.cn", models: ["DeepSeek-V4.1-Flash", "gpt-5"],
    reasoning_levels: { "gpt-5": ["minimal", "low", "medium", "high", "xhigh"] },
  };
  assignReply = null;
  assignCalls.length = 0;
  docks.length = 0;
  warns.length = 0;
  const state = {};
  copilot = global.JzoEditorAiCopilot.create({
    coreState: { state },
    dom: { aiConfigModalEl: new FakeNode("section") },
    el: (tag, cls, text) => {
      const node = new FakeNode(tag);
      node.className = cls || "";
      node.textContent = text == null ? "" : text;
      return node;
    },
    hostCall(method, payload) {
      if (method === "ai.center") return Promise.resolve(cluster);
      if (method === "ai.models") return Promise.resolve(modelResult);
      if (method === "ai.assign") {
        assignCalls.push(payload);
        const reply = assignReply || {
          ...cluster,
          assignments: {
            ...cluster.assignments,
            [payload.task]: {
              account_id: payload.account_id, account_name: "DS",
              model: payload.model, reasoning_effort: payload.reasoning_effort || "",
              reasoning_options: [], ready: true,
            },
          },
        };
        cluster = reply;
        return Promise.resolve(reply);
      }
      return Promise.resolve({});
    },
    dock(message, kind, tag) { docks.push({ message, kind, tag }); },
    dockWarn(message, detail) { warns.push({ message, detail }); },
    errorDetail(error) { return String((error && error.message) || error || ""); },
    toast() {}, publish() {}, openModal() {}, closeModal() {},
    openView() {}, closeView() {},
    bindSwitcher() {}, setSwitcher() {},
    itemImage() { return null; }, parsedOf() { return {}; },
    documentFor() { return { problems: [] }; }, metaFor() { return null; },
    markDirty() {}, refreshRow() {}, writeBackSourceText() {},
    mergeStemSource() { return ""; }, mergeSolutionSource() { return ""; },
    writeMeta() {}, refreshQMeta() {},
  });
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

function taskRow(key) {
  return walk(dom.ids.epAiAssignList)
    .find((node) => node.getAttribute("data-task") === key);
}

function effortInput(row) {
  return walk(row).find((node) => /ep-ai-effort/.test(node.className));
}

function modelInput(row) {
  return walk(row).find((node) => /ep-ai-input/.test(node.className) && !/ep-ai-effort/.test(node.className));
}

function effortOptions(row) {
  const list = walk(row).find((node) => node.tagName === "DATALIST" && /^epAiEfforts-/.test(node.id));
  return list ? list.children.map((node) => node.value) : [];
}

async function main() {
  setup();
  copilot.openConfig();
  await flush();
  await flush();

  const ocr = taskRow("ocr");
  assert.ok(ocr, "应渲染 OCR 任务行");
  const effort = effortInput(ocr);
  assert.ok(effort, "非 MinerU 任务应显示思考档位控件");
  assert.strictEqual(effort.value, "high", "加载 cluster 时应回填已有档位");
  assert.ok(/思考档位/.test(effort.getAttribute("aria-label") || ""));
  assert.strictEqual(effort.getAttribute("placeholder"), "思考档位（自动）");
  assert.deepStrictEqual(effortOptions(ocr), ["low", "high", "max"]);
  assert.strictEqual(effortInput(taskRow("mineru")), undefined, "MinerU 任务不显示思考档位");

  // 拉取模型后按当前模型刷新档位选项。
  findByText(ocr, "拉取模型").click();
  await flush();
  const model = modelInput(ocr);
  model.value = "gpt-5";
  model.fire("input");
  const options = effortOptions(taskRow("ocr"));
  assert.deepStrictEqual(options, ["minimal", "low", "medium", "high", "xhigh"],
    "拉取模型后应按当前模型刷新档位选项: " + options.join(","));

  // 保存 payload 带 reasoning_effort，回读一致才算成功。
  const row = taskRow("ocr");
  modelInput(row).value = "gpt-5";
  effortInput(row).value = "high";
  findByText(row, "保存指派").click();
  await flush();
  await flush();
  assert.deepStrictEqual(assignCalls[0], {
    task: "ocr", account_id: "acc_0123456789", model: "gpt-5", reasoning_effort: "high",
  });
  assert.ok(docks.some((item) => item.tag === "ai.assign"), "成功后应写 dock");
  assert.strictEqual(effortInput(taskRow("ocr")).value, "high", "重渲染后应回填提交档位");
  assert.ok(dom.ids.epAiConfigMsg.textContent.includes("思考档位 high"));

  // 服务端回读档位不一致 → 必须报错而不是显示成功。
  const lastRow = taskRow("ocr");
  effortInput(lastRow).value = "max";
  assignReply = {
    ...cluster,
    assignments: {
      ...cluster.assignments,
      ocr: {
        account_id: "acc_0123456789", account_name: "DS", model: "gpt-5",
        reasoning_effort: "", reasoning_options: [], ready: true,
      },
    },
  };
  const beforeWarn = warns.length;
  findByText(lastRow, "保存指派").click();
  await flush();
  await flush();
  assert.strictEqual(warns.length, beforeWarn + 1, "回读档位不一致应 dockWarn");
  assert.ok(dom.ids.epAiConfigMsg.textContent.includes("指派没有落地"));
  assert.ok(dom.ids.epAiConfigMsg.textContent.includes("档位 max → 自动"));

  // 留空＝自动，允许保存空串并回读一致。
  const emptyRow = taskRow("ocr");
  effortInput(emptyRow).value = "";
  assignReply = {
    ...cluster,
    assignments: {
      ...cluster.assignments,
      ocr: {
        account_id: "acc_0123456789", account_name: "DS", model: "gpt-5",
        reasoning_effort: "", reasoning_options: [], ready: true,
      },
    },
  };
  findByText(emptyRow, "保存指派").click();
  await flush();
  await flush();
  assert.strictEqual(assignCalls[assignCalls.length - 1].reasoning_effort, "");
  assert.ok(dom.ids.epAiConfigMsg.textContent.includes("已把「"));
  console.log("test_editor_ai_reasoning_ui: ok");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
