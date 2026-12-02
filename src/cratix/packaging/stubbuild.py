"""编译 stub（纯 C，MSVC）。

stub 不链接 python314.lib —— 否则 OS 会在进程启动时从磁盘加载 python314.dll，
与「解释器也放进内存」的目标冲突。所有 Python API 都在运行时从已映射模块的导出表解析。
"""

from __future__ import annotations

import os
import subprocess
import time
from functools import lru_cache
import tempfile
from pathlib import Path

STUB_DIR = Path(__file__).resolve().parent.parent / "stub"


def _cmd_safe_dir(path: Path) -> str:
    """给 cmd / MASM 用的**短路径** ✅：>260 字符时 `cd /d` 报
    “The current directory is invalid.” ✅、ml64 的 /Fo 报 A1009「line too long」✅。
    8.3 短名不可用时原样返回（调用方仍可能失败，但错误至少可复现 ✅）。
    """
    text = str(path)
    if len(text) < 240:
        return text
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        k32.GetShortPathNameW.restype = wintypes.DWORD
        buf = ctypes.create_unicode_buffer(1024)
        n = k32.GetShortPathNameW(text, buf, 1024)
        if 0 < n <= 1024:
            return buf.value
    except Exception:  # noqa: BLE001 - 取不到短名就按原样
        pass
    return text


@lru_cache(maxsize=1)
def find_vcvars() -> Path:
    vswhere = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")
    if vswhere.exists():
        proc = subprocess.run(
            [
                str(vswhere),
                "-latest",
                "-products",
                "*",
                "-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                "-property",
                "installationPath",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        inst = proc.stdout.strip()
        if inst:
            candidate = Path(inst) / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
            if candidate.exists():
                return candidate
    for base in (
        Path(r"C:\Program Files\Microsoft Visual Studio"),
        Path(r"C:\Program Files (x86)\Microsoft Visual Studio"),
    ):
        if not base.exists():
            continue
        for ver in sorted(base.glob("*/")):
            for edition in ("Community", "Professional", "Enterprise", "BuildTools"):
                candidate = ver / edition / "VC" / "Auxiliary" / "Build" / "vcvars64.bat"
                if candidate.exists():
                    return candidate
    raise SystemExit("找不到 vcvars64.bat（需要安装 MSVC 工具链）")


def vcvars_identity() -> str:
    """MSVC 工具链身份：vcvars 路径 + 每个工具集的 cl.exe mtime/size。

    旧口径只把 vcvars 绝对路径写进指纹；VS **就地升级**时路径不变 →
    旧 stub/obj/pyd 仍被复用（A187/A188/A189 的「升级 VS 不复用」只对
    换安装路径成立）。
    """
    v = find_vcvars()
    parts = [f"vcvars={v}"]
    # **浅路径不能炸**：find_vcvars 若返回自定义/相对路径（测试/未来布局），
    # 旧写法 parents[2] 直接 IndexError → 整个构建崩。
    tools = v.parents[2] / "Tools" / "MSVC" if len(v.parents) > 2 else None
    if tools is not None and tools.is_dir():
        for cl in sorted(tools.glob("*/bin/Hostx64/x64/cl.exe")):
            try:
                st = cl.stat()
            except OSError:
                continue
            parts.append(f"cl={cl.parents[3].name}|{st.st_mtime_ns}|{st.st_size}")
    return "|".join(parts)


def run_cmd(cmd: str, cwd: Path | None = None) -> str:
    """把命令写进临时 .bat 再执行。

    直接 subprocess(["cmd", "/c", cmd]) 会让 list2cmdline 把内部引号转义成 \"，
    cmd 于是把带引号的路径当成字面量 —— 必须走 .bat 才拿到 cmd 原生的引号语义。

    **bat 名带 pid 唯一化** ✅：固定名（cratix_build.bat）会让**并发构建**互踩 ✅
    （同一个仓库同时两个构建 ✅ 甚至**两个不同仓库**都用 cratix ✅ → 互相覆盖对方的命令 ✅
    → 对方构建跑错命令 ✅）。bat 用完即删 ✅。
    """
    # **临时 bat 名字带 ns 且独占创建** ✅：固定名（仅 pid）可被预置 hardlink/symlink ✅
    # → write_text 会截断外部目标 ✅（A226/A258/A259 同类 ✅）。
    bat = Path(tempfile.gettempdir()) / f"cratix_build_{os.getpid()}_{time.time_ns()}.bat"
    try:
        with open(bat, "xb") as _h:
            _h.write(("@echo off\r\nchcp 65001 >nul\r\n" + cmd + "\r\n").encode("utf-8"))
        proc = subprocess.run(
            ["cmd", "/c", str(bat)],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    finally:
        try:
            bat.unlink(missing_ok=True)
        except OSError:
            pass
    if proc.returncode != 0:
        raise SystemExit(f"命令失败（退出码 {proc.returncode}）:\n{proc.stdout}\n{proc.stderr}")
    return proc.stdout


def _marker_ok(marker: Path, want: str) -> bool:
    try:
        return marker.is_file() and marker.read_text(encoding="utf-8", errors="replace") == want
    except OSError:
        return False


def _atomic_write_text(path: Path, text: str) -> None:
    """**rc 脚本/中间文本原子写** ✅：预置 hardlink/symlink 会让 write_text 写外部 ✅
    （A225-A262 同类 ✅）。"""
    # **目录联接/目录符号链接只删链接本身** ✅：rmtree 对 junction 是 no-op ✅
    # （实测 rmtree(junction, ignore_errors=True) 后链接仍在 → os.replace WinError 5 ✅）。
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        try:
            if path.is_dir():
                path.rmdir()
            else:
                path.unlink()
        except OSError:
            pass
    elif path.is_dir():
        import shutil as _sh

        _sh.rmtree(path, ignore_errors=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    try:
        with open(tmp, "xb") as _h:
            _h.write(text.encode("utf-8"))
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


# **应用清单（manifest）**（#469）：DPI 感知 + 长路径 + 声明式 asInvoker。
#
# 为什么必须有：没有清单的 GUI 程序在高 DPI 屏上**由系统位图拉伸** -> 糊；
# 也没有 longPathAware -> 运行时 >260 的路径照样失败（哪怕构建期已经处理过）。
# 这些都是"用户能直接看见"的差异，所以设成**默认嵌入**。
def _manifest_xml(uac_level: str = "asInvoker") -> str:
    """应用清单（#469/#475）：DPI 感知 + 长路径 + 可配的 UAC 级别。

    `uac_level` 取 `asInvoker`（默认）/ `requireAdministrator`（admin）/ `highestAvailable`（highest）。
    """
    level = str(uac_level or "asInvoker")
    if level not in ("asInvoker", "requireAdministrator", "highestAvailable"):
        level = "asInvoker"
    return _MANIFEST_TEMPLATE.replace("__UAC_LEVEL__", level)


_MANIFEST_TEMPLATE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity type="win32" name="cratix.application" version="1.0.0.0" processorArchitecture="amd64"/>
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security>
      <requestedPrivileges>
        <requestedExecutionLevel level="__UAC_LEVEL__" uiAccess="false"/>
      </requestedPrivileges>
    </security>
  </trustInfo>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings>
      <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
      <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">permonitorv2,permonitor</dpiAwareness>
      <longPathAware xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">true</longPathAware>
    </windowsSettings>
  </application>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1">
    <application>
      <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/>
    </application>
  </compatibility>
</assembly>
"""

def find_rc_exe(vcvars: Path | str | None = None) -> str:
    """找 Windows SDK 的 **Resource Compiler**（`rc.exe`）（#471）。

    为什么要单独找：构建**总是**要编 `.rc`（清单 + 版本资源），而 `rc.exe` 不在 vcvars 的
    默认搜索路径里 —— 少了它老口径只会在 cmd 里冒一句"rc 不是内部或外部命令"，
    用户根本不知道缺的是 Windows SDK 组件。返回 `where` 的第一条；找不到抛 RuntimeError。
    """
    try:
        bat = Path(vcvars) if vcvars is not None else find_vcvars()
    except Exception as exc:  # noqa: BLE001 - 上层会翻译成体检结论
        raise RuntimeError("找不到 vcvars64.bat，无法定位 rc.exe：" + str(exc)) from exc
    cmd = f'call "{bat}" >nul 2>nul && where rc.exe'
    try:
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("跑 vcvars 找 rc.exe 失败：" + str(exc)) from exc
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if line.lower().endswith("rc.exe"):
            return line
    raise RuntimeError(
        "找不到 rc.exe（Windows SDK 的 Resource Compiler）。"
        "装 Visual Studio Build Tools 时勾上“Windows 10/11 SDK”；"
        "已装的话检查 SDK 的 bin 目录是否在 vcvars 之后可见（或重装 SDK）"
    )

def _versioninfo_rc(info: dict) -> str:
    """把 `[project] name/version` 变成 `.rc` 里的 **VS_VERSIONINFO** 块（#468）。

    为什么值得做：没有版本资源的 exe 在资源管理器"属性 -> 详细信息"里**一片空白**，
    升级器 / 卸载器 / 商店审核也没法按版本号判断 —— 这是打包器该给的元数据。

    版本号口径：`0.1.0` -> `0,1,0,0`（不足补 0，非数字段按 0 处理，超过 65535 截断）。
    字符串里的双引号要转义成 `""`（.rc 的规则）。
    """
    name = str(info.get("name") or "app")
    version = str(info.get("version") or "0.0.0")
    parts = []
    for seg in version.split(".")[:4]:
        seg = "".join(ch for ch in seg if ch.isdigit())
        parts.append(min(65535, int(seg)) if seg else 0)
    while len(parts) < 4:
        parts.append(0)
    numeric = ",".join(str(x) for x in parts)

    def _q(text: str) -> str:
        return str(text).replace("\"", "\"\"")

    lines = [
        "1 VERSIONINFO",
        "FILEVERSION " + numeric,
        "PRODUCTVERSION " + numeric,
        "FILEFLAGSMASK 0x3fL",
        "FILEFLAGS 0x0L",
        "FILEOS 0x40004L",
        "FILETYPE 0x1L",
        "FILESUBTYPE 0x0L",
        "BEGIN",
        "  BLOCK \"StringFileInfo\"",
        "  BEGIN",
        "    BLOCK \"040904b0\"",
        "    BEGIN",
    ]
    for key, value in (
        ("FileDescription", name),
        ("FileVersion", version),
        ("InternalName", name),
        ("OriginalFilename", name + ".exe"),
        ("ProductName", name),
        ("ProductVersion", version),
        ("CompanyName", "cratix"),
    ):
        lines.append(f'      VALUE "{key}", "{_q(value)}"')
    lines += [
        "    END",
        "  END",
        "  BLOCK \"VarFileInfo\"",
        "  BEGIN",
        "    VALUE \"Translation\", 0x409, 1200",
        "  END",
        "END",
        "",
    ]
    return "\n".join(lines)


def build_stub(build_dir: Path, console: bool = False, icon: Path | None = None,
               version_info: dict | None = None, uac_level: str = "asInvoker") -> Path:
    """编译 stub.exe（含 memdl / zipread / vfs）。

    console=True ✅ → **控制台子系统** ✅（调试用 ✅ —— 弹控制台窗口 ✅）；
    默认 ✅ → **GUI 子系统** ✅（/ENTRY:mainCRTStartup ✅ —— 入口仍是 main ✅）→ **不弹窗口** ✅。
    icon ✅ → 用 rc 把 .ico 编成资源 ✅ 再链进去 ✅（exe 图标 ✅）。
    version_info ✅ → 把 `[project] name/version` 写进 **VS_VERSIONINFO** ✅（#468 ✅）——
    资源管理器"属性 -> 详细信息"里有产品名/版本 ✅，升级器与卸载器也能按版本号判断 ✅。
    """
    build_dir.mkdir(parents=True, exist_ok=True)
    build_dir = build_dir.resolve()  # **必须绝对路径** ✅ —— 命令里会 cd 进 build_dir ✅（相对路径会指错 ✅）
    if icon is not None:
        icon = icon.resolve()
    vcvars = find_vcvars()
    # LZMA SDK + libzstd 解码器静态链接 ✅（ZIP_LZMA / ZIP_ZSTANDARD 条目解码 ✅ M7 ✅ 无 DLL 依赖 ✅）
    # zstd 用官方 combine.sh 合并出的**单文件** ✅（zstd_all.c ✅ —— 分散编译的 include
    # 顺序与 Windows ERROR 宏打架 ✅ 合并成一个 TU 就没有这问题 ✅）。
    lzma_dir = STUB_DIR / "xz"
    zstd_dir = STUB_DIR / "zstd"
    sources = [STUB_DIR / name for name in ("stub.c", "memdl.c", "zipread.c", "vfs.c", "tlsfix.c", "diag.c")]
    if (lzma_dir / "LzmaDec.c").is_file():
        sources.append(lzma_dir / "LzmaDec.c")
    if (zstd_dir / "zstd_all.c").is_file():
        # xxhash.c **单独编** ✅：合并进 zstd_all.c 时 XXH_IMPLEMENTATION 的
        # include-guard 时序会让实现丢失 ✅（链接报 XXH64_reset 未解析 ✅）
        sources.append(zstd_dir / "common" / "xxhash.c")
        sources.append(zstd_dir / "zstd_all.c")
    # 静态 TLS 修补的「取表」助手 ✅ —— **必须用 MASM** ✅（要保留除 rax 外的全部寄存器 ✅）
    asm_src = STUB_DIR / "tlsfix.asm"
    # **obj 名字必须与 cl 的产物不同名** ✅ —— cl 编译 tlsfix.c 也产出 tlsfix.obj ✅
    # → 会把 MASM 的 obj 覆盖掉 ✅ → 链接报「未解析符号」✅（实测 ✅）
    # obj 用**相对名** ✅：命令会 `cd` 进（短路径的）build_dir ✅ ——
    # 长路径下 ml64 的 /Fo 绝对路径会 A1009「line too long」✅（实测 ✅）。
    asm_obj = build_dir / "tlsfix_asm.obj"
    # **子系统必须走 /link 传给链接器** ✅ —— 直接给 cl 的 /SUBSYSTEM 会被 cl 覆盖成 CONSOLE ✅
    # （实测 ✅：cl 侧写 /SUBSYSTEM:WINDOWS → 产物仍是 "Windows CUI" ✅；走 /link 才是 "Windows GUI" ✅）
    # **/Brepro 必须给** ✅：否则 PE 的 TimeDateStamp 每次链接都不同 ✅（实测：同源码两次构建
    # 仅 2 处字节不同 ✅ 都是 4 字节时间戳 ✅）→ stub.exe 字节变 ✅ → 最终 exe 的 sha256
    # 每次重建都变 ✅（与 docs/cratix-build.md「同代码连续两次构建 sha256 一致」矛盾 ✅）。
    subsystem = (
        "/link /Brepro /SUBSYSTEM:CONSOLE" if console else "/link /Brepro /SUBSYSTEM:WINDOWS /ENTRY:mainCRTStartup"
    )
    res = build_dir / "app.res"
    rc_src = build_dir / "app.rc"
    segs: list[str] = []
    _rc_parts: list[str] = []
    if icon is not None and icon.is_file():
        # rc.exe **不吃 .ico** —— 得先写一段 .rc 脚本 再编译成 .res
        # 路径用正斜杠 —— .rc 里反斜杠是转义符
        _rc_parts.append(f'1 ICON "{icon.as_posix()}"\n')
    if version_info:
        _rc_parts.append(_versioninfo_rc(version_info))
    # 清单：写文件 + rc 里引用（RT_MANIFEST = 24，ID 1 是 exe 自己的清单）
    _manifest_path = build_dir / "app.manifest"
    _atomic_write_text(_manifest_path, _manifest_xml(uac_level))
    _rc_parts.append('1 RT_MANIFEST "app.manifest"\n')
    if _rc_parts:
        _atomic_write_text(rc_src, "".join(_rc_parts))
        segs.append('rc /fo"app.res" "app.rc"')
        _need_res = True
    else:
        _need_res = False
    link_sources = " ".join(f'"{s}"' for s in sources)
    if asm_src.is_file():
        segs.append(f'ml64 /nologo /c /Fo"tlsfix_asm.obj" "{asm_src}"')
        link_sources += ' "tlsfix_asm.obj"'
    if _need_res:
        link_sources += f' "{res}"'
    # **用 `pushd` 而不是 `cd /d`** ✅：
    # ① `cd /d` 对 >260 的目录报 “The current directory is invalid.” ✅（实测 300 字符必踩 ✅）；
    # ② `cd` 对 UNC 路径报 “CMD does not support UNC paths as current directories.” ✅
    #    （实测 `\\\\localhost\\C$\\...` 必踩 ✅）；`pushd` 会自动映射临时盘符 ✅，
    #    映射随 cmd 进程退出消失 ✅（不需要 popd ✅）。
    # 长路径仍先用 8.3 短名 ✅；短名取不到（UNC/8.3 关闭）时 pushd 原样尝试 ✅。
    # **预检 `rc.exe`**（#471）：构建**总是**要编 .rc（清单 + 版本资源），
    # 少了它老口径只会冒出「rc 不是内部或外部命令」—— 用户不知道缺的是 Windows SDK 组件。
    try:
        find_rc_exe(vcvars)
    except RuntimeError as exc:
        raise RuntimeError(str(exc)) from exc
    segs.append(f"cl /nologo /O2 /MT /W3 /utf-8 /Fe:stub.exe {link_sources} {subsystem}")
    cmd = f'call "{vcvars}" >nul && pushd "{_cmd_safe_dir(build_dir)}" && ' + " && ".join(segs)
    exe = build_dir / "stub.exe"
    marker = build_dir / "stub.kind"
    kind = "console" if console else "gui"
    # **增量** ✅：stub 源码没变 ✅ 就复用上次的 stub.exe ✅ —— 否则每次构建都要跑一遍
    # MSVC ✅（6 个 C 文件 + MASM + 链接 ✅ ≈ 8 s ✅）。子系统变了 ✅ → 必须重编 ✅。
    #
    # 指纹必须覆盖**全部构建输入** ✅ —— 旧口径只看 6 个 .c + .asm 的 mtime ✅，两个真 bug：
    #   ① **头文件改动不重编** ✅：memdl.h / vfs.h / zipread.h 改了 ✅ → stub.exe 的 mtime
    #      仍比 6 个 .c 新 ✅ → 复用旧 stub ✅ → 产物里是**旧头文件语义** ✅（实测 ✅）；
    #   ② **源文件增删不重编** ✅：删掉 zstd_all.c ✅ → newest 反而变小 ✅ → 复用**带 zstd**
    #      的旧 exe ✅；反过来新增源文件（mtime 比 exe 旧，比如从归档解出来）也照样复用 ✅。
    # → 改成「相对路径 + mtime_ns + size」全量指纹（.c / .h / .asm 递归）+ 子系统 + 图标 ✅。
    #   任何增删改都必重编 ✅；旧格式 marker（只有 "gui"/"console"）不匹配 → 重建一次 ✅。
    inputs = sorted(p for p in STUB_DIR.rglob("*") if p.is_file() and p.suffix.lower() in {".c", ".h", ".asm"})
    newest = max([p.stat().st_mtime for p in inputs] or [0.0])
    # **工具链也进指纹** ✅：旧口径只看源文件 ✅ → 升级 VS/MSVC 后会复用
    # 旧编译器链出的 stub ✅（与 A87 同类 ✅）。把 vcvars 路径与固定编译 flags 也算进去 ✅。
    fingerprint = [f"kind={kind}", vcvars_identity(), "cl=/O2 /MT /W3 /utf-8", "ml64=1"]
    import hashlib as _src_hash

    for p in inputs:
        st = p.stat()
        # **源码内容也要进指纹** ✅：旧口径只看 mtime+size ✅
        # → 同尺寸修改且 mtime 被保留的源码会复用旧 stub ✅。
        src_sha = _src_hash.sha256(p.read_bytes()).hexdigest()
        fingerprint.append(f"{p.relative_to(STUB_DIR).as_posix()}|{st.st_mtime_ns}|{st.st_size}|{src_sha}")
    if icon is not None and icon.is_file():
        st = icon.stat()
        # **图标内容也要进指纹** ✅：旧口径只看 mtime+size ✅
        # → 同尺寸替换图标且 mtime 被保留 ✅ → 旧 stub 被复用 ✅。
        import hashlib as _hashlib

        icon_sha = _hashlib.sha256(icon.read_bytes()).hexdigest()
        fingerprint.append(f"icon|{st.st_mtime_ns}|{st.st_size}|{icon_sha}")
        newest = max(newest, st.st_mtime)
    if version_info:
        # **版本资源也进指纹**（#468）：它被编进 .res 再链进 stub ✅，
        # 名字/版本变了必须重编 ✅ —— 否则改 `version = "0.2.0"` 后 exe 里的版本号还是老的 ✅。
        fingerprint.append(
            "version|" + str(version_info.get("name") or "") + "|" + str(version_info.get("version") or "")
        )
    # **UAC 级别也进指纹**（#475）：它写在清单里 ✅，改了必须重编 ✅。
    fingerprint.append("uac|" + str(uac_level or "asInvoker"))
    want = "\n".join(fingerprint)
    usable = False
    if exe.exists():
        try:
            data = exe.read_bytes()
            usable = len(data) > 0 and data[:2] == b"MZ"
        except OSError:
            usable = False
    if (
        usable
        and _marker_ok(marker, want)
        and exe.stat().st_mtime >= newest
    ):
        return exe
    # **先断链接** ✅：cl /Fe 会 truncate hardlink 目标 ✅
    # （A225/A226/A227/A228 同类 ✅）。
    try:
        if exe.is_symlink() or (hasattr(exe, "is_junction") and exe.is_junction()):
            # **联接/符号链接只删链接本身** ✅：rmtree 对 junction 是 no-op ✅
            # （实测：rmtree(junction, ignore_errors=True) 后链接仍在 ✓ → cl /Fe 写目录失败 ✓）。
            if exe.is_dir():
                exe.rmdir()
            else:
                exe.unlink()
        elif exe.is_dir():
            import shutil as _sh

            _sh.rmtree(exe, ignore_errors=True)
        else:
            exe.unlink(missing_ok=True)
    except OSError:
        pass
    run_cmd(cmd)
    if not exe.exists():
        raise SystemExit("stub.exe 未生成")
    # **marker 也走统一原子写** ✅：直接 write_text 会跟随 hardlink 写外部 ✅
    # （A225-A230 同类 ✅；junction 由 helper 统一处理 ✅）。
    _atomic_write_text(marker, want)
    return exe
