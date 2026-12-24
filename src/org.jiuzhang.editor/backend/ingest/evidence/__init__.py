"""原页证据复核（疑点驱动、只报不改、不阻断入库）。

子模块：
- ``findings``  —— 本地规则疑点发现（公式/答案选项/配图/route 失败账）；
- ``crops``     —— 从批次原卷页图裁疑点区域并落 ``pending_assets/``；
- ``prompt`` / ``reviewer`` —— 保守复核提示词、响应解析与视觉调用；
- ``store``     —— 中转站 SQLite ``evidence_reviews`` 读写（v15）；
- ``runner``    —— 编排、上限/预算/取消、异步挂接与 route 诊断。
"""

from __future__ import annotations

from . import crops, findings, formula_rules, prompt, reviewer, runner, store

__all__ = ["crops", "findings", "formula_rules", "prompt", "reviewer", "runner", "store"]
