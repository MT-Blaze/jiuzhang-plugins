"""命令行入口：把中国百强中学种子导进现成引擎库（幂等）。

    python -m bank_engine.school_top100_import --db <引擎库路径> [--dry-run]

核心实现与单测共用 school_top100.import_schools；这个薄壳只是让「重跑」有一个
稳定、不用记 -c 单行的入口。放进底座仓的 PYTHONPATH 后再跑：

    set PYTHONPATH=<底座仓>;<插件 backend 目录>
"""

from __future__ import annotations

from .school_top100 import main

if __name__ == "__main__":
    raise SystemExit(main())
