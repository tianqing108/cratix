"""**跨工程共享缓存的路径与体积** —— 三处缓存（标准库 / 压缩 / stub）集中在这里。

为什么单独一个模块：这些默认路径以前散落在 `pipeline.py` 与 `payload.py` 里（各写一份
LOCALAPPDATA 逻辑），`cratix doctor` 想报体积就得再抄一遍 —— 抄错了就会「报的不是实际用的」。

环境变量（都支持覆盖）：`CRATIX_STDLIB_CACHE` / `CRATIX_COMPRESS_CACHE` / `CRATIX_STUB_CACHE`。
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def _base() -> Path:
    """缓存的默认根 —— 用户级目录（不是工程目录：缓存要跨工程共享）。"""
    root = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(root) / "cratix"


def stdlib_root() -> Path:
    """标准库编译产物缓存（键 = 解释器 + 优化级别 + 剪裁口径）。"""
    return Path(os.environ.get("CRATIX_STDLIB_CACHE") or (_base() / "stdlibcache"))


def compress_root() -> Path:
    """载荷压缩结果缓存（键含内容哈希）。"""
    return Path(os.environ.get("CRATIX_COMPRESS_CACHE") or (_base() / "compresscache"))


def stub_root() -> Path:
    """stub 编译产物缓存（按 控制台/图标 变体分目录）。"""
    return Path(os.environ.get("CRATIX_STUB_CACHE") or (_base() / "stubcache"))


def dir_size(path: Path) -> int:
    """目录总字节数（不存在 = 0；单个文件出错就跳过，不抛）。"""
    total = 0
    try:
        if not path.is_dir():
            return 0
        for item in path.rglob("*"):
            try:
                if item.is_file():
                    total += item.stat().st_size
            except OSError:
                continue
    except OSError:
        return total
    return total


def report() -> list[tuple[str, Path, int]]:
    """给 `cratix doctor` 用：[(名字, 路径, 字节数)]，顺序固定（便于测试）。"""
    return [
        ("标准库", stdlib_root(), dir_size(stdlib_root())),
        ("压缩", compress_root(), dir_size(compress_root())),
        ("stub", stub_root(), dir_size(stub_root())),
    ]


def human_size(num: int) -> str:
    size = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return ("%.1f " % size) + unit if unit != "B" else ("%d B" % int(size))
        size /= 1024.0
    return "%.1f GB" % size
