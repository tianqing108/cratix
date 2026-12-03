"""构建编排：把 vendor 的打包零件串成一条流水线。

阶段（与 cypack cmd_build 同构，但**没有编译/探针子系统** —— 那部分由 cratix 自研）：
    0. 前置校验（解释器 / 配置 / 目录 / 锁）
    1. 依赖闭包
    2. 收集（标准库 / 项目 / 第三方，3 线程并行）
    3. 原生二进制 + PE 导入闭包校验
    4. 编译（backend=pyc 时为空；backend=aot 由自研编译器接管）
    5. 清单（meta.json）+ 冒烟模块
    6. 载荷写出 + stub 编译（并行）
    7. 拼装（onefile / onedir）

**必须保持的不变量**（来自 cypack，改动时勿破坏）：
    - 仓库源码零改动（所有改写只发生在暂存副本）；
    - 每个包的 __init__.pyc 必须进 zip；
    - zip 条目名 <300 字节且为 POSIX 相对路径；
    - 缺非系统 DLL 依赖即构建失败（不是警告）；
    - meta.json 由载荷写出层唯一写入；entry_count 在合并后重算。
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import sys
import tempfile
import sysconfig
import time
from dataclasses import dataclass, field


def _auto_compile_jobs() -> int:
    """**AOT 模块编译的自动并发路数** ✅（`--jobs 0` 或未指定时 ✅）。

    4 路封顶 ✅：cl.exe 单个进程就吃满一个核还带内存 ✅ —— 再高收益小、峰值内存大 ✅。
    """
    try:
        cpu = os.cpu_count() or 1
    except Exception:  # noqa: BLE001 - 极端环境拿不到 CPU 数 ✅
        cpu = 1
    return max(1, min(4, cpu))
from pathlib import Path

from ..config import Config
from ..packaging import assemble as assemble_mod
from .. import platforms
from ..packaging import defaults, deps, payload
from ..paths import RUNTIME_DIR
from .report import sha256_file, write_report

SMOKE_MODULE = "cratix_smoke"


def _artifact_bytes(path: Path) -> int:
    """产物大小：文件取 stat；目录（onedir）取其中所有文件之和。"""
    try:
        if path.is_file():
            return path.stat().st_size
        if path.is_dir():
            return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    except OSError:
        pass
    return 0


@dataclass
class BuildOutcome:
    ok: bool = False
    targets: list[Path] = field(default_factory=list)
    report: dict = field(default_factory=dict)
    error: str = ""


class _Timer:
    """阶段计时器（构建结束必须输出总耗时 + 各阶段耗时）。"""

    def __init__(self):
        self.steps: list[tuple[str, float]] = []
        self._last = time.perf_counter()
        self._start = self._last

    def mark(self, name: str) -> None:
        now = time.perf_counter()
        self.steps.append((name, round(now - self._last, 2)))
        self._last = now

    @property
    def total(self) -> float:
        return round(time.perf_counter() - self._start, 2)

    def as_dict(self) -> dict:
        return {name: seconds for name, seconds in self.steps}


def _python_prefix() -> Path:
    """目标解释器前缀（标准库与 DLL 来自这里）。"""
    env = os.environ.get("CRATIX_PYTHON_HOME")
    if env:
        return Path(env).resolve()
    return Path(sys.base_prefix).resolve()


def _site_packages() -> list[Path]:
    """第三方依赖来源：**所有** site-packages 根（用户 site 在前，与解释器 sys.path 一致）。

    **只认 purelib 会漏掉 `pip install --user` 的包** ✅（Windows 非管理员默认装到
    `%APPDATA%\\Python\\PythonXY\\site-packages` ✅）—— 实测 openpyxl：构建日志“找不到”✅、
    产物照样能跑（从**构建机**的用户 site 捡到 ✅），换台机器就 ModuleNotFoundError ✅。
    """
    env = os.environ.get("CRATIX_SITE_PACKAGES")
    if env:
        candidates = [Path(part) for part in env.split(os.pathsep) if part.strip()]
    else:
        import site as _site

        candidates = []
        try:
            user_site = _site.getusersitepackages()
        except Exception:  # noqa: BLE001 - 某些嵌入环境没有用户 site
            user_site = ""
        if user_site:
            candidates.append(Path(user_site))
        for key in ("purelib", "platlib"):
            try:
                candidates.append(Path(sysconfig.get_path(key)))
            except (KeyError, OSError):
                continue
    roots: list[Path] = []
    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if resolved.is_dir():
            roots.append(resolved)
    return roots


def _entry_file(cfg: Config) -> Path:
    """入口模块对应的源码文件。"""
    rel = cfg.entry_module.replace(".", "/")
    candidates = (cfg.project_root / (rel + ".py"), cfg.project_root / rel / "__init__.py")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise SystemExit(f"[cratix] 找不到入口模块源码：{cfg.entry_module}（检查 cratix.toml 的 entry 是否拼错；模块必须在项目根下，或先跑 cratix deps 看依赖清单）")


def _excluded_import_hits(imported, policy) -> list:
    """项目源码 import 的顶层名里，哪些被**裁剪表**排除了（警告用，与收集口径一致）。

    `exclude_modules` 是**模块前缀**语义（`pkg` / `pkg.sub` ✅）；`exclude_stdlib` / `exclude_packages`
    是精确名 ✅。旧口径只做集合交集 ✅ -> 前缀写法（`pkg.sub`）永远不告警 ✅。
    """
    modules = tuple(str(p) for p in (policy.get("exclude_modules") or ()))
    stdlib = {str(p) for p in (policy.get("exclude_stdlib") or ())}
    packages = {str(p) for p in (policy.get("exclude_packages") or ())}

    def _is_module(name: str) -> bool:
        return any(name == prefix or name.startswith(prefix + ".") for prefix in modules)

    return sorted(name for name in imported if _is_module(name) or name in stdlib or name in packages)


def _validate_entry_attr(cfg: Config, entry_file: Path) -> None:
    """**构建期**静态检查入口属性存在（只抓明显的拼写错误 ✅）。

    以前 `entry = "app.main:mian"` 也能构建成功 ✅ -> 产物启动才报“入口模块缺少属性” ✅（退出码 3 ✅）。
    检查口径故意宽松 ✅：模块里**任何地方**出现过这个绑定就算通过 ✅（with/try/match 里的赋值 ✅、
    嵌套包里的 def ✅ 都算 ✅）—— 只拦“整份源码里根本没有这个名字” ✅。
    动态注入（`import *` / `exec` / `globals` / `__getattr__` / `setattr`）直接跳过 ✅。
    """
    import ast

    try:
        tree = ast.parse(entry_file.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return  # 语法错误在编译阶段报（信息更细）
    attr = cfg.entry_attr
    names: set = set()
    dynamic = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            if node.name == "__getattr__" and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                dynamic = True
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name.split(".", 1)[0])
            if node.name == "*":
                dynamic = True
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.Call):
            fname = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
            )
            if fname in {"exec", "globals", "vars", "setattr", "__import__"}:
                dynamic = True
        elif isinstance(node, ast.Global):
            names.update(node.names)
    if attr in names or dynamic:
        return
    raise SystemExit(
        "[cratix] 入口属性在源码里找不到：" + cfg.entry + "（" + entry_file.name + " 里没有叫 "
        + repr(attr) + " 的绑定）"
        + chr(10) + "  检查 cratix.toml 的 entry 拼写；入口必须是模块级 def/class/赋值/导入。"
        + chr(10) + "  属性若是运行期动态注入（exec/globals/模块 __getattr__/import *），此检查会自动跳过。"
    )


def _lock_build_dir(build_dir: Path):
    """构建目录锁（msvcrt 字节锁；失败即退出 —— 不排队，避免并发构建互踩缓存）。"""
    import msvcrt

    build_dir.mkdir(parents=True, exist_ok=True)
    path = build_dir / ".build.lock"
    handle = None
    try:
        handle = open(path, "a+b")
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        if handle is not None:
            handle.close()
        raise SystemExit(
            f"[cratix] 另一个构建正在使用 {build_dir}（同一项目不支持并发构建）"
            + chr(10)
            + "  等它结束后重试；锁会随构建进程退出自动释放（不需要手工删锁文件）。"
        )
    return handle


def _check_plain_dirs(paths) -> None:
    """构建目录不能是符号链接/目录连接（否则写入会越界）。"""
    for path, label in paths:
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise SystemExit(f"[cratix] 拒绝：{label} 是符号链接/目录连接：{path}")


def _compile_runtime_bootstrap(stage: Path) -> str:
    """把引导模块源码编译成 .pyc，放在 zip 根 —— import cratix_bootstrap 走 zipimport ✅。

    M2 起由自研 AOT 编译器产出 .pyd（原生路径），此处是 .pyc 兜底路径。
    """
    source = RUNTIME_DIR / "cratix_bootstrap.py"
    if not source.is_file():
        raise SystemExit(f"[cratix] 缺少引导模块源码：{source}")
    dest = stage / "pyc" / "cratix_bootstrap.pyc"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not payload.compile_pyc(source, dest, dfile="cratix/cratix_bootstrap.py"):
        raise SystemExit("[cratix] 引导模块编译失败")
    return "cratix_bootstrap.pyc"


def _smoke_module_bytes(stage: Path) -> bytes:
    """生成冒烟模块（verify 用）。"""
    source = stage / "cratix_smoke.py"
    source.write_text(
        "import sys" + chr(10)
        + "def run():" + chr(10)
        + "    sys.stdout.write('cratix smoke ok')" + chr(10)
        + "    return 0" + chr(10),
        encoding="utf-8",
    )
    dest = stage / "pyc" / "cratix_smoke.pyc"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not payload.compile_pyc(source, dest, dfile="cratix/cratix_smoke.py"):
        raise SystemExit("[cratix] 冒烟模块编译失败")
    return dest.read_bytes()


def _native_closure_check(entries, native_deps, log) -> list[str]:
    """缺非系统 DLL 依赖即构建失败（否则运行期 LoadLibrary 失败）。"""
    # **平台接口** ✅（M6 ✅）
    plat = platforms.current()
    missing: list[str] = []
    present = {name.lower() for name in entries}
    present.update(Path(name).name.lower() for name in entries)
    for entry, dlls in sorted(native_deps.items()):
        for dll in dlls:
            low = dll.lower()
            if low.startswith(("api-ms-", "ext-ms-")):
                continue
            # **只认平台接口** ✅（M6 ✅ —— 不直接依赖 Windows 的 sysdll ✅）
            if plat.is_system_library(dll):
                continue
            if plat.resolve_library_alias(dll).lower() != low:
                continue
            if low not in present:
                missing.append(entry + " -> " + dll)
    return sorted(set(missing))

def _fill_extension_dlls(entries, prefix, site_packages, log):
    """补齐标准库扩展（extstd/*.pyd）的 DLL 依赖 —— 从解释器前缀取 ✅。

    不补的后果：运行期 LoadLibrary 失败（缺 libcrypto-3.dll 等）✅ → 构建期就补齐 ✅。
    """
    from ..packaging import pe

    added: list[str] = []
    present = {Path(n).name.lower() for n in entries}
    for name in [n for n in sorted(entries) if n.startswith("extstd/")]:
        try:
            info = pe.parse_bytes(entries[name], Path(name))
        except Exception:  # noqa: BLE001 - 解析失败按"无依赖"处理 ✅
            continue
        for dll in sorted(info.imports.keys()):
            low = dll.lower()
            if low.startswith(("api-ms-", "ext-ms-")) or low in present:
                continue
            _roots = site_packages if isinstance(site_packages, (list, tuple)) else [site_packages]
            for cand in [prefix / "DLLs" / dll, prefix / dll, *[Path(root) / dll for root in _roots]]:
                if not cand.is_file() or cand.stat().st_size == 0:
                    continue
                blob = cand.read_bytes()
                if not blob.startswith(b"MZ"):
                    continue
                entries["native/" + dll] = blob
                present.add(low)
                added.append(dll)
                break
    if added:
        log(f"[cratix] 补齐标准库扩展 DLL 依赖：{len(added)} 个")
    return added


def _retry_on_lock(fn, attempts: int = 30, label: str = "产物写入"):
    """产物可能被杀毒软件/索引服务短暂占用 → 有界重试（Windows 常态）。

    失败不是"重试就行"——超过重试上限仍然抛出（权限真有问题时要暴露）。
    上限从 12 提到 30：全量测试连跑时见过 13 秒仍被占用的情形（一次偶发失败）。
    """
    last: Exception | None = None
    warned = False
    for attempt in range(attempts):
        try:
            return fn()
        except PermissionError as exc:
            last = exc
            if not warned:
                # **静默等待 30 秒很吓人** ✅：产物在跑/杀毒扫描时明说在等什么 ✅。
                print(
                    f"[cratix] 等待文件释放（{label}）：产物可能正在运行或被杀毒软件扫描；"
                    "如长时间不结束请关闭正在运行的产物",
                    file=sys.stderr,
                )
                warned = True
            time.sleep(min(0.2 * (attempt + 1), 2.0))
    raise SystemExit(f"[cratix] {label} 失败（文件被占用）：{last}")


def _ensure_writable_dir(path: Path) -> None:
    """建目录 + 真写一个探针文件 ✅：只读源码目录（CI checkout / 只读共享盘 ✅）会在这里
    给出**中文错误** ✅ —— 旧口径直接抛 PermissionError traceback ✅（用户看不懂 ✅）。
    """
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".cratix-write-probe"
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
    except OSError as exc:
        raise SystemExit(
            "[cratix] 构建目录不可写：" + str(path) + "（" + str(exc) + "）" + chr(10)
            + "  产物固定写到 <项目根>/build/ 下；只读源码目录（CI checkout / 只读共享盘）"
            + "请先复制到可写位置再构建。"
        ) from exc


def _human_bytes(n: int) -> str:
    """字节数转人话（1.5 MB / 812 KB / 37 B）✅ —— 摘要里比裸字节数好读 ✅。"""
    try:
        value = float(n)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return str(int(value)) + " B"
            return ("%.1f" % value).rstrip("0").rstrip(".") + " " + unit
        value /= 1024.0
    return str(n) + " B"


def _print_summary(report, log, compact=False):
    """控制台摘要：分类 + 各阶段耗时 + 总耗时（构建结束必须输出 ✅）。"""
    cls = report.get("compiler_class", {})
    log("")
    log("构建完成 ✅")
    log("  模块分类：" + " / ".join(f"{k} {v}" for k, v in sorted(cls.items())))
    log("  载荷条目：" + str(report.get("entry_count", 0)))
    _artifacts = report.get("artifacts") or []
    if _artifacts:
        for item in _artifacts:
            log("  产物：" + str(item.get("path", "")) + "  " + _human_bytes(int(item.get("bytes") or 0))
                + "（" + str(int(item.get("bytes") or 0)) + " 字节）")
    else:
        for path in report.get("targets", []):
            log("  产物：" + path)
        log("  产物大小：" + _human_bytes(int(report.get("exe_bytes") or 0)))
    if report.get("exe_sha256"):
        log("  sha256：" + str(report.get("exe_sha256", ""))[:16])
    if not compact:
        log("  阶段耗时：")
        for name, seconds in report.get("timings", {}).items():
            log("    " + name.ljust(24) + str(seconds) + " s")
    log("  总耗时：" + str(report.get("total_seconds", 0)) + " s")


def _ensure_utf8_streams() -> None:
    """**库里也要安全** ✅ —— 构建过程里的日志含 ✅ 等非 ASCII ✅，
    GBK 控制台/管道下 `print` 会 UnicodeEncodeError **直接打断构建** ✅。
    CLI 早就重配过 ✅；直接被库调用（测试/CI）时也要重配 ✅（幂等 ✅）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:  # noqa: BLE001 - 非 tty 时没有 reconfigure ✅
            pass


def build(cfg: Config, log=print, quiet: bool = False) -> BuildOutcome:
    """执行一次完整构建。返回 BuildOutcome（失败时 error 非空）。

    `quiet=True` ✅：只保留**警告/错误**（进度行全部静默）✅ —— 最终摘要仍然打印 ✅
    （CI 里要的是一行产物路径 + 体积 ✅，不是几十行阶段日志 ✅）。
    """
    _ensure_utf8_streams()
    timer = _Timer()
    build_dir = cfg.build_dir
    stage = build_dir / "stage"
    out = cfg.out_dir

    prefix = _python_prefix()
    site_packages = _site_packages()
    if not prefix.is_dir():
        raise SystemExit(f"[cratix] 解释器前缀不存在：{prefix}")
    if not site_packages:
        raise SystemExit(
            "[cratix] 找不到 site-packages（系统与用户 site 都不存在）；"
            "可用 CRATIX_SITE_PACKAGES 指定（多个根用 os.pathsep 分隔）"
        )
    _check_plain_dirs([(build_dir, "build/cratix"), (out, "build/public"), (stage, "stage")])
    _ensure_writable_dir(build_dir)
    _ensure_writable_dir(out)
    _ensure_writable_dir(stage)
    # **MAX_PATH 预警** ✅：Windows 的 CreateProcess 对**可执行文件路径**有 MAX_PATH（260）限制 ✅
    # —— 超过时启动直接报 WinError 206（“文件名或扩展名太长” ✅，用户看不懂 ✅）。
    # 构建本身能完成（exe 可以做 CI 产物/打包上传 ✅），但**本机跑不起来** ✅ -> 响亮警告 ✅。
    _exe_probe = out / (cfg.name + "_" + cfg.version + ".exe")
    if len(str(_exe_probe)) > 250:
        # **直接失败、不要往下走**（#457）：以前只警告 ✅ -> 后面 MSVC 在**长路径工作目录**里编译 stub ✅
        # 会报出完全不相干的 `The current directory is invalid.` ✅（实测 ✅）——
        # 用户既看不懂 ✅，还白等了 20 多秒 ✅。长路径 `\\?\` 前缀在链接器那一段也不被支持 ✅，
        # 所以这里**只能**给出可执行的建议 ✅（挪短路径 ✅ / 缩短 name/version ✅）。
        log(
            "[cratix] 错误：产物路径长度 " + str(len(str(_exe_probe))) + " 超过 Windows MAX_PATH 上限（260）——"
            " 这个 exe 既做不出来也启动不了"
        )
        log("        产物路径：" + str(_exe_probe))
        log("        请把项目移到更短的路径，或缩短 [project] name / version 后重试")
        raise SystemExit("[cratix] 构建中止：产物路径超过 Windows MAX_PATH（260）")
    lock = _lock_build_dir(build_dir)
    progress_log = log
    if quiet:
        _base = log

        def progress_log(msg, *a, **k):  # noqa: F811 - 有意遮蔽
            text = str(msg)
            if any(word in text for word in ("警告", "错误", "失败")):
                _base(msg, *a, **k)

    try:
        return _build_locked(
        cfg, timer, prefix, site_packages, stage, out, progress_log, summary_log=log, compact_summary=quiet
    )
    finally:
        try:
            lock.close()
        except OSError:
            pass


def _strict_aot_problem(cfg, aot_function_counts, aot_failures, module_coverage, log):
    """严格 AOT 判定 ✅（主流程与 `--compile-only` 共用 ✅ —— 两份逻辑会漂 ✅）。"""
    if not cfg.strict_aot:
        return None
    _allow = list(getattr(cfg, "strict_aot_allow", None) or [])
    _allowed_hits = []
    if _allow:
        for _mname, _minfo in sorted(module_coverage.items()):
            for _item in (_minfo.get("fallback_details") or []):
                _reason = str(_item.get("reason") or "")
                if any(word and word in _reason for word in _allow):
                    _allowed_hits.append((_mname, _item.get("name"), _reason))
        if _allowed_hits:
            log("[cratix] 严格 AOT 白名单：放行 " + str(len(_allowed_hits)) + " 处回退")
            for _mname, _fname, _reason in _allowed_hits[:8]:
                log("  · " + _mname + "." + str(_fname) + "： " + _reason[:80])
    _blocked_fallback = max(0, aot_function_counts["fallback"] - len(_allowed_hits))
    real_failures = {
        name: reason
        for name, reason in aot_failures.items()
        if "没有可 AOT 化的函数" not in str(reason)
    }
    problems = []
    if _blocked_fallback:
        problems.append(str(_blocked_fallback) + " 个函数回退")
        # **把"谁回退了、为什么"直接打出来**（#466）：以前只说个数 ✅，
        # 用户还得再跑一次 `cratix explain` ✅ —— 严格模式本来就是 CI 用的 ✅，一次说清更省事 ✅。
        # 白名单放行的那几处不再列 ✅（它们不算问题 ✅）。
        _allowed_keys = {(_m, _f) for (_m, _f, _r) in _allowed_hits}
        _shown = 0
        for _mname, _minfo in sorted(module_coverage.items()):
            for _item in (_minfo.get("fallback_details") or []):
                _reason = str(_item.get("reason") or "")
                if any(word and word in _reason for word in _allow):
                    continue
                if (_mname, _item.get("name")) in _allowed_keys:
                    continue
                if _shown >= 10:
                    log("  · ...（还有更多回退，见 cratix explain --only fallback）")
                    break
                log("  ⬜ " + _mname + "." + str(_item.get("name")) + "：" + _reason[:100])
                _shown += 1
        if _shown == 0:
            log("  （回退函数名不可用，用 cratix explain --only fallback 查看）")
    if real_failures:
        problems.append(str(len(real_failures)) + " 个模块回退")
    if not problems:
        return None
    return "; ".join(problems)


def _build_stub_shared(plat, variant_dir: Path, cache_root: Path, variant: str, cfg, log,
                      wait_seconds: float = 15.0, version_info: dict | None = None,
                      uac_level: str = "asInvoker") -> Path:
    """**共享目录里编 stub** ✅ —— 同一台机器上两个构建同时来也不能打架 ✅。

    为什么需要 ✅：stub 缓存是**跨工程共享**的 ✅（#357 ✅）。两个构建（CI 矩阵 ✅ / 并行测试 ✅）
    同时冷启动会**在同一个目录里跑 cl.exe** ✅ -> 目标 obj/exe 互相覆盖 ✅、pdb 写冲突 ✅。

    口径 ✅：
    1. 抢 `variant/.build.lock`（`O_CREAT|O_EXCL` ✅）—— 抢到就正常编 ✅，编完删锁 ✅；
    2. 没抢到 = 别人在编 ✅ -> 轮询等 `stub.exe` 出现（最多 ~15 s ✅），出现就复用 ✅；
    3. 还是等不到 ✅ -> **自己编到进程私有目录** ✅（能构建成功最重要 ✅，只是这次不复用缓存 ✅）。
    """
    try:
        variant_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return plat.build_stub(variant_dir, cfg.console, cfg.icon,
                              version_info=version_info, uac_level=uac_level)
    lock = variant_dir / ".build.lock"
    got_lock = False
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
        got_lock = True
    except OSError:
        got_lock = False
    if got_lock:
        try:
            return plat.build_stub(variant_dir, cfg.console, cfg.icon,
                              version_info=version_info, uac_level=uac_level)
        finally:
            try:
                lock.unlink()
            except OSError:
                pass
    # 别人在编 -> 等结果
    deadline = time.time() + max(0.0, float(wait_seconds))
    while time.time() < deadline:
        try:
            candidate = variant_dir / "stub.exe"
            if candidate.is_file() and candidate.stat().st_size > 0:
                return candidate
        except OSError:
            pass
        time.sleep(0.2)
    private = cache_root / (variant + ".tmp." + str(os.getpid()) + "." + str(time.time_ns()))
    log("[cratix] 提示：stub 缓存目录被别的构建占用，本次编到临时目录（不影响产物）")
    return plat.build_stub(private, cfg.console, cfg.icon,
                              version_info=version_info, uac_level=uac_level)


def _compile_only_outcome(cfg, closure, build_dir, prefix, timer, log, summary_log=None) -> BuildOutcome:
    """`cratix build --compile-only` ✅ —— 只做 AOT 编译 + 覆盖率判定 ✅，**不打包** ✅。

    用途 ✅：CI 里验证"每个函数都 AOT 了" ✅（`--strict-aot` 语义完全一致 ✅），
    但不用付载荷写出/拼装/十几 MB 产物的钱 ✅。
    """
    from ..compiler import aot as aot_mod

    compiled_modules: list[str] = []
    aot_failures: dict[str, str] = {}
    aot_function_counts = {"aot": 0, "fallback": 0}
    module_coverage: dict = {}
    if cfg.backend == "aot":
        targets = []
        for name in sorted(closure.modules):
            rel = name.replace(".", "/")
            for candidate in (cfg.project_root / (rel + ".py"), cfg.project_root / rel / "__init__.py"):
                if candidate.is_file():
                    targets.append((name, candidate))
                    break
        _entries, aot_records, aot_failures, compiled_modules = aot_mod.compile_modules(
            targets,
            build_dir / "aot",
            prefix,
            options=cfg.entry + "|" + str(cfg.probe),
            jobs=(cfg.jobs if cfg.jobs > 0 else _auto_compile_jobs()),
        )
        for rec in aot_records:
            info = rec.get("aot") or {}
            aot_function_counts["aot"] += len(info.get("functions") or [])
            aot_function_counts["fallback"] += len(info.get("fallback_functions") or [])
            module_coverage[rec.get("module", "")] = {
                "functions_aot": len(info.get("functions") or []),
                "functions_fallback": len(info.get("fallback_functions") or []),
                "fallback_reasons": list(info.get("fallback_functions") or []),
                "fallback_details": list(info.get("fallback_details") or []),
            }
        # **差分探针也要跑** ✅：`--compile-only` 的判定必须与真构建一致 ✅。
        if cfg.probe != "off" and aot_records:
            from ..compiler import probe as probe_mod

            source_by_name = dict(targets)
            rejected: set = set()
            probe_diffs: dict = {}
            for rec in list(aot_records):
                name = rec["module"]
                source_path = source_by_name.get(name)
                if source_path is None:
                    continue
                stem = rec["init"][len("PyInit_"):]
                verdict = probe_mod.probe_module(source_path, name, build_dir / "aot" / (stem + ".pyd"), rec["init"])
                if verdict["ok"]:
                    continue
                rejected.add(name)
                probe_diffs[name] = verdict["diffs"] or [verdict.get("error", "")]
            if rejected:
                if cfg.probe == "strict":
                    raise SystemExit("[cratix] 差分探针失败（strict ✅）：" + "; ".join(sorted(rejected)))
                for name in rejected:
                    aot_failures[name] = "差分探针：" + "; ".join(probe_diffs.get(name, ["未知"]))[:300]
                compiled_modules = [m for m in compiled_modules if m not in rejected]
                log("[cratix] 差分探针：" + str(len(rejected)) + " 个模块回退 .pyc")
        log("[cratix] AOT 编译：" + str(len(compiled_modules)) + " 个模块成功 / " + str(len(aot_failures)) + " 个回退 .pyc")
    fallback_modules = [m for m in sorted(closure.modules) if m not in set(compiled_modules)]
    timer.mark("编译（backend=" + cfg.backend + "）")
    _total = aot_function_counts["aot"] + aot_function_counts["fallback"]
    report = {
        "version": cfg.version,
        "product": cfg.name,
        "compile_only": True,
        "exe": "",
        "exe_bytes": 0,
        "exe_sha256": "",
        "targets": [],
        "artifacts": [],
        "planned_modules": len(closure.modules),
        "compiled_modules": len(compiled_modules),
        "fallback_modules": len(fallback_modules),
        "compiler_class": {"aot": len(compiled_modules), "pyc": len(fallback_modules)},
        "aot_modules": sorted(compiled_modules),
        "pyc_modules": fallback_modules,
        "compile_failures": {},
        "probe_failures": {},
        "aot": {
            "compiled": len(compiled_modules),
            "functions_aot": aot_function_counts["aot"],
            "functions_fallback": aot_function_counts["fallback"],
            "coverage": {
                "functions_aot": aot_function_counts["aot"],
                "functions_fallback": aot_function_counts["fallback"],
                "functions_total": _total,
                "ratio": (aot_function_counts["aot"] / _total) if _total else 1.0,
                "modules": module_coverage,
            },
            "failures_by_reason": aot_failures,
            "timings": {},
        },
        "strict_aot": bool(cfg.strict_aot),
        # **构建时的实际设置**（#484）：都会编进 exe，事后无法从产物反推。
        "settings": {
            "name": str(cfg.name),
            "version": str(cfg.version),
            "console": bool(cfg.console),
            "icon": str(cfg.icon) if cfg.icon else "",
            "uac": str(getattr(cfg, "uac", "asInvoker") or "asInvoker"),
            "backend": str(getattr(cfg, "backend", "") or ""),
            "targets_requested": [str(item) for item in (cfg.targets or [])],
        },
        "timings": timer.as_dict(),
        "total_seconds": timer.total,
        "entry_count": 0,
        "third_party_tops": [],
        "missing_tops": [],
        "project_data_files": [],
        "empty_include_patterns": [],
        "native_deps_missing": [],
        "bootstrap_backend": "pyc",
    }
    # **先落 report.json 再判严格模式** ✅：CI 里失败也要能拿到覆盖率明细 ✅（解析报告即可 ✅）。
    write_report(build_dir / "report.json", report)
    _strict_problem = _strict_aot_problem(cfg, aot_function_counts, aot_failures, module_coverage, log)
    if _strict_problem:
        log("[cratix] 严格 AOT 失败：" + _strict_problem)
        for name in sorted(aot_failures):
            # **空的 __init__.py 不算失败**（#466）：它没有函数，打一行"没有可 AOT 化的函数"只会让人以为哪里坏了。
            if "没有可 AOT 化的函数" in str(aot_failures[name]):
                continue
            log("  " + name + " -> " + str(aot_failures[name])[:120])
        return BuildOutcome(ok=False, targets=[], report=report, error="strict-aot: " + _strict_problem)
    if not bool(getattr(cfg, "compile_only_quiet", False)):
        pass
    log("[cratix] 仅编译（--compile-only）：AOT " + str(aot_function_counts["aot"])
        + " / 回退 " + str(aot_function_counts["fallback"])
        + "（模块 AOT " + str(len(compiled_modules)) + " / 回退 " + str(len(fallback_modules)) + "）")
    return BuildOutcome(ok=True, targets=[], report=report)


def _build_locked(cfg, timer, prefix, site_packages, stage, out, log, summary_log=None, compact_summary=False) -> BuildOutcome:
    from .. import __version__ as cratix_version

    # **裁剪表必须在“收集”之前生效** ✅：以前 apply_policy 在收集完之后才调 ✅ ->
    # `cratix build --config path/to/cratix.toml` 从**别的目录**构建时，收集阶段用的还是
    # defaults 导入时（cwd 配置）的旧表 ✅ -> exclude_* / project_tops 被**静默忽略** ✅（实测）。
    policy = defaults.apply_policy(cfg.policy)

    # --- 1. 依赖闭包 ---
    build_dir = cfg.build_dir
    entry_file = _entry_file(cfg)
    _validate_entry_attr(cfg, entry_file)
    closure = deps.collect(cfg.project_root, entry_file)
    log(f"[cratix] 依赖闭包：{len(closure.modules)} 个模块 / {len(closure.files)} 个文件")
    timer.mark("依赖闭包")
    # **`--compile-only`** ✅：闭包之后直接进编译 ✅，不收集载荷、不写 stub、不拼装 ✅。
    if getattr(cfg, "compile_only", False):
        return _compile_only_outcome(cfg, closure, cfg.build_dir, prefix, timer, log, summary_log)

    # **项目顶层包自动登记** ✅：`project_tops` 的语义是“这个名字归项目，别去 site-packages 收” ✅。
    # 以前只认配置 ✅ -> 第三方包 `import mytop` 且站点里也有同名包时 ✅，站点版本会被收进来 ✅
    # 并**覆盖**项目自己的 mytop ✅（实测：产物打印 `dep-site` ✅，应为 `dep-project` ✅）。
    # 项目根下的包（有 __init__.py 的目录）与单文件模块自动并入 ✅；配置仍可追加 ✅。
    _auto_tops: set[str] = set()
    try:
        for _child in cfg.project_root.iterdir():
            if _child.is_dir() and (_child / "__init__.py").is_file():
                _auto_tops.add(_child.name)
            elif _child.is_file() and _child.suffix == ".py":
                _auto_tops.add(_child.stem)
    except OSError:
        pass
    _merged_tops = frozenset(set(defaults.PROJECT_TOPS) | _auto_tops)
    if _merged_tops != defaults.PROJECT_TOPS:
        defaults.PROJECT_TOPS = _merged_tops

    # **项目模块不能与标准库同名** ✅：产物里两者共用同一个导入命名空间 ✅ ——
    # 实测两种坏法 ✅：`json.py` 被标准库包 `json/` 盖住（项目模块永远用不上 ✅）；
    # `json/` 包则**覆盖**标准库条目 ✅ -> 连 bootstrap 的 json.loads 都没了 ✅ ->
    # 产物 "bootstrap 装载失败" ✅（启动即崩 ✅，退出码 2 ✅）。
    # 构建期直接失败 ✅ 比产物运行期崩好 ✅（也让 "同名模块" 的语义不再含糊 ✅）。
    _stdlib_names = getattr(sys, "stdlib_module_names", frozenset())
    _shadow = sorted({name.split(".", 1)[0] for name in closure.modules} & set(_stdlib_names))
    if _shadow:
        raise SystemExit(
            "[cratix] 项目模块与标准库同名（运行时无法共存）：" + ", ".join(_shadow)
            + chr(10)
            + "  为什么会崩：产物里项目模块与标准库共用一个导入命名空间 —— 同名会互相覆盖；"
            + "标准库被覆盖时连引导模块都会加载失败。"
            + chr(10)
            + "  下一步：把 " + ", ".join(_shadow) + " 改名；如果确实要这个文件名，"
            + "把它放进包内（例如 mypkg/json.py —— 导入名 mypkg.json 就不冲突）。"
        )

    # --- 2. 收集（3 线程并行：标准库 / 项目 / 第三方）---
    entries: dict[str, bytes] = {}
    extensions: list[dict] = []
    # **标准库闭包** ✅：`stdlib_scope = "closure"` 时先算"会被 import 到的标准库模块" ✅
    # （种子 = 项目闭包 + 第三方条目名 ✅ + 解释器启动基座 ✅），只收它们的 .pyc ✅。
    _stdlib_only = None
    # **默认（all ✅）三路并行** ✅ —— 标准库编译与项目/第三方收集同时跑 ✅；
    # 只有 `stdlib_scope = "closure"` 才需要先拿到项目/第三方模块名 ✅（那时才串行 ✅）。
    if str(getattr(cfg, "stdlib_scope", "all")) != "closure":
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            f_std = pool.submit(payload.collect_stdlib, prefix, stage, log)
            f_proj = pool.submit(payload.collect_project, closure, cfg.project_root, stage, log)
            f_third = pool.submit(
                payload.collect_third_party, closure, site_packages, stage, log,
                extra_tops=getattr(cfg, "include_modules", None) or (),
                project_root=cfg.project_root,
            )
            stdlib_entries = f_std.result()
            project_entries = f_proj.result()
            third = f_third.result()
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f_proj = pool.submit(payload.collect_project, closure, cfg.project_root, stage, log)
            f_third = pool.submit(
                payload.collect_third_party, closure, site_packages, stage, log,
                extra_tops=getattr(cfg, "include_modules", None) or (),
                project_root=cfg.project_root,
            )
            project_entries = f_proj.result()
            third = f_third.result()
        stdlib_entries = {}
    if str(getattr(cfg, "stdlib_scope", "all")) == "closure":
        try:
            from ..packaging import stdlib_closure

            _seeds = set(closure.modules) | set(getattr(cfg, "include_modules", None) or ())
            for _name in third["entries"]:
                _stem = _name[:-4] if _name.endswith(".pyc") else _name
                _seeds.add(_stem.replace("/", "."))
            _mods, _unknown = stdlib_closure.resolve(prefix, _seeds, log)
            if _mods is not None:
                _stdlib_only = _mods
                log("[payload] stdlib_scope=closure：标准库闭包 " + str(len(_mods)) + " 个模块"
                    + ("（另有 " + str(len(_unknown)) + " 个名字解析不到 —— 第三方/项目/别名 ✅）" if _unknown else ""))
        except Exception as exc:  # noqa: BLE001 - 算不出来就退回全收（宁可大不能缺 ✅）
            log("[payload] 警告：标准库闭包计算失败（" + type(exc).__name__ + "）—— 退回全收 ✅")
            _stdlib_only = None
    # **只有 closure 模式才要在这里单独收** ✅：all 模式已经在上面三路并行里收完了 ✅
    # （无条件再收一遍 = 白干一遍标准库编译 ✅ + 把并行收益抹掉 ✅）。
    if str(getattr(cfg, "stdlib_scope", "all")) == "closure":
        stdlib_entries = payload.collect_stdlib(prefix, stage, log, only_modules=_stdlib_only)
    entries.update(stdlib_entries)
    entries.update(project_entries)
    # **项目数据文件** ✅：`[payload] include_files` 的 glob（相对项目根 ✅）。
    project_data = payload.collect_project_data(
        cfg.project_root, getattr(cfg, "include_files", None) or (), entries, log
    )
    project_data_files = list(project_data["added"])
    empty_include_patterns = list(project_data["unmatched"])
    entries.update(third["entries"])
    extensions.extend(third["extensions"])
    third_tops = sorted(third["tops"])
    missing_tops = list(third.get("missing_tops") or [])
    timer.mark("标准库 + 项目 + 第三方")
    # **可选依赖/漏装** ✅：只警告不拦构建 ✅（try/except ImportError 是合法写法 ✅）；
    # report.json 里也留一份 ✅ -> CI 不用等运行时才发现 ✅。
    if missing_tops:
        log("[cratix] 警告：这些静态 import 的第三方模块没找到（构建继续；运行到才会报错）："
            + ", ".join(missing_tops))
        log("  常见原因：可选依赖（try/except ImportError）、名字写错、或需要先 pip install / 设 CRATIX_SITE_PACKAGES")
    # **裁剪提示**：项目源码 import 了被裁掉的模块时给一行警告（不拦构建）
    # 实测：exclude_stdlib=["json"] 而代码 import json -> 构建成功、运行时 ModuleNotFoundError。
    # 只看**项目自己**的 import（stdlib 闭包不在这里暴露）；裁剪表常用于可选依赖，所以只警告。
    try:
        import ast as _ast

        _imported = set()
        for _rel in sorted(closure.files)[:400]:
            _src = cfg.project_root / _rel
            if not _src.is_file():
                continue
            try:
                _tree = _ast.parse(_src.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            for _node in _ast.walk(_tree):
                if isinstance(_node, _ast.Import):
                    _imported.update(_a.name.split(".")[0] for _a in _node.names)
                elif isinstance(_node, _ast.ImportFrom) and _node.module:
                    _imported.add(_node.module.split(".")[0])
        _hits = _excluded_import_hits(_imported, policy)
        if _hits:
            log(
                "[cratix] 警告：这些模块被裁剪表排除，但项目源码里 import 了："
                + ", ".join(_hits[:8])
                + "（运行时会 ModuleNotFoundError；若确认是可选依赖请忽略）"
            )
    except Exception:
        pass
    # --- 3. 原生二进制 + PE 导入闭包校验 ---
    _native_list = list(defaults.NATIVE_IN_PACKAGE)
    if policy.get("native_in_package"):
        # **覆盖不能把解释器本体甩掉**：缺 python3xx.dll/python3.dll/zlib1.dll 产物直接起不来。
        _native_list, _native_missing = defaults.merge_required_native(_native_list)
        if _native_missing:
            log(
                "[cratix] 警告：native_in_package 缺少必需的原生库："
                + ", ".join(_native_missing)
                + "（否则产物无法启动）—— 已自动补回"
            )
    entries.update(payload.collect_native(site_packages, prefix, _native_list, log))
    # **标准库扩展的收录口径** ✅：`[payload] ext_scope = "closure"` 时只收闭包里出现过的 ✅
    # （closure.modules 是静态可达的全部模块名 ✅ -> 不会出现"带了没人用的 tcl/tk" ✅）。
    _ext_allow = None
    if str(getattr(cfg, "ext_scope", "all")) == "closure":
        try:
            # **闭包 + 显式 include_modules** ✅：标准库包装层（ssl/socket/sqlite3 ✅）
            # 不在**项目**闭包里 ✅ -> 需要扩展时用 `[payload] include_modules` 点名 ✅
            # （例如 `include_modules = ["_ssl", "_hashlib"]` ✅）。
            _ext_allow = set(closure.modules) | {str(m) for m in (getattr(cfg, "include_modules", None) or ())}
            log("[payload] ext_scope=closure：标准库扩展只收闭包/include_modules 里出现过的（共 " + str(len(_ext_allow)) + " 个模块名）")
        except Exception:  # noqa: BLE001 - 拿不到闭包就退回 all（宁可大不能缺 ✅）
            _ext_allow = None
    stdlib_ext = payload.collect_stdlib_extensions(prefix, log, allow_modules=_ext_allow)
    # **体积建议** ✅：默认口径收了 C 扩展 ✅，但闭包里根本没用到那个"包装模块" ✅ ->
    # 直接告诉用户这一条怎么省（比让人自己盯 `cratix payload` 快得多 ✅）。
    try:
        _closure_names = set(closure.modules) | {str(m) for m in (getattr(cfg, "include_modules", None) or ())}
        _heavy = (
            ("_tkinter", "tkinter", "Tcl/Tk"),
            ("_ssl", "ssl", "OpenSSL"),
            ("_sqlite3", "sqlite3", "SQLite"),
            ("_decimal", "decimal", "libmpdec"),
        )
        _unused_ext = [
            (ext, label) for ext, wrapper, label in _heavy
            if ext in {rec["module"] for rec in stdlib_ext["extensions"]}
            and wrapper not in _closure_names
            and ext not in _closure_names
        ]
        if _unused_ext and str(getattr(cfg, "ext_scope", "all")) == "all":
            log("[cratix] 提示：载荷里带了 " + "、".join(label for _ext, label in _unused_ext)
                + "，但项目闭包里没用到（约省几 MB：加 --ext-scope closure 或 [payload] ext_scope = \"closure\"）")
    except Exception:  # noqa: BLE001 - 建议失败不影响构建
        pass
    entries.update(stdlib_ext["entries"])
    extensions.extend(stdlib_ext["extensions"])
    _fill_extension_dlls(entries, prefix, site_packages, log)
    native_deps = payload.native_dependencies(
        {k: v for k, v in entries.items() if k.lower().endswith((".dll", ".pyd"))},
        site_packages,
    )
    missing = _native_closure_check(entries, native_deps, log)
    if missing:
        raise SystemExit(
            "[cratix] 以下 DLL 依赖未进包（非系统 DLL，构建失败）：" + chr(10) + "  " + chr(10).join(missing[:30])
        )
    timer.mark("原生二进制 + PE 依赖闭包")

    # --- 4. 编译（backend=pyc 时无 AOT 产物；backend=aot 走自研编译器）---
    compiled_modules: list[str] = []
    aot_failures: dict[str, str] = {}
    aot_function_counts = {"aot": 0, "fallback": 0}
    # **覆盖率** ✅：每个模块 AOT 化/回退的函数数 ✅（M5 的"覆盖率提升"要有基线 ✅）
    module_coverage: dict = {}
    if cfg.backend == "aot":
        from ..compiler import aot as aot_mod

        targets = []
        for name in sorted(closure.modules):
            rel = name.replace(".", "/")
            for candidate in (cfg.project_root / (rel + ".py"), cfg.project_root / rel / "__init__.py"):
                if candidate.is_file():
                    targets.append((name, candidate))
                    break
        aot_entries, aot_records, aot_failures, compiled_modules = aot_mod.compile_modules(
            targets,
            build_dir / "aot",
            prefix,
            options=cfg.entry + "|" + str(cfg.probe),
            # **`--jobs` 也管 AOT 模块编译** ✅：每个模块独立临时目录/指纹 ✅ -> 可并发 ✅
            jobs=(cfg.jobs if cfg.jobs > 0 else _auto_compile_jobs()),
        )
        entries.update(aot_entries)
        extensions.extend(aot_records)
        for rec in aot_records:
            info = rec.get("aot") or {}
            aot_function_counts["aot"] += len(info.get("functions") or [])
            aot_function_counts["fallback"] += len(info.get("fallback_functions") or [])
            module_coverage[rec.get("module", "")] = {
                "functions_aot": len(info.get("functions") or []),
                "functions_fallback": len(info.get("fallback_functions") or []),
                # **回退函数名 + 原因**：strict 失败时要能直接看到是哪个函数、为什么（#208）
                "fallback_reasons": list(info.get("fallback_functions") or []),
                # 名字 + 原因：严格模式白名单按"原因"匹配
                "fallback_details": list(info.get("fallback_details") or []),
            }

        # --- 双进程差分探针 ✅ ---
        # 源码版 vs AOT 版 ✅ 两个**独立子进程** ✅（同进程会污染 sys.modules ✅）。
        # 不一致 → 该模块**回退 .pyc** ✅（构建仍成功 ✅）；strict 模式 → 构建失败 ✅。
        if cfg.probe != "off" and aot_records:
            from ..compiler import probe as probe_mod

            source_by_name = dict(targets)
            rejected: set = set()
            probe_diffs: dict[str, list[str]] = {}
            for rec in list(aot_records):
                name = rec["module"]
                source_path = source_by_name.get(name)
                if source_path is None:
                    continue
                stem = rec["init"][len("PyInit_"):]
                pyd_path = build_dir / "aot" / (stem + ".pyd")
                verdict = probe_mod.probe_module(
                    source_path, name, pyd_path, rec["init"]
                )
                if verdict["ok"]:
                    continue
                rejected.add(name)
                probe_diffs[name] = verdict["diffs"] or [verdict.get("error", "")]
            if rejected:
                if cfg.probe == "strict":
                    raise SystemExit(
                        "[cratix] 差分探针失败（strict ✅）："
                        + chr(10)
                        + chr(10).join(
                            "  " + name + ": " + "; ".join(diffs[:3])
                            for name, diffs in sorted(probe_diffs.items())
                        )
                    )
                # 回退 ✅：把 .pyd 从载荷里摘掉 ✅（.pyc 回退集已经在载荷里 ✅）
                for rec in list(aot_records):
                    if rec["module"] in rejected:
                        aot_records.remove(rec)
                        extensions.remove(rec)
                        entries.pop(rec["entry"], None)
                        aot_failures[rec["module"]] = "差分探针：" + "; ".join(
                            probe_diffs.get(rec["module"], ["未知"])
                        )[:300]
                compiled_modules = [m for m in compiled_modules if m not in rejected]
                log(
                    "[cratix] 差分探针："
                    + str(len(rejected))
                    + " 个模块回退 .pyc"
                )
        log(
            "[cratix] AOT 编译："
            + str(len(compiled_modules))
            + " 个模块成功 / "
            + str(len(aot_failures))
            + " 个回退 .pyc"
        )
    fallback_modules = [m for m in sorted(closure.modules) if m not in set(compiled_modules)]
    timer.mark("编译（backend=" + cfg.backend + "）")

    # --- 5. 引导模块 + 冒烟模块 + 清单 ---
    bootstrap_entry = _compile_runtime_bootstrap(stage)
    bootstrap_backend = "pyc"
    # **引导模块原生化** ✅（dogfooding ✅ —— 用自研编译器编译 cratix 自己的引导模块 ✅）
    # stub 优先走 runtime/cratix_bootstrap.pyd ✅（D3 双路径 ✅）—— 启动更快 ✅ ✅。
    # **引导模块形态** ✅：
    #   native = 用自研编译器编译 ✅（dogfooding ✅ ✅ —— CRATIX_BOOTSTRAP=native ✅ 开启 ✅）；
    #   pyc   = 解释执行 ✅（**默认** ✅ —— native 与 AOT finder 在 memdl 解释器里
    #          仍有未定位的交互 ✅ → 偶发 0xC0000005 ✅；详见 docs/aot-pitfalls.md ✅）。
    want_native_bootstrap = (
        os.environ.get("CRATIX_BOOTSTRAP", "pyc").strip().lower() == "native"
    )
    if cfg.backend == "aot" and want_native_bootstrap:
        try:
            from ..compiler import driver

            boot_source = RUNTIME_DIR / "cratix_bootstrap.py"
            boot_mc = driver.compile_module(boot_source, "cratix_bootstrap")
            if boot_mc.module_ok and boot_mc.supported_names:
                boot_pyd = driver.build_pyd(
                    boot_mc,
                    build_dir / "aot",
                    alias_init="PyInit_cratix_bootstrap",
                )
                entries["runtime/cratix_bootstrap.pyd"] = boot_pyd.read_bytes()
                bootstrap_backend = "native"
                log(
                    "[cratix] 引导模块原生化："
                    + str(len(boot_mc.supported_names))
                    + " 个函数"
                )
            else:
                log("[cratix] 引导模块保持 .pyc 形态（" + (boot_mc.module_reason or "无可 AOT 化的函数") + "）")
        except Exception as exc:  # noqa: BLE001 - 原生化失败不应阻塞构建 ✅
            log("[cratix] 引导模块原生化失败（回退 .pyc）：" + str(exc)[:200])
    if bootstrap_backend == "pyc":
        entries[bootstrap_entry] = (stage / "pyc" / "cratix_bootstrap.pyc").read_bytes()
    else:
        entries.pop(bootstrap_entry, None)
    entries["cratix_smoke.pyc"] = _smoke_module_bytes(stage)
    entries["entry.txt"] = cfg.entry.encode("utf-8")
    meta = {
        "product": cfg.name,
        "version": cfg.version,
        "entry": cfg.entry,
        "python_prefix": str(prefix),
        "modules": sorted(closure.modules),
        "third_party_tops": third_tops,
        "entry_count": 0,
        "extensions": extensions,
        "native_deps": native_deps,
        "profile": "mem",
        "cratix": {
            "tool_version": cratix_version,
            "compiler": cfg.backend,
            "mode": "onefile" if "onefile" in cfg.targets else "onedir",
            "build_hash": "",
            "bootstrap": {"entry": "runtime/cratix_bootstrap.pyd" if bootstrap_backend == "native" else bootstrap_entry, "init": "PyInit_cratix_bootstrap" if bootstrap_backend == "native" else ""},
        },
    }
    timer.mark("引导模块 + 清单")

    # --- 6. 载荷写出 + stub 编译（并行）---
    build_dir = cfg.build_dir
    payload_path = build_dir / "payload.zip"
    # **平台接口** ✅（M6 ✅ —— stub 由平台编译 ✅）
    plat = platforms.current()
    # **压缩缓存也跨工程共享** ✅：ZSTD 34 个原生条目一压 3.5 s ✅ ——
    # 而压缩结果只跟"内容 + 级别"有关 ✅（键里已经有内容哈希 ✅）-> 换个工程就能复用 ✅。
    from ..packaging import caches as _caches

    _compress_cache = _caches.compress_root()
    # **stub 编译缓存也共享** ✅：以前每个工程都编一遍（~0.7 s ✅）；
    # stub 只跟"控制台/图标 + 源码指纹 + 工具链"有关 ✅ -> 按变体分目录共享 ✅。
    _stub_cache_root = _caches.stub_root()
    _variant = "console" if cfg.console else "gui"
    if cfg.icon is not None:
        try:
            import hashlib as _h

            _variant += "_icon" + _h.sha256(Path(cfg.icon).read_bytes()).hexdigest()[:8]
        except OSError:
            _variant += "_icon"
    # **版本资源也进缓存键**（#468）：VS_VERSIONINFO 编进 stub 里，所以名字/版本一变就得重编。
    _version_info = {
        "name": str(getattr(cfg, "name", "") or "app"),
        "version": str(getattr(cfg, "version", "") or "0.0.0"),
    }
    _variant += "_v" + _version_info["name"].replace(" ", "_") + "_" + _version_info["version"].replace(".", "_")
    _uac_level = str(getattr(cfg, "uac", "") or "asInvoker")
    if _uac_level != "asInvoker":
        _variant += "_uac" + _uac_level
    _stub_dir = _stub_cache_root / _variant
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f_payload = pool.submit(
            payload.write_payload, payload_path, entries, meta, _compress_cache,
        max(0, int(getattr(cfg, "jobs", 0) or 0)),
        )
        f_stub = pool.submit(_build_stub_shared, plat, _stub_dir, _stub_cache_root, _variant, cfg, log,
                              version_info=_version_info, uac_level=_uac_level)
        payload_path = f_payload.result()
        stub_exe = f_stub.result()
    # stub 从共享缓存**复制**进工程 ✅：拼装/报告仍读得到 ✅，工程目录也保持自描述 ✅。
    try:
        _local_stub = build_dir / "stub.exe"
        if Path(stub_exe).resolve() != _local_stub.resolve():
            shutil.copy2(stub_exe, _local_stub)
        stub_exe = _local_stub
    except OSError:
        pass
    timer.mark("载荷写出 + stub 编译")

    # --- 7. 拼装 ---
    produced: list[Path] = []
    for target in cfg.targets:
        if target == "onefile":
            out_exe = out / (cfg.name + "_" + cfg.version + ".exe")
            _retry_on_lock(
                lambda: assemble_mod.assemble(stub_exe, payload_path, out_exe),
                label="拼装 onefile 产物",
            )
            produced.append(out_exe)
        else:
            # onedir ✅：<产品>_<版本>/ 下放 stub（不含载荷）+ payload.zip ✅
            # → stub 走"旁置载荷"路径 ✅（D1/D2 ✅）→ 目录发行版 ✅
            target_dir = out / (cfg.name + "_" + cfg.version)
            target_dir.mkdir(parents=True, exist_ok=True)
            _retry_on_lock(
                lambda: shutil.copy2(stub_exe, target_dir / (cfg.name + ".exe")),
                label="写 onedir 启动器",
            )
            _retry_on_lock(
                lambda: shutil.copy2(payload_path, target_dir / "payload.zip"),
                label="写 onedir 载荷",
            )
            produced.append(target_dir)
    timer.mark("拼装")

    report = {
        "version": cfg.version,
        "product": cfg.name,
        "exe": str(produced[0]) if produced else "",
        # **onedir 产物是目录**：不能再当文件算 stat/sha256（实测踩过：只出 onedir 时构建末尾
        # 直接抛 PermissionError 崩掉）
        "exe_bytes": _artifact_bytes(produced[0]) if produced else 0,
        "exe_sha256": sha256_file(produced[0]) if produced and produced[0].is_file() else "",
        "targets": [str(p) for p in produced],
        # **每个产物自己的大小** ✅：多目标（onefile + onedir）时只看聚合值分不清谁大 ✅。
        "artifacts": [{"path": str(p), "bytes": _artifact_bytes(p)} for p in produced],
        "planned_modules": len(closure.modules),
        "compiled_modules": len(compiled_modules),
        "fallback_modules": len(fallback_modules),
        "compiler_class": {"aot": len(compiled_modules), "pyc": len(fallback_modules)},
        "aot_modules": sorted(compiled_modules),
        "pyc_modules": fallback_modules,
        "compile_failures": {},
        "probe_failures": {},
        "aot": {
            "compiled": len(compiled_modules),
            "functions_aot": aot_function_counts["aot"],
            "functions_fallback": aot_function_counts["fallback"],
            # **覆盖率** ✅：函数级 AOT 化比例 ✅（module 级也保留 ✅）
            "coverage": {
                "functions_aot": aot_function_counts["aot"],
                "functions_fallback": aot_function_counts["fallback"],
                "functions_total": aot_function_counts["aot"] + aot_function_counts["fallback"],
                "ratio": (
                    aot_function_counts["aot"]
                    / (aot_function_counts["aot"] + aot_function_counts["fallback"])
                    if (aot_function_counts["aot"] + aot_function_counts["fallback"])
                    else 1.0
                ),
                "modules": module_coverage,
            },
            "failures_by_reason": aot_failures,
            "timings": {},
        },
        "strict_aot": bool(cfg.strict_aot),
        # **构建时的实际设置**（#484）：都会编进 exe，事后无法从产物反推。
        "settings": {
            "name": str(cfg.name),
            "version": str(cfg.version),
            "console": bool(cfg.console),
            "icon": str(cfg.icon) if cfg.icon else "",
            "uac": str(getattr(cfg, "uac", "asInvoker") or "asInvoker"),
            "backend": str(getattr(cfg, "backend", "") or ""),
            "targets_requested": [str(item) for item in (cfg.targets or [])],
        },
        "timings": timer.as_dict(),
        "total_seconds": timer.total,
        "entry_count": meta.get("entry_count", 0),
        "third_party_tops": third_tops,
        "missing_tops": missing_tops,
        "project_data_files": project_data_files,
        "empty_include_patterns": empty_include_patterns,
        "native_deps_missing": [],
        "bootstrap_backend": bootstrap_backend,
    }
    # **严格模式** ✅：AOT 覆盖率不是 100% 就**构建失败** ✅（CI 里守住"没有静默回退" ✅）
    _strict_problem = _strict_aot_problem(cfg, aot_function_counts, aot_failures, module_coverage, log)
    if _strict_problem:
        log("[cratix] 严格 AOT 失败：" + _strict_problem)
        real_failures = {
            name: reason
            for name, reason in aot_failures.items()
            if "没有可 AOT 化的函数" not in str(reason)
        }
        for name in sorted(real_failures):
            log("  " + name + " -> " + str(real_failures[name])[:120])
        shown = 0
        for name, info in sorted(module_coverage.items()):
            if not info.get("functions_fallback"):
                continue
            log("  " + name + " 有 " + str(info["functions_fallback"]) + " 个函数回退")
            for item in list(info.get("fallback_reasons") or [])[:12]:
                if shown >= 12:
                    break
                log("      · " + str(item)[:140])
                shown += 1
        if shown >= 12:
            log("      ……（还有更多，用 cratix explain --only fallback 看全部）")
        log("  下一步：cratix explain --only fallback 查看原因，或去掉 --strict-aot 先构建")
        return BuildOutcome(ok=False, targets=produced, report=report, error="strict-aot: " + _strict_problem)
    write_report(build_dir / "report.json", report)
    _print_summary(report, summary_log or log, compact=compact_summary)
    return BuildOutcome(ok=True, targets=produced, report=report)