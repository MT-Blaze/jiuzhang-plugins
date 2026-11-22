"""题库引擎插件的深测试：直接 import 插件 backend，不在底座重复一份。"""

from . import _bootstrap  # noqa: F401 - 先铺 sys.path，测试模块才能 import backend
