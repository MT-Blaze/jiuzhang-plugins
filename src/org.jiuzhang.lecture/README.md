# 讲题台（org.jiuzhang.lecture）

独立插件、独立页签的讲题工作台（v0.1.0）。不把讲题界面塞进组卷插件；组卷排版、讲义排版、
题库等外部插件都可经宿主能力路由字典调用同一契约。

## 功能

- **逐题讲解**：按讲题清单展示当前题号/标题、题干（MathJax 本地公式渲染）、选项与题干配图；
  展开/收起答案与解析；一题多解时逐条渲染、主解在前并带标题，没有 `solutions` 时退回单值 `solution`。
- **知识点**：保守支持，展示标题、知识点 id 与说明；给了 `example_ids` 就列出关联例题，
  可切到例题讲解并返回知识点；没有例题只显示标题占位。
- **手写批注**：SVG 叠层，支持笔（4 色、3 档粗细）、橡皮、撤销/重做、清空；每题批注独立，
  按 `source + source_id + item_key` 保存，从同一来源重新进入可恢复。
- **首页**：没有会话时可粘贴题目 id 清单开讲，或按关键词搜索当前活跃题库选题，并显示最近讲题会话。
- **持久化**：最近会话与批注按工作区落 `data/workspaces/<id>/lecture_sessions.toml`；宿主未开放
  对应中继时显式提示并降级为页面内存。

## 被外部插件调起

清单声明命令：

```
org.jiuzhang.action.view.start_lecture  # 开始讲题
```

`context` 即讲题清单：

```json
{
  "title": "讲题标题",
  "source": "paper",
  "source_id": "来源记录 id，可空",
  "items": [
    { "kind": "question", "question_id": "q_xxxxxxxx", "number": 1,
      "section": "选择题", "score": 5, "note": "" },
    { "kind": "knowledge", "point_id": "", "title": "知识点标题",
      "example_ids": ["q_xxxxxxxx"], "note": "" }
  ]
}
```

`params_schema` 是封口 schema：顶层只收 `title/source/source_id/items`，清单项只收
`kind/question_id/number/section/score/note/point_id/title/example_ids`，多传键按 `BAD_PARAMS` 拒绝。
宿主转发 `command.execute` 后：

- 讲题台页签未打开时，宿主自动开页并等待 `plugin.activate` 就绪；
- 页签已打开时直接切换为新会话（同 `source + source_id` 的旧会话被替换，批注保留）；
- 回包 `{session_key, title, source, item_count}`。

调用方示例（另一个插件内）：

```js
hostCall("command.execute", {
  command_id: "org.jiuzhang.action.view.start_lecture",
  context: lectureContext
});
```

## 依赖与部署

- 宿主 `bank.get` / `bank.list`（公共题库检索另有宿主只读中继 `bank.search`）；
- 宿主中继 `lecture.sessions_load` / `lecture.sessions_save`，对应底座路由
  `GET/PUT /api/lecture-sessions`（写接口一次性写令牌，落工作区 TOML，载荷上限 512 KB）；
- **需要重启底座**：`/api/lecture-sessions` 是底座的启动期路由；更新底座代码后须重启一次底座，
  新路由才生效。未重启时讲题台照常可用，只是会话与批注只保留在页面内存并在页头提示；
- 运行在沙箱 iframe（不透明源），只经 `jzo-plugin/1` 与宿主通信，不直连数据库、文件系统、
  环境变量或网络；公式使用宿主本地 MathJax，全部资源离线可用。

## 许可

AGPL-3.0-only，全文见同目录 `LICENSE`。
