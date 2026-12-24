/**
 * 数据看板热力图与四张卡片回归（Node 直跑，带最小 DOM 替身，不依赖浏览器）。
 *
 *   node tests/test_dashboard_heatmap.js
 *
 * 钉住 2026-12-20 用户口径：
 *   1. 首次进入默认显示近一周（7 格），按钮 aria-pressed 只有 week=true；
 *   2. 切档只在前端切片，标题随档位更新，aria-pressed 同步；
 *   3. 所有用户可见文案把「战绩」改为「数据」，默认标题为「近一周录题数据」；
 *   4. 「待审核」= 宿主 pending.batch_list 返回的批次 pending_count 之和（实时），
 *      「已落库」= 总题数；pending.batch_list 失败时待审显示「—」且看板不崩。
 */
"use strict";

const fs = require("fs");
const path = require("path");
const assert = require("assert");
const vm = require("vm");

const ROOT = path.resolve(__dirname, "..");
const PLUGIN = path.join(ROOT, "src/org.jiuzhang.bank-engine");
const DIST = path.join(PLUGIN, "dist");

const PENDING_BATCHES = [
  { batch_id: "B-085", pending_count: 15 },
  { batch_id: "B-086", pending_count: 20 },
  { batch_id: "B-088", pending_count: 19 },
  { batch_id: "B-089", pending_count: 16 },
  { batch_id: "B-090", pending_count: 18 },
  { batch_id: "B-091", pending_count: 18 },
  { batch_id: "B-092", pending_count: 18 },
  { batch_id: "B-093", pending_count: 19 },
  { batch_id: "B-094", pending_count: 18 },
  { batch_id: "B-095", pending_count: 20 },
  { batch_id: "B-096", pending_count: 19 },
  { batch_id: "B-098", pending_count: 18 },
  { batch_id: "B-001", pending_count: 0 }
];   // 求和 = 218（与运行中 65496 的 /api/pending/batches 实时口径一致）

function makeDom() {
  const byId = new Map();

  function matches(node, selector) {
    if (selector.charAt(0) === ".") {
      return node.className.split(/\s+/).indexOf(selector.slice(1)) >= 0;
    }
    return node.tagName === selector.toUpperCase();
  }

  function descendants(node, out) {
    const result = out || [];
    node.children.forEach((child) => {
      result.push(child);
      descendants(child, result);
    });
    return result;
  }

  function makeElement(tag) {
    const node = {
      nodeType: 1,
      tagName: String(tag).toUpperCase(),
      _id: "",
      _className: "",
      _text: "",
      children: [],
      attrs: {},
      style: {},
      hidden: false,
      _listeners: {},
      get id() { return this._id; },
      set id(value) {
        this._id = value == null ? "" : String(value);
        if (this._id) byId.set(this._id, this);
      },
      get className() { return this._className; },
      set className(value) { this._className = value == null ? "" : String(value); },
      get textContent() { return this._text; },
      set textContent(value) {
        this._text = value == null ? "" : String(value);
        if (this._text === "") this.children = [];
      },
      setAttribute(name, value) {
        this.attrs[String(name)] = String(value);
        if (name === "id") this.id = value;
        if (name === "class") this.className = value;
      },
      getAttribute(name) {
        return Object.prototype.hasOwnProperty.call(this.attrs, String(name))
          ? this.attrs[String(name)] : null;
      },
      addEventListener(type, handler) {
        (this._listeners[type] || (this._listeners[type] = [])).push(handler);
      },
      _adopt(children) {
        children.forEach((child) => {
          child.parentNode = this;
          this.children.push(child);
        });
      },
      appendChild(child) {
        if (!child) return child;
        if (child.isFragment) {
          this._adopt(child.children);
          child.children = [];
          return child;
        }
        this._adopt([child]);
        return child;
      },
      insertBefore(child, reference) {
        const items = child && child.isFragment ? child.children.slice() : [child];
        if (child && child.isFragment) child.children = [];
        let index = reference ? this.children.indexOf(reference) : -1;
        if (index < 0) index = this.children.length;
        items.forEach((item, offset) => {
          if (!item) return;
          item.parentNode = this;
          this.children.splice(index + offset, 0, item);
        });
        return child;
      },
      removeChild(child) {
        const index = this.children.indexOf(child);
        if (index >= 0) this.children.splice(index, 1);
        return child;
      },
      querySelector(selector) {
        return descendants(this).find((item) => matches(item, selector)) || null;
      },
      querySelectorAll(selector) {
        return descendants(this).filter((item) => matches(item, selector));
      },
      click() {
        (this._listeners.click || []).forEach((handler) => {
          handler({ type: "click", target: this, preventDefault() {} });
        });
      }
    };
    return node;
  }

  const root = makeElement("div");
  root.id = "root";
  root.hidden = true;

  const documentObj = {
    getElementById(id) { return byId.get(String(id)) || null; },
    createElement(tag) { return makeElement(tag); },
    createDocumentFragment() {
      return {
        isFragment: true,
        children: [],
        appendChild(child) {
          if (child) this.children.push(child);
          return child;
        }
      };
    },
    querySelectorAll(selector) {
      return descendants(root).filter((item) => matches(item, selector));
    }
  };

  return { root: root, document: documentObj };
}

function makeDays() {
  const days = [];
  for (let i = 364; i >= 0; i -= 1) {
    const date = new Date(Date.UTC(2026, 11, 20) - i * 86400000);
    days.push({ date: date.toISOString().slice(0, 10), count: i < 7 ? 1 : 0 });
  }
  return days;
}

function createHarness(options) {
  options = options || {};
  const dom = makeDom();
  const messageListeners = [];
  const counts = { stats: 0, heatmap: 0, pending: 0 };
  let pendingBatches = options.pendingBatches || PENDING_BATCHES;
  let pendingFails = Boolean(options.pendingFails);

  function dispatchMessage(data, source) {
    messageListeners.forEach((handler) => handler({ data: data, source: source }));
  }

  function respond(message, ok, body) {
    setTimeout(() => {
      dispatchMessage({
        protocol: "jzo-plugin/1",
        id: message.id,
        kind: "response",
        ok: ok,
        ...(ok ? { result: body } : { error: body })
      }, host);
    }, 0);
  }

  const host = {
    postMessage(message) {
      if (!message || message.protocol !== "jzo-plugin/1") return;
      if (message.kind !== "request") return;
      if (message.method === "bank.dashboard_stats") {
        counts.stats += 1;
        // 新契约：题库接口只回报自己的三个数（待审核不在这里）。
        respond(message, true, {
          date: "2026-12-20", total_questions: 1264, today_added: 133,
          stored_total: 1264
        });
        return;
      }
      if (message.method === "bank.dashboard_heatmap") {
        counts.heatmap += 1;
        respond(message, true, makeDays());
        return;
      }
      if (message.method === "pending.batch_list") {
        counts.pending += 1;
        if (pendingFails) {
          respond(message, false, { code: "HOST_404", message: "中转站接口不可用" });
        } else {
          respond(message, true, { batches: pendingBatches });
        }
      }
    }
  };

  const windowObj = {
    parent: host,
    addEventListener(type, handler) {
      if (type === "message") messageListeners.push(handler);
    },
    setTimeout: (fn, ms) => setTimeout(fn, ms),
    clearTimeout: (timer) => clearTimeout(timer),
    DbMeta: {
      ensureDictionary(call, done) { if (typeof done === "function") done(); }
    },
    DbDedupe: {
      create() {
        return { node: dom.document.createElement("div"), refresh() {} };
      }
    }
  };

  const context = vm.createContext({
    window: windowObj,
    document: dom.document,
    setTimeout: setTimeout,
    clearTimeout: clearTimeout,
    Promise: Promise,
    Map: Map,
    console: console
  });
  vm.runInContext(fs.readFileSync(path.join(DIST, "plugin_ui.js"), "utf8"),
    context, { filename: "plugin_ui.js" });
  vm.runInContext(fs.readFileSync(path.join(DIST, "plugin.js"), "utf8"),
    context, { filename: "plugin.js" });

  return {
    dom: dom,
    counts: counts,
    activate() {
      dispatchMessage({
        protocol: "jzo-plugin/1", id: "act1", kind: "request",
        method: "plugin.activate", payload: { slot: "stage.center" }
      }, host);
    },
    notify(event) {
      dispatchMessage({
        protocol: "jzo-plugin/1", kind: "notification", event: event, payload: {}
      }, host);
    },
    setPendingBatches(batches) { pendingBatches = batches; }
  };
}

function cardValues(documentObj) {
  const cards = documentObj.getElementById("dbCards");
  const values = {};
  cards.querySelectorAll(".db-card").forEach((card) => {
    values[card.getAttribute("data-kind")] =
      card.querySelector(".db-card-value").textContent;
  });
  return values;
}

function wait(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function scenarioCardsAndHeatmap() {
  const harness = createHarness();
  harness.activate();
  await wait(30);

  const doc = harness.dom.document;
  const title = doc.getElementById("dbHeatTitle");
  const grid = doc.getElementById("dbHeatmap");
  const buttons = doc.querySelectorAll(".db-range-btn");
  const sub = harness.dom.root.querySelector(".db-sub");

  assert.strictEqual(title.textContent, "近一周录题数据");
  assert.strictEqual(sub.textContent, "录题数据一览 · 数据来自当前活跃题库（只读）");
  assert.deepStrictEqual(cardValues(doc), {
    total: "1264", today: "133", pending: "218", stored: "1264"
  });
  assert.deepStrictEqual(buttons.map((b) => b.getAttribute("data-range")),
    ["week", "month", "year"]);
  assert.deepStrictEqual(buttons.map((b) => b.getAttribute("aria-pressed")),
    ["true", "false", "false"]);
  assert.ok(grid.className.split(/\s+/).includes("db-heatmap--week"));
  assert.strictEqual(grid.children.length, 7);
  assert.strictEqual(harness.counts.heatmap, 1);
  assert.strictEqual(harness.counts.stats, 1);
  assert.strictEqual(harness.counts.pending, 1);

  buttons[2].click();
  assert.strictEqual(title.textContent, "过去 365 天录题数据");
  assert.deepStrictEqual(buttons.map((b) => b.getAttribute("aria-pressed")),
    ["false", "false", "true"]);
  assert.ok(grid.className.split(/\s+/).includes("db-heatmap--year"));
  assert.strictEqual(harness.counts.heatmap, 1, "切档只在本地切片，不重新请求热力图");

  buttons[1].click();
  assert.strictEqual(title.textContent, "近一月录题数据");
  assert.deepStrictEqual(buttons.map((b) => b.getAttribute("aria-pressed")),
    ["false", "true", "false"]);
  assert.strictEqual(grid.children.length, 35);

  buttons[0].click();
  assert.strictEqual(title.textContent, "近一周录题数据");
  assert.deepStrictEqual(buttons.map((b) => b.getAttribute("aria-pressed")),
    ["true", "false", "false"]);
  assert.strictEqual(grid.children.length, 7);

  // 待审核池变动：system.pending_updated 触发刷新，待审卡跟着变。
  harness.setPendingBatches([
    { batch_id: "B-085", pending_count: 200 },
    { batch_id: "B-001", pending_count: 0 }
  ]);
  harness.notify("system.pending_updated");
  await wait(380);
  assert.deepStrictEqual(cardValues(doc), {
    total: "1264", today: "133", pending: "200", stored: "1264"
  });
  assert.strictEqual(harness.counts.pending, 2);
  assert.strictEqual(harness.counts.stats, 2);
  assert.strictEqual(title.textContent, "近一周录题数据");
}

async function scenarioPendingUnavailable() {
  const harness = createHarness({ pendingFails: true });
  harness.activate();
  await wait(30);

  const doc = harness.dom.document;
  assert.deepStrictEqual(cardValues(doc), {
    total: "1264", today: "133", pending: "—", stored: "1264"
  });
  assert.strictEqual(doc.getElementById("dbHeatTitle").textContent, "近一周录题数据");
  assert.ok(doc.getElementById("dbHeatmap").className.split(/\s+/).includes("db-heatmap--week"));
  assert.strictEqual(doc.getElementById("dbHeatmap").children.length, 7);
  assert.strictEqual(doc.querySelectorAll(".db-error").length, 0,
    "待审核通道失败只降级为「—」，不能把整张看板打成错误");
  assert.strictEqual(harness.counts.stats, 1);
  assert.strictEqual(harness.counts.heatmap, 1);
  assert.strictEqual(harness.counts.pending, 1);
}

async function main() {
  for (const file of ["plugin.js", "plugin_ui.js", "plugin.toml"]) {
    const full = file === "plugin.toml"
      ? path.join(PLUGIN, file) : path.join(DIST, file);
    assert(!fs.readFileSync(full, "utf8").includes("战绩"),
      `${file} 不得残留「战绩」`);
  }
  await scenarioCardsAndHeatmap();
  await scenarioPendingUnavailable();
  console.log("ok test_dashboard_heatmap: 默认近一周 / 切档 / 实时待审池 / 降级 / 文案数据 断言通过");
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
