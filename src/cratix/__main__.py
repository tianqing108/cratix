"""python -m cratix 入口。

注意：必须有 __main__ 守卫 —— multiprocessing 的 spawn 子进程会重新导入本模块，
无守卫时子进程会把整个构建再跑一遍。
"""

import os
import sys


def _drop_cwd_from_sys_path() -> None:
    """**项目根不能留在 sys.path 里**（否则项目里的 json.py 会遮蔽标准库，把构建工具自己搞崩）。

    `python -m cratix` 会把 cwd 放进 sys.path[0] ✅；用户在项目根放了 `json.py` ✅
    -> 构建工具自己 `import json` 拿到的是项目文件 ✅ -> `AttributeError: module 'json'
    has no attribute 'loads'` 直接糊到用户脸上 ✅（实测 ✅）。

    构建工具**不需要**导入项目代码（AOT 编译器只解析源码 ✅；探针在独立子进程 ✅），
    所以把 cwd 从 sys.path 摘掉 ✅ —— 其余路径（PYTHONPATH / site-packages）原样保留 ✅。
    """
    try:
        cwd = os.path.normcase(os.path.abspath(os.getcwd()))
    except OSError:
        return
    kept = []
    for entry in sys.path:
        if entry == "":
            continue
        try:
            if os.path.normcase(os.path.abspath(entry)) == cwd:
                continue
        except (OSError, ValueError):
            pass
        kept.append(entry)
    sys.path[:] = kept


_drop_cwd_from_sys_path()

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
