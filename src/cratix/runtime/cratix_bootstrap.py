"""cratix 运行期引导模块（随包运行）。

职责：
    1. 读取载荷里的 meta.json，装配"模块名 -> 载荷条目 / init 符号"解析表；
    2. 把 AOT finder 装到 sys.meta_path —— 让编译产物（ext/*.pyd）从内存加载；
    3. 注入兼容层元数据（sys.frozen / sys._cratix），供应用判定运行形态。

**源码约束**（为落在自研 AOT 编译器的 v1 子集内，M2 起本文件会被自研编译器编译）：
    - 不继承 importlib.abc.*（鸭子类型即可 —— CPython 不强制要求）；
    - 不用装饰器 / 闭包 / 生成器 / async / dataclass；
    - 只用标准库。

设计说明（为什么不用 CPython 官方扩展加载器）：
    CPython 的扩展加载器按"模块名末段"查 PyInit_xxx —— 同名末段的模块会互相冲突；
    我们用**唯一 init 符号**（PyInit_cratix_<hash>）+ 自建 loader；
    模块体在 exec_module 里执行（不能在 create_module 里执行 —— 包的 __init__
    自我导入会导致无限递归）。
"""

import os
import sys
import time as _time

# **启动耗时诊断** ✅：`CRATIX_STARTUP_TIMING=1` 时把各阶段耗时打到 stderr ✅
# （用户报"产物启动慢"时能一眼看出是引导/装 finder/导入哪个包 ✅）。
_T0 = _time.perf_counter()
_TIMING = os.environ.get("CRATIX_STARTUP_TIMING") == "1"


def _mark(label):
    """打一行阶段耗时 ✅（默认关闭 ✅，零开销 ✅）。"""
    if not _TIMING:
        return
    try:
        msec = (_time.perf_counter() - _T0) * 1000.0
        sys.stderr.write("[cratix] 启动 %-18s %8.2f ms\n" % (label, msec))
    except Exception:  # noqa: BLE001 - 诊断代码不能影响启动
        pass


_mark("bootstrap 导入（os/sys/time）")

_META = None
_TABLE = {}
_VIRTUAL_ROOT = ""


def _payload_path():
    """载荷 zip 的路径 ✅。

    onefile ✅：exe 自身就是 zip ✅（载荷追加在末尾 ✅ → zipfile 支持带前缀的 zip ✅）；
    onedir ✅：旁置的 payload.zip ✅（stub 用 CRATIX_PAYLOAD 告知 ✅）。
    """
    env = os.environ.get("CRATIX_PAYLOAD")
    if env:
        return env
    return sys.executable


def _read_zip_member(path, name):
    """**极简 zip 读取** ✅ —— 只读一个条目 ✅，**不导入 zipfile** ✅。

    为什么不用 `zipfile` ✅：它会拉起 threading/struct/binascii/pathlib 一整串 ✅，
    实测 `import zipfile` 要 **56 ms** ✅ —— 而引导只要读 `meta.json` 一个条目 ✅。
    这里用手写中央目录解析 + 内建 `zlib` ✅（C 模块 ✅ 导入只要 ~1 ms ✅）。

    覆盖范围 ✅：ZIP32 ✅、stored(0) ✅、deflate(8) ✅、"自解压"前缀 ✅
    （EOCD 里记录的偏移是**相对 zip 起点**的 ✅ -> 要加 `concat` 修正 ✅）。
    zip64 ✅ / 加密 ✅ 不支持 ✅（载荷由我们自己打 ✅ 不会出现 ✅）。
    """
    import struct
    import zlib

    with open(path, "rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        tail_len = min(size, 66000)
        fh.seek(size - tail_len)
        tail = fh.read(tail_len)
        idx = tail.rfind(b"PK\x05\x06")
        if idx < 0:
            raise ValueError("载荷不是 zip（找不到 EOCD）")
        eocd_pos = size - tail_len + idx
        cd_size, cd_offset = struct.unpack_from("<II", tail, idx + 12)
        # **自解压前缀修正** ✅：zip 起点 = EOCD 位置 - 中央目录大小 - 中央目录偏移 ✅
        concat = eocd_pos - cd_size - cd_offset
        fh.seek(cd_offset + concat)
        cd = fh.read(cd_size)
    pos = 0
    found = None
    while pos + 46 <= len(cd):
        if cd[pos:pos + 4] != b"PK\x01\x02":
            break
        method = struct.unpack_from("<H", cd, pos + 10)[0]
        comp_size = struct.unpack_from("<I", cd, pos + 20)[0]
        name_len = struct.unpack_from("<H", cd, pos + 28)[0]
        extra_len = struct.unpack_from("<H", cd, pos + 30)[0]
        comment_len = struct.unpack_from("<H", cd, pos + 32)[0]
        local_off = struct.unpack_from("<I", cd, pos + 42)[0]
        raw_name = cd[pos + 46:pos + 46 + name_len]
        if raw_name.decode("utf-8", "replace") == name:
            found = (method, comp_size, local_off)
            break
        pos += 46 + name_len + extra_len + comment_len
    if found is None:
        raise KeyError("载荷里没有条目：" + name)
    method, comp_size, local_off = found
    with open(path, "rb") as fh:
        fh.seek(local_off + concat)
        head = fh.read(30)
        if head[:4] != b"PK\x03\x04":
            raise ValueError("载荷条目头损坏：" + name)
        name_len = struct.unpack_from("<H", head, 26)[0]
        extra_len = struct.unpack_from("<H", head, 28)[0]
        fh.seek(local_off + concat + 30 + name_len + extra_len)
        data = fh.read(comp_size)
    if method == 0:
        return data
    if method != 8:
        raise ValueError("载荷条目压缩方式不支持：%d" % method)
    return zlib.decompressobj(-15).decompress(data)


def _read_entry(name):
    return _read_zip_member(_payload_path(), name)


def _load_meta():
    global _META
    if _META is None:
        path = _payload_path()
        # **快路径** ✅：`meta.marshal` + 内建 `marshal` ✅（~1 ms ✅）——
        # 比 `json` 便宜得多 ✅（实测 `import json` 要 43 ms ✅：它把 `re` 也拉起来 ✅）。
        try:
            import marshal

            _mark("  导入 marshal")
            _META = marshal.loads(_read_zip_member(path, "meta.marshal"))
            _mark("  读取 meta.marshal")
            return _META
        except (KeyError, ValueError, EOFError):
            # **旧产物没有 meta.marshal** ✅ -> 回退 meta.json ✅（行为完全不变 ✅）。
            pass
        import json

        _mark("  导入 json")
        _META = json.loads(_read_zip_member(path, "meta.json").decode("utf-8"))
        _mark("  读取 meta.json")
    return _META


def _virtual_prefix(fullname):
    """包的虚拟 __path__ —— 必须是 <根>/<点号转斜杠> 前缀形式，裸根会让子模块不可达。"""
    return _VIRTUAL_ROOT + "/" + fullname.replace(".", "/")


def _ensure_std_streams():
    """GUI 子系统下 Explorer 双击没有任何标准句柄 -> sys.stdout/stderr 是 None，
    应用里 logger.add(None) 会直接 TypeError。兜底成 devnull。"""
    if sys.stdout is None:
        try:
            sys.stdout = open(os.devnull, "w")
        except OSError:
            pass
    if sys.stderr is None:
        try:
            sys.stderr = open(os.devnull, "w")
        except OSError:
            pass
    if sys.stdin is None:
        try:
            sys.stdin = open(os.devnull)
        except OSError:
            pass


def _disable_host_user_site():
    """**产物必须自包含** —— 把宿主机用户 site 从 sys.path 摘掉。

    `PYTHONNOUSERSITE` 在内存映射解释器（A 形态）里**不可靠**（实测：env 已在
    os.environ 里、`sys.flags.no_user_site` 仍是 0）—— 所以引导模块直接动手。
    不摘掉的后果：漏收的依赖（典型是拼出来的动态 import）会从**构建机**的用户 site
    捡到 -> 本机可跑、换台机器 ModuleNotFoundError（实测 pluggy）。
    `CRATIX_ALLOW_USER_SITE=1` 显式放行（插件式加载等场景）。
    """
    try:
        import site
    except Exception:  # noqa: BLE001 - 没有 site 模块就没什么可摘的
        return
    user_site = getattr(site, "USER_SITE", None)
    if not user_site:
        return
    try:
        target = os.path.normcase(os.path.abspath(user_site))
    except (OSError, ValueError):
        return
    kept = []
    for entry in sys.path:
        try:
            if entry and os.path.normcase(os.path.abspath(entry)) == target:
                continue
        except (OSError, ValueError):
            pass
        kept.append(entry)
    sys.path[:] = kept
    try:
        site.ENABLE_USER_SITE = False
    except Exception:  # noqa: BLE001
        pass


def _compiled_marker():
    """__compiled__ 标记（冻结形态的兼容元数据）。"""
    import types

    return types.SimpleNamespace(containing_dir=_VIRTUAL_ROOT, onefile=True)


class _MemExtLoader:
    """从内存加载编译产物（M2 起生效；无编译产物时整个 finder 不会被安装）。"""

    def __init__(self, rec):
        self.rec = rec

    def create_module(self, spec):
        import cratix_loader

        mod = cratix_loader.load(self.rec["entry"], self.rec["init"], spec)
        if mod is None:
            raise ImportError("cratix: 内存加载 " + str(spec.name) + " 失败")
        return mod

    def exec_module(self, module):
        import cratix_loader

        module.__file__ = self.rec.get("virtual", self.rec["entry"])
        module.__dict__["__compiled__"] = _compiled_marker()
        if self.rec.get("kind") == "package":
            module.__path__ = [_virtual_prefix(module.__name__)]
        # **模块体已在加载时执行过** ✅（多阶段 ✅ → 加载器调了 exec 槽位 ✅）
        # → 再调 exec_def 会**重跑一遍** ✅（副作用重复 ✅ + globals 指向另一个模块对象 ✅）
        # → 只对"没标记 exec_done"的记录调用 ✅（标准扩展 ✅ 保持 cypack 行为 ✅）。
        if not self.rec.get("exec_done"):
            cratix_loader.exec_def(module)


class _AotFinder:
    """sys.meta_path 查找器：按 meta.json 的 extensions 表加载编译产物。"""

    def __init__(self, table):
        self.table = table

    def find_spec(self, fullname, path=None, target=None):
        rec = self.table.get(fullname)
        if rec is None:
            return None
        # **懒导入** ✅：没有 AOT 模块时（纯 pyc 产物 ✅）根本不付 importlib.util 的钱 ✅。
        import importlib.util

        loader = _MemExtLoader(rec)
        origin = rec.get("virtual")
        spec = importlib.util.spec_from_loader(
            fullname, loader, origin=origin, is_package=(rec.get("kind") == "package")
        )
        if spec is None:
            return None
        if rec.get("kind") == "package":
            spec.submodule_search_locations = [_virtual_prefix(fullname)]
        return spec


def _install_aot_finder(table):
    """安装编译产物 finder（幂等）。"""
    for finder in sys.meta_path:
        if isinstance(finder, _AotFinder):
            finder.table = table
            return
    sys.meta_path.insert(0, _AotFinder(table))


def _apply_compat(meta):
    """注入冻结形态的兼容元数据。"""
    sys.frozen = True
    sys._cratix = {
        "kind": "cratix",
        "version": meta.get("version", ""),
        "product": meta.get("product", ""),
        "build_hash": meta.get("cratix", {}).get("build_hash", ""),
        "exe_path": sys.executable,
        "virtual_root": _VIRTUAL_ROOT,
        "payload_path": _payload_path(),
        "mode": meta.get("cratix", {}).get("mode", "onefile"),
    }


def cratix_boot():
    """stub 在解释器就绪后调用本函数（入口）。"""
    global _TABLE, _VIRTUAL_ROOT

    meta = _load_meta()
    _mark("读取清单")
    _TABLE = {}
    for rec in meta.get("extensions", []):
        _TABLE[rec["module"]] = rec
    _VIRTUAL_ROOT = os.path.dirname(os.path.abspath(sys.executable))

    _ensure_std_streams()
    _apply_compat(meta)
    _mark("装配元数据")
    if os.environ.get("CRATIX_ALLOW_USER_SITE") != "1":
        _disable_host_user_site()
    _mark("隔离用户 site")

    # **诊断开关** ✅：CRATIX_NO_FINDER=1 ✅ -> 不装 AOT finder ✅（模块回退 .pyc ✅）
    if _TABLE and not os.environ.get("CRATIX_NO_FINDER"):
        _install_aot_finder(_TABLE)
    _mark("安装 AOT finder")

    # **工作目录默认不动**（#206）：以前这里无条件 `chdir(exe 目录)`，
    # 结果**命令行工具拿到相对路径就找不到文件**（实测：`stats.exe samples/a.json` 报
    # `No such file or directory: 'samples\\a.json'`）—— 这与任何正常 exe 的行为都不一样。
    # 需要"锚定到 exe 旁边"的应用（典型是 GUI 读自身资源）显式设
    # `CRATIX_CHDIR_EXE_DIR=1` 即可；exe 目录也一直能从 `CRATIX_EXE_DIR` 拿到。
    if os.environ.get("CRATIX_CHDIR_EXE_DIR"):
        try:
            os.chdir(_VIRTUAL_ROOT)
        except OSError:
            pass

    if not sys.argv or sys.argv[0] != sys.executable:
        sys.argv = [sys.executable] + list(sys.argv[1:])

    # **multiprocessing 的 spawn 子进程** ✅：`sys.frozen` 时 stdlib 用
    # `[sys.executable, "--multiprocessing-fork", k=v...]` 调起本 exe ✅ ——
    # 不拦的话子进程会**再跑一遍应用入口** ✅ -> Pool/Process 递归爆开 ✅（实测 ✅）。
    # 这里直接交给 stdlib 的 `freeze_support()` ✅（它解析 k=v、跑 spawn_main、然后 sys.exit ✅）。
    _argv = sys.argv or []
    if len(_argv) > 1 and "--multiprocessing-fork" in _argv:
        import multiprocessing as _mp

        _mp.freeze_support()
        return 0

    _mark("引导完成")
    return 0