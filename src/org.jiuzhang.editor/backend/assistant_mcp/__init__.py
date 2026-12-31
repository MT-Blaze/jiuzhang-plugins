"""九章算子 MCP 助手后端（stdio 服务 + 宿主插件路由 + 客户端配置）。

源自 JudgePeach/math-question-bank（AGPL-3.0-only），已修改：
按九章算子插件/宿主架构改写为「只读 SQLite 快照 + 待审工作区 + 预检码 + 幂等入库」，
不 import 底座 ``app``；详细适配说明见 docs/reference/mcp-assistant-adaptation.md。
"""

__version__ = "1.0.0"
__all__ = ["__version__"]
