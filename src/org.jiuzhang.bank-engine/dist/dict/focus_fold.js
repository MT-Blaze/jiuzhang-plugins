/**
 * 考点树的展开状态记忆：按 sync / round1 / round2 三棵树各自独立。
 *
 * 只记「展开」的节点；没有记录就是默认全折叠（章和讲都收起）。
 * 新节点 ID 不在记录里，自然也是收起；删节点留下的旧 ID 不影响渲染。
 * 浏览器存储由宿主 JzoLocalPrefs 代写，插件源码不直接碰浏览器存储。
 */
(function () {
  "use strict";

  var KEY_PREFIX = "dict.focus.fold.v1.";
  var memory = {};

  function compact(raw) {
    var out = {};
    if (!raw || typeof raw !== "object") return out;
    Object.keys(raw).forEach(function (id) {
      if (raw[id] === true) out[id] = true;
    });
    return out;
  }

  function load(tree) {
    var prefs = window.JzoLocalPrefs;
    var raw = prefs ? prefs.read(KEY_PREFIX + tree, null) : memory[tree];
    return {
      chapters: compact(raw && raw.chapters),
      talks: compact(raw && raw.talks)
    };
  }

  function save(tree, state) {
    var clean = {
      chapters: compact(state && state.chapters),
      talks: compact(state && state.talks)
    };
    memory[tree] = clean;
    if (window.JzoLocalPrefs) window.JzoLocalPrefs.write(KEY_PREFIX + tree, clean);
  }

  /** 新建讲后立刻展开它，让自动补的默认考点马上可见，不靠再次点击展开。 */
  function expandTalk(tree, state, talkId) {
    state.talks[talkId] = true;
    save(tree, state);
  }

  window.DcFocusFold = { load: load, save: save, expandTalk: expandTalk };
})();
