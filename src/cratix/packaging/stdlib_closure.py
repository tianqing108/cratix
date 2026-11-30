"""**标准库闭包** ✅ —— 只收真正会被 import 到的标准库 .py/.pyc ✅。

为什么需要它 ✅：`[payload]` 默认把整个 `Lib/` 编成 .pyc 塞进载荷 ✅（558 个条目 / 4.5 MB ✅），
而 hello 这种工具只用 `json` / `re` / `encodings` 几十个模块 ✅。

语义边界 ✅（**只给 opt-in 用** ✅，默认仍是 all ✅）：
    - 静态 `import x` / `from x import y` / `from . import y` 都能跟到 ✅；
    - **动态 import**（`importlib.import_module("x")` ✅ / `__import__` ✅）跟不到 ✅
      -> 所以基座里显式带上解释器启动必用的模块 ✅，并且文档要求"动态 import 的模块"
      用 `include_modules` 点名 ✅；
    - C 扩展（`DLLs/*.pyd`）/ 内建 / frozen 模块不需要 .pyc 条目 ✅（只记名字 ✅）。
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path


# **解释器启动 + 引导模块必用的标准库** ✅（产品起来就要 ✅ —— 不能靠种子 import 推出来 ✅）：
# encodings/io/importlib 由解释器自己拉 ✅；json/marshal/struct/zlib 由 cratix_bootstrap 用 ✅。
BASE_MODULES = (
    "encodings", "codecs", "io", "abc", "os", "stat", "posixpath", "ntpath", "genericpath",
    "importlib", "zipimport", "types", "enum", "warnings", "contextlib", "functools", "operator",
    "json", "marshal", "struct", "zlib", "collections", "keyword", "heapq", "weakref",
    "_collections_abc", "_frozen_importlib", "_frozen_importlib_external", "site",
)


def _module_files(lib: Path, name: str):
    """模块名 -> 候选源文件 ✅（`x.py` 或 `x/__init__.py` ✅）。"""
    rel = name.replace(".", "/")
    return (lib / (rel + ".py"), lib / rel / "__init__.py")


def _dll_extensions(dlls: Path):
    names = set()
    if not dlls.is_dir():
        return names
    for path in dlls.glob("*.pyd"):
        names.add(path.stem.split(".")[0])
    return names


def _imports_of(path: Path, package: str) -> set[str]:
    """解析一个 .py 的 import ✅（返回**绝对模块名** ✅，相对 import 按包名展开 ✅）。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return set()
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                out.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".") if package else []
                keep = len(parts) - (node.level - 1)
                prefix = ".".join(parts[:keep]) if keep > 0 else ""
                base = (prefix + "." + base).strip(".") if base else prefix
            if base:
                out.add(base)
                for alias in node.names:
                    if alias.name != "*":
                        out.add(base + "." + alias.name)
    return {name for name in out if name}


def resolve(prefix: Path, seeds, log=print):
    """从种子模块出发算标准库闭包 ✅（返回 `(模块名集合, 找不到的名字集合)` ✅）。

    **只收标准库里真实存在的模块** ✅：第三方/项目模块由调用方自己收 ✅（这里当成"已满足"跳过 ✅）。
    """
    lib = Path(prefix) / "Lib"
    if not lib.is_dir():
        return None, set()
    dlls = Path(prefix) / "DLLs"
    ext_names = _dll_extensions(dlls)
    builtin = set(getattr(sys, "builtin_module_names", ()))
    queue = [name for name in list(seeds) + list(BASE_MODULES) if name]
    seen: set[str] = set()
    unknown: set[str] = set()
    while queue:
        name = queue.pop()
        if not name or name in seen:
            continue
        seen.add(name)
        py, pkg = _module_files(lib, name)
        source = py if py.is_file() else (pkg if pkg.is_file() else None)
        if source is None:
            # C 扩展 / 内建 / frozen ✅ 不用 .pyc ✅；都没有就是第三方/项目 ✅（跳过 ✅）。
            if name.split(".")[0] in ext_names or name in builtin or name.split(".")[0] in builtin:
                continue
            unknown.add(name)
            continue
        package = name if pkg == source else name.rpartition(".")[0]
        for imported in _imports_of(source, package):
            if imported not in seen:
                queue.append(imported)
        # 父包也要在 ✅（`json.decoder` 需要 `json/__init__.pyc` ✅）
        parts = name.split(".")
        for i in range(1, len(parts)):
            parent = ".".join(parts[:i])
            if parent not in seen:
                queue.append(parent)
    # **包整体保留** ✅：标准库里有大量**动态 import 子模块**的写法 ✅ ——
    # 典型：`encodings/__init__.py` 用 `importlib.import_module("encodings." + name)` ✅
    # -> 静态解析永远看不到 `encodings.utf_8` ✅ -> 剪掉后产物起来就崩 ✅
    #   （实测：`LookupError: unknown encoding: utf-8` ✅）。
    # 口径 ✅：**闭包里出现的包** -> 它的全部子模块都留下 ✅（省的是"整棵没人 import 的树" ✅：
    # turtle / pdb / unittest / tkinter 这些 ✅）。
    for name in sorted(seen):
        pkg_dir = lib / name.replace(".", "/")
        init = pkg_dir / "__init__.py"
        if not init.is_file():
            continue
        for path in pkg_dir.rglob("*.py"):
            rel = path.relative_to(lib).as_posix()
            sub = rel[:-3].replace("/", ".")
            if sub.endswith(".__init__"):
                sub = sub[: -len(".__init__")]
            seen.add(sub)
    return seen, unknown


def filter_entries(entries, modules):
    """按模块名集合过滤 `collect_stdlib` 的条目 ✅（`json/decoder.pyc` -> `json.decoder` ✅）。"""
    if modules is None:
        return entries
    kept = {}
    for name, blob in entries.items():
        stem = name[:-4] if name.endswith(".pyc") else name
        module = stem.replace("/", ".")
        # **包的 `__init__` 归到包名** ✅：`encodings/__init__.pyc` -> `encodings` ✅
        # （漏了这一步会**丢掉所有包的 __init__** ✅ -> 解释器启动就崩 ✅
        #  `LookupError: no codec search functions registered: can't find encoding` ✅）。
        if module.endswith(".__init__"):
            module = module[: -len(".__init__")]
        if module in modules:
            kept[name] = blob
    return kept

