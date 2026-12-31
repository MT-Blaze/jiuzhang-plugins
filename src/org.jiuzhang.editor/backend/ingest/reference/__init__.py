"""参考项目 MathBank 模块移植包（只读参考实现，不直接对外暴露路由）。

来源：https://github.com/JudgePeach/math-question-bank （GNU AGPL-3.0-only）
移植文件：
  - 2026-12-25：content_locks.py / question_assets.py / fillin_placeholders.py / math_markdown.py
  - 2026-12-26（录制识别链路重构）：
    pdf_prompts.py / parsing_pipeline.py / parsing_structures.py /
    figure_common.py / figure_layout.py / figure_geo.py / figure_repair.py
  - 2026-12-27（答案/解析回填写回对齐）：
    output_fidelity.py / image_references.py；共享纯函数
    fraction_style.py / latex_preflight.py / latex_diagnostics.py / latex_rules.py
    放在 jzo_plugin_sdk/content/（editor 与 paper-gen 共用）。
修改：2026-12-25 九章算子——仅把绝对导入 ``mathbank.*`` 改为包内相对导入，
      ``image_layout`` / ``ai_knowledge_points`` 两处惰性依赖改为安全降级（未引入），
      其余算法逐字保留。
      2026-12-26——整卷拆题后处理与插图归属修复按九章题目契约与待审池资产适配，
      去掉参考任务系统/上传目录 glob/数据库依赖；拆成多个 <500 行模块。
      2026-12-27——output_fidelity 依赖改指共享 SDK；image_references 去掉 DB/上传目录
      依赖并新增对账补齐；latex_preflight 按 500 行红线拆成 core/rules，规则未改。
      许可证全文见同目录 LICENSE-MathBank-AGPL-3.0.txt。
"""
