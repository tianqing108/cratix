"""crft 命令行入口。

退出码约定：
    0  成功
    1  构建失败（依赖 / 编译 / 探针 / 载荷校验）
    2  产物运行期校验失败
    3  用法错误（参数 / 配置）
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from . import __version__, platforms
from .build.pipeline import build
from .config import ConfigError, find_config, load_config

EXIT_OK = 0
EXIT_BUILD_FAIL = 1
EXIT_RUNTIME_FAIL = 2
EXIT_USAGE = 3

VERIFY_TIMEOUT_SEC = 120


@contextmanager
def _build_lock(lock_path: Path, timeout: float = 600.0):
    """阻塞式文件锁（跨平台）：给并发 `doctor` 的 stub 编译串行化。

    `crft doctor` 把 stub 编到共享的 `%TEMP%\\crft_doctor_stub`（为了跨次复用增量缓存）；
    并行跑多个 doctor 时（门禁里就是 4 路）会同时往同一个目录写 `cl` 的 .obj/.exe，
    表现为 `stub 可编译 -> 命令失败（退出码 1）`。这里用 `O_CREAT|O_EXCL` 原子抢锁，
    抢不到就等；陈旧锁（>10 分钟，进程崩溃遗留）自动清理；`finally` 必删。
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > 600:
                    lock_path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError(f"等待 stub 构建锁超时：{lock_path}")
            time.sleep(0.2)
    try:
        yield
    finally:
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def _print_config_warnings(cfg) -> None:
    """配置层“容易踩但不致命”的提示（未知项 / 预留项）✅ —— 走 stderr ✅（--json 输出不受污染 ✅）。"""
    for line in getattr(cfg, "warnings", None) or ():
        print("[crft] 提示：" + str(line), file=sys.stderr)


def _reconfigure_streams() -> None:
    """控制台默认 GBK —— 打印含替换字符的文本会 UnicodeEncodeError 直接打断构建 ✅。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:  # noqa: BLE001 - 非 tty 时没有 reconfigure ✅
            pass


def _cmd_build(args) -> int:
    config_path = Path(args.config).resolve() if args.config else find_config()
    # **并发压缩优先级** ✅：`--jobs` > `CRFT_JOBS` > `[build] jobs` ✅。
    _jobs_override = getattr(args, "jobs", None)
    _jobs_env = os.environ.get("CRFT_JOBS", "").strip()
    if _jobs_override is None and _jobs_env:
        try:
            _jobs_override = int(_jobs_env)
        except ValueError:
            print("[crft] CRFT_JOBS 必须是 >= 0 的整数（0 = 自动；1 = 串行）：" + repr(_jobs_env),
                  file=sys.stderr)
            return EXIT_USAGE
        if _jobs_override < 0:
            print("[crft] CRFT_JOBS 不能是负数：" + repr(_jobs_env), file=sys.stderr)
            return EXIT_USAGE
    overrides = {
        "target": args.target or None,
        "entry": args.entry or None,
        "console": True if args.console else (False if args.no_console else None),
        "icon": args.icon or None,
        "backend": args.backend,
        "probe": args.probe,
        "strict_aot": True if getattr(args, "strict_aot", False) else None,
        "strict_aot_allow": list(getattr(args, "strict_aot_allow", None) or []),
        "include_modules": list(getattr(args, "include_module", None) or []),
        "include_files": list(getattr(args, "include_file", None) or []),
        "jobs": _jobs_override,
        "ext_scope": getattr(args, "ext_scope", None) or None,
        "stdlib_scope": getattr(args, "stdlib_scope", None) or None,
        "compile_only": bool(getattr(args, "compile_only", False)),
    }
    cfg = load_config(config_path, overrides)
    _print_config_warnings(cfg)
    if cfg.strict_aot and cfg.backend != "aot":
        # **门禁不能静默失效** ✅：pyc 后端一个函数都不 AOT ✅ -> “严格 AOT”永远通过 ✅。
        print("[crft] --strict-aot / [compiler] strict_aot 需要 --backend aot（pyc 后端不会 AOT 编译任何函数，"
              "这个门禁等于没做检查）", file=sys.stderr)
        return EXIT_USAGE
    json_mode = bool(getattr(args, "json", False))
    # **`--clean`** ✅：清掉构建缓存（`build/crft` ✅）—— 增量/指纹/压缩缓存全在这里 ✅，
    # 产物目录 `build/public` 不动 ✅（下一次构建会覆盖 ✅，也方便对比新旧产物 ✅）。
    if getattr(args, "clean", False):
        import shutil as _shutil

        cache_dir = cfg.build_dir
        _clean_sink = sys.stderr if json_mode else sys.stdout
        if cache_dir.is_dir():
            _shutil.rmtree(cache_dir, ignore_errors=True)
            print("[crft] --clean：已清空构建缓存 " + str(cache_dir), file=_clean_sink)
        else:
            print("[crft] --clean：构建缓存本来就不存在 " + str(cache_dir), file=_clean_sink)
    quiet = bool(getattr(args, "quiet", False))
    # **`--json`** ✅：stdout 只留一份 JSON ✅（进度/摘要全部静默 ✅，警告仍走 stderr ✅）。
    if not quiet and not json_mode:
        print(f"[crft] 项目：{cfg.name} {cfg.version}  入口：{cfg.entry}")
        print("[crft] 目标：" + ", ".join(cfg.targets) + "  后端：" + cfg.backend)
    if json_mode:
        # **stdout 必须只有 JSON** ✅ -> 构建期的进度/摘要先收进缓冲区 ✅，再转给 stderr ✅
        # （信息不丢 ✅：CI 看 stdout 解析 ✅、人看 stderr 照样有摘要 ✅）。
        import contextlib as _contextlib
        import io as _io

        _buf = _io.StringIO()
        with _contextlib.redirect_stdout(_buf):
            outcome = build(cfg, quiet=True)
        _captured = _buf.getvalue()
        if _captured.strip():
            print(_captured, file=sys.stderr, end="")
    else:
        outcome = build(cfg, quiet=quiet)
    if json_mode:
        import json as _json

        _rep = outcome.report or {}
        _cov = (_rep.get("aot") or {}).get("coverage") or {}
        print(_json.dumps({
            "ok": bool(outcome.ok),
            "error": str(getattr(outcome, "error", "") or ""),
            "product": _rep.get("product"),
            "version": _rep.get("version"),
            "targets": [str(p) for p in (getattr(outcome, "targets", None) or [])],
            "artifacts": [
                {"path": str(a.get("path")), "bytes": int(a.get("bytes") or 0)}
                for a in (_rep.get("artifacts") or [])
            ],
            "exe": _rep.get("exe"),
            "exe_bytes": _rep.get("exe_bytes"),
            "exe_sha256": _rep.get("exe_sha256"),
            "entry_count": _rep.get("entry_count"),
            "modules": {
                "planned": _rep.get("planned_modules"),
                "aot": _rep.get("compiled_modules"),
                "pyc": len(_rep.get("pyc_modules") or []),
                "fallback": _rep.get("fallback_modules"),
                "compile_failures": len(_rep.get("compile_failures") or []),
            },
            "aot": {
                "functions_aot": _rep.get("aot", {}).get("functions_aot"),
                "functions_fallback": _rep.get("aot", {}).get("functions_fallback"),
                "functions_total": _cov.get("functions_total"),
                "ratio": _cov.get("ratio"),
            },
            # **构建时的实际设置**（#484）：这些都会编进 exe，事后无法从产物反推。
            "settings": _rep.get("settings"),
            "strict_aot": bool(_rep.get("strict_aot")),
            "missing_tops": [str(x) for x in (_rep.get("missing_tops") or [])],
            "empty_include_patterns": [str(x) for x in (_rep.get("empty_include_patterns") or [])],
            "total_seconds": _rep.get("total_seconds"),
            "timings": _rep.get("timings"),
            "report": str(cfg.build_dir / "report.json"),
        }, ensure_ascii=False, indent=2))
        return EXIT_OK if outcome.ok else EXIT_BUILD_FAIL
    if outcome.ok and not quiet:
        # **一行覆盖率摘要**：构建完就知道 AOT 覆盖，不用再单独跑 explain
        _rep = getattr(outcome, 'report', None) or {}
        _aot = _rep.get('aot') or {}
        _cov = _aot.get('coverage') or {}
        _total = int(_cov.get('functions_total') or 0)
        _okf = int(_cov.get('functions_aot') or 0)
        _badf = int(_cov.get('functions_fallback') or 0)
        _ratio = float(_cov.get('ratio') or 0.0)
        print('[crft] 模块：AOT ' + str(_rep.get('compiled_modules', 0))
              + ' / 回退 ' + str(_rep.get('fallback_modules', 0)))
        if _total:
            print('[crft] 函数：AOT ' + str(_okf) + ' / 回退 ' + str(_badf)
                  + ' = %.3f' % _ratio)
            if _badf:
                print('[crft] 查看回退原因：crft explain --only fallback')
    if not outcome.ok:
        # 失败时给一条可执行的下一步：工具链类问题先跑 doctor，别让人对着输出找原因
        _lower = str(getattr(outcome, 'error', '') or '').lower()
        if any(word in _lower for word in ('cl.exe', 'vcvars', 'msvc', 'c1xx', 'link.exe')):
            print('[crft] 提示：像是工具链问题，先跑 crft doctor 逐条检查（Python 头文件 / MSVC / 临时目录）')
    return EXIT_OK if outcome.ok else EXIT_BUILD_FAIL


def _cmd_deps(args) -> int:
    from .packaging import deps

    config_path = Path(args.config).resolve() if args.config else find_config()
    cfg = load_config(config_path, {"entry": args.entry or None})
    _print_config_warnings(cfg)
    rel = cfg.entry_module.replace(".", "/")
    entry_file = None
    for candidate in (cfg.project_root / (rel + ".py"), cfg.project_root / rel / "__init__.py"):
        if candidate.is_file():
            entry_file = candidate
            break
    if entry_file is None:
        print(f"[crft] 找不到入口模块源码：{cfg.entry_module}（检查 crft.toml 的 entry 是否拼错；模块必须在项目根下，或先跑 crft deps 看依赖清单）", file=sys.stderr)
        return EXIT_USAGE
    closure = deps.collect(cfg.project_root, entry_file)
    if getattr(args, "json", False):
        # **--json**：给 CI/工具用（模块 -> 项目内文件）
        import json as _json

        items = []
        for name in sorted(closure.modules):
            rel = name.replace(".", "/")
            src_path = cfg.project_root / (rel + ".py")
            if not src_path.is_file():
                src_path = cfg.project_root / rel / "__init__.py"
            try:
                shown = str(src_path.relative_to(cfg.project_root)).replace("\\", "/") if src_path.is_file() else None
            except ValueError:
                shown = str(src_path) if src_path.is_file() else None
            items.append({"module": name, "file": shown})
        print(_json.dumps({
            "modules": items,
            "module_count": len(closure.modules),
            "file_count": len(closure.files),
            "unresolved": sorted(closure.unresolved),
            # **动态声明的第三方顶层包**（不进项目模块闭包 ✅，构建时强制收进载荷 ✅）
            "include_modules": list(getattr(cfg, "include_modules", None) or []),
        }, ensure_ascii=False, indent=2))
        return EXIT_OK
    print(f"模块 {len(closure.modules)} 个 / 文件 {len(closure.files)} 个")
    _include = list(getattr(cfg, "include_modules", None) or [])
    if _include:
        print("动态声明（include_modules）：" + ", ".join(_include))
    if closure.unresolved:
        print("未解析的本地导入：" + ", ".join(sorted(closure.unresolved)[:20]))
    # 这一层只统计**项目内**模块（标准库/第三方由打包阶段自动闭包，不在这个列表里）
    print("（仅统计项目内模块；标准库与第三方依赖由打包阶段收集）")
    for name in sorted(closure.modules):
        rel = name.replace(".", "/")
        src_path = cfg.project_root / (rel + ".py")
        if not src_path.is_file():
            src_path = cfg.project_root / rel / "__init__.py"
        suffix = ""
        if src_path.is_file():
            try:
                suffix = "  <- " + str(src_path.relative_to(cfg.project_root)).replace("\\", "/")
            except ValueError:
                suffix = "  <- " + str(src_path)
        print("  " + name + suffix)
    return EXIT_OK


def _ir_function_stats(mc, module_name: str) -> list:
    """**每个 AOT 函数的 IR 统计**（`crft explain --ir`）。

    读的是**优化之后**的 IR（`FunctionGen.body`），所以能看到：节点数、节点种类分布、
    名字绑定分布（local / cell / global / builtin / comp），以及优化遍是否命中
    （`ir_stats` 里的 propagated / validated）。
    """
    from .compiler import ir

    # 模块级函数 + **类方法**（方法不在 mc.functions 里，而在 mc.classes[*]["methods"]）
    pairs = [(gen.func_name, gen) for gen in getattr(mc, "functions", ()) or ()]
    for info in getattr(mc, "classes", ()) or ():
        if not isinstance(info, dict):
            continue
        class_name = info.get("name") or ""
        for entry in info.get("methods") or ():
            if isinstance(entry, (tuple, list)) and len(entry) == 2:
                method_name, gen = entry
                label = (class_name + "." + method_name) if class_name else str(method_name)
                pairs.append((label, gen))
    rows = []
    for label, gen in pairs:
        body = list(getattr(gen, "body", ()) or ())
        if not body:
            continue
        root = ir.node("module", body=body)
        walker = list(ir.walk(root))
        kinds: dict = {}
        bindings: dict = {}
        types: dict = {}
        int_loads = 0
        for node in walker:
            kinds[node.kind] = kinds.get(node.kind, 0) + 1
            if node.kind == "name":
                # 注意：别叫 label —— 外层那个 label 是**函数名**（踩过一次）
                binding = node.get("binding") or "unknown"
                bindings[binding] = bindings.get(binding, 0) + 1
                if node.get("int_safe"):
                    int_loads += 1
                ty = node.get("ty")
                if ty:
                    types[ty] = types.get(ty, 0) + 1
        rows.append({
            "module": module_name,
            "function": label,
            "nodes": max(0, len(walker) - 1),   # 去掉外面这层 module
            "kinds": dict(sorted(kinds.items(), key=lambda kv: -kv[1])[:6]),
            "bindings": dict(sorted(bindings.items())),
            # **标了 `int_safe` 的读**（整数流分析判定不装箱）
            "int_loads": int_loads,
            # **类型事实**（int / str / none / cls:名字）
            "types": dict(sorted(types.items())),
            "stats": dict(getattr(gen, "ir_stats", {}) or {}),
        })
    return rows


def _cmd_explain(args) -> int:
    """**解释 AOT 覆盖率** ✅ —— 每个函数为什么能/不能 AOT ✅（开发者工具 ✅）。

    用法 ✅：`crft explain [--config ...] [--module 名字] [--only fallback]`
    """
    from .compiler import driver
    from .packaging import deps

    config_path = Path(args.config).resolve() if args.config else find_config()
    cfg = load_config(config_path, {"entry": args.entry or None})
    _print_config_warnings(cfg)
    rel = cfg.entry_module.replace(".", "/")
    entry_file = None
    for candidate in (cfg.project_root / (rel + ".py"), cfg.project_root / rel / "__init__.py"):
        if candidate.is_file():
            entry_file = candidate
            break
    if entry_file is None:
        say(f"[crft] 找不到入口模块源码：{cfg.entry_module}（检查 crft.toml 的 entry 是否拼错；模块必须在项目根下，或先跑 crft deps 看依赖清单）", file=sys.stderr)
        return EXIT_USAGE
    closure = deps.collect(cfg.project_root, entry_file)
    import json as _json

    # **--json**：给 CI/工具用的结构化输出（人类可读的输出走 say，JSON 模式下静默）
    as_json = bool(getattr(args, "json", False))
    say = (lambda *a, **k: None) if as_json else print
    rows = []
    fallbacks = []
    module_fallbacks = []
    want_ir = bool(getattr(args, "ir", False))
    ir_rows = [] if want_ir else None

    totals = {"ok": 0, "fallback": 0}
    reasons: dict = {}
    shown = 0
    for module_name in sorted(closure.modules):
        if args.module and args.module not in module_name:
            continue
        source = closure.path_of(module_name) if hasattr(closure, "path_of") else None
        if source is None:
            for candidate in (
                cfg.project_root / (module_name.replace(".", "/") + ".py"),
                cfg.project_root / module_name.replace(".", "/") / "__init__.py",
            ):
                if candidate.is_file():
                    source = candidate
                    break
        if source is None:
            continue
        mc = driver.compile_module(Path(source), module_name)
        if not mc.module_ok:
            say(f"{module_name}  ✗ 模块级回退：{mc.module_reason}")
            totals["fallback"] += 1
            reasons[mc.module_reason] = reasons.get(mc.module_reason, 0) + 1
            # **模块级回退也要能在 JSON 里定位** ✅：旧口径只把模块名打给人看 ✅
            # -> CI 只看到 ratio=0 和一条 reason ✅，不知道是哪个模块 ✅。
            module_fallbacks.append({"module": module_name, "reason": mc.module_reason})
            rows.append({
                "module": module_name,
                "aot": 0,
                "fallback": 0,
                "module_ok": False,
                "module_reason": mc.module_reason,
            })
            continue
        if ir_rows is not None:
            ir_rows.extend(_ir_function_stats(mc, module_name))
        bad = [plan for plan in mc.plans if not plan.supported]
        rows.append({
            "module": module_name,
            "aot": len(mc.supported_names),
            "fallback": len(bad),
            "module_ok": True,
            "module_reason": None,
        })
        if not bad:
            say(f"{module_name}  ✅ {len(mc.supported_names)} 个函数全部 AOT")
            totals["ok"] += len(mc.supported_names)
            continue
        say(f"{module_name}  ✅ {len(mc.supported_names)} AOT / ⬜ {len(bad)} 回退")
        totals["ok"] += len(mc.supported_names)
        totals["fallback"] += len(bad)
        for plan in bad:
            reasons[plan.reason] = reasons.get(plan.reason, 0) + 1
            fallbacks.append({"module": module_name, "function": plan.name, "reason": plan.reason})
            if args.only != "fallback" or shown < args.limit:
                if shown < args.limit:
                    say(f"    ⬜ {plan.name}: {plan.reason}")
                    shown += 1
    say()
    total = totals["ok"] + totals["fallback"]
    ratio = (totals["ok"] / total) if total else 0.0
    say(f"合计：AOT {totals['ok']} / 回退 {totals['fallback']} = {ratio:.3f}")
    _design = _design_fallback_count(reasons)
    if _design:
        say("     其中生成器/async " + str(_design) + "（设计如此：语义正确、无加速），其它 " + str(max(0, totals["fallback"] - _design)))
    if reasons and args.only != "fallback":
        say()
        _top = max(1, int(getattr(args, "top", 10) or 10))
        say("== 回退原因 top " + str(_top) + " ==")
        for reason, count in sorted(reasons.items(), key=lambda item: -item[1])[:_top]:
            say(f"{count:5d}  {reason}")
        hints = _fallback_hints(reasons)
        if hints:
            say()
            say("== 怎么处理 ==")
            for hint in hints:
                say("  · " + hint)
    if ir_rows is not None and not as_json:
        say()
        say("== IR 统计（每函数）==")
        for row in ir_rows[: max(1, int(getattr(args, "limit", 200) or 200))]:
            binds = " ".join(k + "=" + str(v) for k, v in row["bindings"].items())
            hit = "，".join(k for k in ("propagated", "validated") if row["stats"].get(k))
            say("  " + row["module"] + "." + row["function"] + "  nodes=" + str(row["nodes"])
                + "  名字：" + (binds or "-")
                + (("  整数读=" + str(row["int_loads"])) if row["int_loads"] else "")
                + (("  类型=" + " ".join(k + ":" + str(v) for k, v in row["types"].items())) if row["types"] else "")
                + (("  [" + hit + "]") if hit else ""))
    if as_json:
        total_n = totals["ok"] + totals["fallback"]
        print(_json.dumps({
            "modules": rows,
            "fallbacks": fallbacks,
            "module_fallbacks": module_fallbacks,
            "aot": totals["ok"],
            "fallback": totals["fallback"],
            "ratio": (totals["ok"] / total_n) if total_n else 0.0,
            # **与 `report.json` 同名的别名**（#396）：构建报告里叫
            # `functions_aot` / `functions_fallback`，覆盖率视图原来叫 `aot` / `fallback` ——
            # 用户在同一份数据上换命令就要换字段名，容易踩坑。这里**同时给两套**（不改旧键，
            # 保持向后兼容），并在 `docs/` 里说明推荐用哪套。
            "functions_aot": totals["ok"],
            "functions_fallback": totals["fallback"],
            "reasons": [{"reason": r, "count": c} for r, c in sorted(reasons.items(), key=lambda kv: -kv[1])],
            # **构成拆分**（#421）：设计性回退（生成器/async）与其它的数量。
            "generator_fallbacks": _design_fallback_count(reasons),
            "other_fallbacks": max(0, totals["fallback"] - _design_fallback_count(reasons)),
            # **前 N 条**：CI 想直接拿"主要回退原因"时不用自己截断（全量仍在 reasons 里）。
            "top_reasons": [
                {"reason": r, "count": c}
                for r, c in sorted(reasons.items(), key=lambda kv: -kv[1])[:max(1, int(getattr(args, "top", 10) or 10))]
            ],
            # **`--ir`：每个 AOT 函数的 IR 统计**（只在这次编译里拿得到，不落盘）
            **({"ir": ir_rows} if ir_rows is not None else {}),
        }, ensure_ascii=False, indent=2))
    return EXIT_OK


# **回退原因 -> 可操作建议**：只说"为什么"不够，要告诉用户下一步做什么。
_FALLBACK_HINTS = (
    ("生成器", "生成器/async 目前走源码回退：语义完全正确，只是没有 AOT 加速；要加速请改写成返回列表的函数或普通循环"),
    # 不要再写一条 "yield"：生成器（yield）会同时命中两条，建议就重复了。
    ("yield from", "yield from 也属于生成器回退：语义正确、无加速"),
    ("async", "async/await 走源码回退：语义正确、无加速"),
    ("函数体过大", "单个函数生成的 C 太大（>120 KB）会自动回退：把大函数拆成几个小函数"),
    ("重名方法", "同一个类里出现了同名方法（常见于 @property + @x.setter）：整个类会回退；改成不同名字即可"),
    ("同名函数", "模块里有同名顶级函数（if/else 各定义一个）：按源码顺序回退；改成不同名字即可 AOT"),
    ("元类定义", "class M(type) 这类元类定义走源码回退（我们的 __new__ 与 tp_new 语义有差异）"),
    ("类定义带关键字", "class X(metaclass=...) 这类带关键字的类走源码回退"),
    ("嵌套定义", "嵌套 def 没有登记到编译表：把它提到模块级，或改用 lambda"),
    ("模块级", "一个模块级不支持语句会拖垮整个模块：看具体语句，能提进函数就提"),
)


# **设计性回退 vs 真缺口**（#421）：生成器 / async 是有意的（语义正确、只是没加速），
 # 把它们和其它回退混在一起看，会让"97% 覆盖率"读起来像"3% 是 bug"。
_DESIGN_REASON_KEYWORDS = ("生成器", "yield", "async")


def _design_fallback_count(reasons) -> int:
    """按**原因名字**统计"设计如此"的回退数（生成器 / async / yield from）。"""
    total = 0
    for reason, count in (reasons or {}).items():
        low = str(reason).lower()  # `YieldFrom` 也要算进来（大小写不敏感）
        if any(keyword in low for keyword in _DESIGN_REASON_KEYWORDS):
            total += int(count)
    return total


def _fallback_hints(reasons) -> list:
    """按实际出现的原因给出**去重后的建议**。"""
    out = []
    joined = " ".join(reasons)
    for keyword, hint in _FALLBACK_HINTS:
        if keyword in joined:
            out.append(hint)
    return out


def _pick_exe(cfg, explicit: str):
    if explicit:
        path = Path(explicit).resolve()
        if path.is_file():
            return path
        # **onedir 目录** ✅：用户/CI 自然会把整个产物目录丢给 --exe ✅ ——
        # 以前直接报“产物不存在” ✅（目录明明在 ✅）。
        if path.is_dir():
            exes = sorted(p for p in path.glob("*.exe") if p.is_file())
            if len(exes) == 1:
                print("[crft] 提示：--exe 给的是目录，自动选里面的 " + exes[0].name, file=sys.stderr)
                return exes[0]
            if not exes:
                print("[crft] 目录里没有 .exe：" + str(path), file=sys.stderr)
            else:
                print("[crft] 目录里有多个 .exe，请直接指定其中一个："
                      + ", ".join(p.name for p in exes[:10]), file=sys.stderr)
        return None
    if cfg is None:
        return None
    out = cfg.out_dir
    if not out.is_dir():
        return None
    # **先按配置里的 name/version 精确找** ✅：build/public 里可能还躺着改名/改版本前的旧产物 ✅，
    # 按 mtime 取"最新"会验错对象 ✅（实测 name 带 ../ 时构建写到别处、verify 却验了旧产物 PASS ✅）。
    exact = (
        out / (cfg.name + "_" + cfg.version + ".exe"),
        out / (cfg.name + "_" + cfg.version) / (cfg.name + ".exe"),  # onedir 布局
    )
    for candidate in exact:
        if candidate.is_file():
            return candidate
    candidates = sorted(out.glob("*.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        print("[crft] 提示：没找到 " + cfg.name + "_" + cfg.version + ".exe，"
              "改用 build/public 里最新的产物：" + str(candidates[0]), file=sys.stderr)
        return candidates[0]
    # **onedir 布局**：build/public/<名字>_<版本>/<名字>.exe
    # （只出 onedir 的项目以前会被报"找不到产物"，明明刚构建过）
    nested = sorted(out.glob("*/*.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
    return nested[0] if nested else None


def _payload_target(args):
    """确定载荷 zip 的路径 ✅：`--payload` 显式给 ✅ / 产物 exe ✅ / onedir 的 payload.zip ✅。"""
    given = getattr(args, "payload", "") or ""
    if given:
        p = Path(given).resolve()
        return p if p.is_file() else None
    exe_arg = getattr(args, "exe", "") or ""
    if exe_arg:
        p = Path(exe_arg).resolve()
        if p.is_file():
            return p
        if p.is_dir():
            inner = p / "payload.zip"
            return inner if inner.is_file() else None
        return None
    config_path = Path(args.config).resolve() if getattr(args, "config", "") else find_config()
    if config_path is None:
        return None
    try:
        cfg = load_config(config_path)
    except ConfigError:
        return None
    public = cfg.out_dir
    if not public.is_dir():
        return None
    candidates = sorted(public.glob("*.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        return candidates[0]
    onedirs = [p for p in public.iterdir() if p.is_dir() and (p / "payload.zip").is_file()]
    onedirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    if onedirs:
        return onedirs[0] / "payload.zip"
    return None


def _payload_category(name: str) -> str:
    if name.startswith("native/"):
        return "原生依赖"
    lower = name.lower()
    if lower.endswith((".dll", ".pyd", ".so")):
        return "原生依赖"
    if lower.endswith(".pyc") or lower.endswith(".py"):
        return "代码"
    if lower.endswith((".json", ".marshal", ".txt")) or "/" not in name:
        return "清单/元数据"
    return "数据"


def _cmd_payload(args) -> int:
    """**载荷体积解读** ✅：读已打好的载荷 ✅，按条目列体积 ✅（找 exe 变大的元凶 ✅）。"""
    import zipfile as _zipfile

    path = _payload_target(args)
    if path is None:
        print("[crft] 找不到载荷：先 crft build，或用 --payload <zip/exe> / --exe <产物> 指定",
              file=sys.stderr)
        return EXIT_RUNTIME_FAIL
    try:
        zf = _zipfile.ZipFile(path)
    except (OSError, _zipfile.BadZipFile) as exc:
        print("[crft] 打不开载荷：" + type(exc).__name__ + "：" + str(exc), file=sys.stderr)
        return EXIT_RUNTIME_FAIL
    top_n = max(1, int(getattr(args, "top", 15) or 15))
    entries = []
    by_category = {}
    by_top = {}
    total_c = total_u = 0
    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            comp = int(getattr(info, "compress_size", 0) or 0)
            raw = int(getattr(info, "file_size", 0) or 0)
            total_c += comp
            total_u += raw
            entries.append({"name": name, "compressed": comp, "uncompressed": raw})
            cat = _payload_category(name)
            slot = by_category.setdefault(cat, {"entries": 0, "compressed": 0, "uncompressed": 0})
            slot["entries"] += 1
            slot["compressed"] += comp
            slot["uncompressed"] += raw
            head = name.split("/", 1)[0]
            top = by_top.setdefault(head, {"entries": 0, "compressed": 0})
            top["entries"] += 1
            top["compressed"] += comp
    entries.sort(key=lambda item: item["compressed"], reverse=True)
    biggest = sorted(by_top.items(), key=lambda kv: kv[1]["compressed"], reverse=True)[:top_n]
    data = {
        "payload": str(path),
        "entry_count": len(entries),
        "total_compressed": total_c,
        "total_uncompressed": total_u,
        "by_category": by_category,
        "by_top": [{"name": k, **v} for k, v in biggest],
        "top_entries": entries[:top_n],
    }
    if getattr(args, "json", False):
        import json as _json

        print(_json.dumps(data, ensure_ascii=False, indent=2))
        return EXIT_OK

    def _human(n: int) -> str:
        from .build.pipeline import _human_bytes

        return _human_bytes(int(n))

    print("[crft] 载荷：" + str(path))
    print("  条目 " + str(len(entries)) + "  压缩后 " + _human(total_c) + "  解压后 " + _human(total_u)
          + "  压缩率 " + ("%.1f%%" % (100.0 * total_c / total_u) if total_u else "-"))
    print("  按类别：")
    for cat, slot in sorted(by_category.items(), key=lambda kv: kv[1]["compressed"], reverse=True):
        print("    %-8s %5d 条  %10s" % (cat, slot["entries"], _human(slot["compressed"])))
    print("  最大的顶层目录：")
    for name, slot in biggest:
        print("    %-24s %5d 条  %10s" % (name, slot["entries"], _human(slot["compressed"])))
    print("  最大的条目：")
    for item in entries[:top_n]:
        print("    %10s  %s" % (_human(item["compressed"]), item["name"]))
    return EXIT_OK


def _cmd_verify(args) -> int:
    from .packaging import verify

    # **`--exe` 是“验一个已经打好的产物”** ✅：发行/CI 机器上不必有 crft.toml ✅。
    # 以前无条件 `load_config` ✅ -> 拿着 exe 也被“找不到 crft.toml”挡住 ✅。
    config_path = Path(args.config).resolve() if args.config else find_config()
    cfg = load_config(config_path) if config_path is not None else None
    if cfg is not None:
        _print_config_warnings(cfg)
    if cfg is None and not args.exe:
        print("[crft] 没有 crft.toml（用 --config 指定），也没给 --exe <产物路径>；"
              "只验一个现成产物时用 --exe 就够了", file=sys.stderr)
        return EXIT_USAGE
    exe = _pick_exe(cfg, args.exe)
    if exe is None:
        if args.exe:
            given = Path(args.exe).resolve()
            if given.is_dir():
                print("[crft] 无法从目录确定产物（见上方提示）：" + str(given), file=sys.stderr)
            else:
                print("[crft] 指定的产物不存在：" + str(given), file=sys.stderr)
        else:
            print("[crft] 找不到产物（先跑 crft build）", file=sys.stderr)
        return EXIT_RUNTIME_FAIL
    if not getattr(args, "json", False):
        print(f"[crft] 验证：{exe}")
    # **平台接口** ✅（M6 ✅ —— 零落盘/无句柄启动都由平台实现 ✅）
    plat = platforms.current()
    ok = True
    # **`--json`** ✅：逐项结果结构化输出 ✅（CI 里不用解析人读行 ✅）。
    json_mode = bool(getattr(args, "json", False))
    checks = {}

    def say(text: str) -> None:
        if not json_mode:
            print(text)

    if args.zero_disk:
        result = plat.zero_disk_check(exe)
        checks["zero_disk"] = {
            "ok": bool(result["ok"]),
            "zero_disk": bool(result["zero_disk"]),
            "exit_code": result["exit_code"],
            "runtime_files": list(result["runtime_files"])[:50],
            "runtime_file_count": len(result["runtime_files"]),
        }
        say("[crft] 零落盘复检：" + ("PASS" if result["zero_disk"] else "FAIL"))
        if result["runtime_files"]:
            say("  运行期新增文件：" + ", ".join(result["runtime_files"][:10]))
        if result["exit_code"] != 0:
            say("  退出码 " + str(result["exit_code"]))
        ok = ok and result["ok"]
    if args.no_console:
        result = plat.no_console_check(exe)
        checks["no_console"] = {"ok": bool(result["ok"]), "exit_code": result["exit_code"]}
        say(
            "[crft] 无标准句柄启动："
            + ("PASS" if result["ok"] else "FAIL")
            + "（退出码 " + str(result["exit_code"]) + "）"
        )
        ok = ok and result["ok"]
    if not args.zero_disk and not args.no_console:
        # **默认只验"冒烟入口"**（运行时/载荷能起来）；
        # `--entry` 则跑**应用真实入口** —— 此时退出码非 0 即失败（能抓到业务级启动错误）。
        entry_mode = bool(getattr(args, "entry", False))
        if entry_mode:
            env = plat.sanitized_env({})
            say("[crft] 运行模式：应用真实入口（--entry）")
        else:
            env = plat.sanitized_env({"CRFT_ENTRY": "crft_smoke:run"})
        proc = subprocess.Popen(
            [str(exe)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            out, err = proc.communicate(timeout=VERIFY_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            proc.kill()
            print(f"[crft] 产物超时（>{VERIFY_TIMEOUT_SEC}s）", file=sys.stderr)
            return EXIT_RUNTIME_FAIL
        stdout = out.decode("utf-8", "replace").strip()
        stderr = err.decode("utf-8", "replace").strip()
        ok = proc.returncode == 0
        checks["run"] = {
            "ok": bool(ok),
            "mode": "entry" if entry_mode else "smoke",
            "exit_code": proc.returncode,
            "stdout_first_line": (stdout.splitlines()[0][:200] if stdout else ""),
            "stdout_tail": stdout.splitlines()[-30:],
            "stderr_tail": stderr.splitlines()[-30:],
        }
        if ok:
            # 成功只回显**首行**：冒烟输出可能很长，不需要全量刷屏
            if stdout:
                say("  stdout: " + stdout.splitlines()[0][:200])
        else:
            # 失败时给出**尾部**（最多 30 行）+ 排查提示：这才是用户真正需要的
            say("  --- 产物输出（末尾 30 行）---")
            for line in (stdout or "").splitlines()[-30:]:
                say("  | " + line)
            for line in (stderr or "").splitlines()[-30:]:
                say("  ! " + line)
            say("  排查：设 CRFT_DEBUG=1 重跑可看完整日志；GUI 形态失败还会在产物目录写错误日志")
        say("[crft] 产物运行：" + ("PASS" if ok else "FAIL") + "（退出码 " + str(proc.returncode) + "）")
        # **别让默认冒烟被当成“应用已验证”** ✅：默认只起运行时/载荷 ✅，业务入口要 --entry ✅。
        if ok and not entry_mode:
            say("  提示：默认只跑启动冒烟（内置 crft_smoke）；要跑应用真实入口加 --entry")
    if json_mode:
        import json as _json

        print(_json.dumps({
            "ok": bool(ok),
            "exe": str(exe),
            "checks": checks,
        }, ensure_ascii=False, indent=2))
    return EXIT_OK if ok else EXIT_RUNTIME_FAIL


def _cmd_init(args) -> int:
    """脚手架 ✅ —— 生成一个最小可用的 crft 项目 ✅。"""
    from .scaffold import scaffold

    target = Path(args.directory).resolve()
    created, skipped = scaffold(target, args.name, args.package, force=getattr(args, "force", False))
    print("[crft] 已生成：" + str(target))
    for path in created:
        print("  " + str(path.relative_to(target)))
    if skipped:
        # 默认不覆盖已存在的文件：静默重写会冲掉用户改过的配置（实测踩过）
        print("[crft] 已存在，未覆盖（要覆盖请加 --force）：")
        for path in skipped:
            print("  " + str(path.relative_to(target)))
    print("下一步：cd " + str(target) + "  然后 python -m crft build")
    return EXIT_OK


def _print_toolchain() -> None:
    """打印工具链（报问题时贴这几行）。没装 VC 工具链也不该抛异常。"""
    import platform as _plat
    import sys as _sys

    print("")
    print("工具链  ：")
    print("  Python  ：" + _sys.version.split()[0] + "（" + _sys.executable + "）")
    print("  平台    ：" + _plat.platform())
    try:
        from .packaging.stubbuild import find_vcvars

        print("  MSVC    ：" + str(find_vcvars()))
    except Exception as exc:  # 没装 VC 工具链时也要能把其余信息打出来
        print("  MSVC    ：未找到（" + type(exc).__name__ + "）—— 构建 .pyd 需要 VS 生成工具")


def _cmd_doctor(args) -> int:
    """**环境体检**：把"能不能构建"拆成几条可判定项逐条检查。

    与 `info`（只报告）不同：这里会**实际判定**，任何一条不过就返回非零。
    """
    import sysconfig
    import tempfile

    checks = []
    advisories = []

    def check(name, ok, detail=""):
        checks.append((name, bool(ok), detail))

    # 1) Python 版本（本工具要求 3.12+，实测按 3.14 开发）
    check("Python 3.12+", sys.version_info >= (3, 12), sys.version.split()[0])

    # 2) Python 头文件（编译 .pyd 需要 Python.h）
    include = sysconfig.get_paths().get("include", "")
    header = Path(include) / "Python.h" if include else None
    check("Python 头文件", header is not None and header.is_file(), str(include))

    # 3) MSVC（通过 vswhere 定位 vcvars64.bat）
    try:
        from .packaging.stubbuild import find_vcvars

        vcvars = find_vcvars()
        check("MSVC 生成工具", True, str(vcvars))
    except Exception as exc:
        check("MSVC 生成工具", False, type(exc).__name__ + "；装 VS Build Tools（C++ 工作负载）")

    # 3.5) **rc.exe**（#471）：构建总是要编 .rc（清单 + 版本资源），
    # 少了它只会在 cmd 里冒一句「rc 不是内部或外部命令」。
    try:
        from .packaging.stubbuild import find_rc_exe

        check("Resource Compiler (rc.exe)", True, find_rc_exe())
    except Exception as exc:
        check("Resource Compiler (rc.exe)", False, str(exc)[:160])
    # 4) stub 源码齐不齐（打包要用）
    stub_dir = Path(__file__).resolve().parent / "stub"
    need = ["stub.c"]
    missing = [n for n in need if not (stub_dir / n).is_file()]
    check("stub 源码", not missing, ", ".join(missing) or str(stub_dir))

    # 4.5) **stub 真能编出来** ✅ —— 只报"vcvars 找得到"没用 ✅：
    # 实际最常见的环境故障是 cl/MASM 编不动我们的 C（缺 SDK 组件 / 版本不对 ✅）。
    # 这一步在临时目录真跑一次完整编译+链接（约 1 s ✅），失败原因照原样带出来 ✅。
    if not missing:
        try:
            from .packaging.stubbuild import build_stub

            # **缓存放 TEMP** ✅：stub 自带增量（源码 + 工具链指纹 ✅）——
            # 第一次 ~8 s ✅，之后基本秒过 ✅；VS 升级/源码改动会自动重编 ✅（正是要验的 ✅）。
            # 但缓存目录是**跨进程共享**的 ✅：门禁 4 路并行跑 doctor 时会同时写同一个目录 ✅
            # -> cl 的 .obj/.exe 互踩 ✅（实测：`stub 可编译 -> 命令失败（退出码 1）` ✅）。
            # 用阻塞式文件锁串行化；缓存仍然复用 ✅（不是每次重编 ✅）。
            _stub_dir = Path(tempfile.gettempdir()) / "crft_doctor_stub"
            _stub_dir.mkdir(parents=True, exist_ok=True)
            with _build_lock(_stub_dir / ".build.lock"):
                _stub_exe = build_stub(_stub_dir, console=True)
            check("stub 可编译", _stub_exe.is_file() and _stub_exe.stat().st_size > 0,
                  _stub_exe.name + " " + str(_stub_exe.stat().st_size) + " 字节（缓存 " + str(_stub_dir) + "）")
        except BaseException as exc:  # noqa: BLE001 - 体检项不能把 doctor 本身打断
            if isinstance(exc, KeyboardInterrupt):
                raise
            _detail = str(exc).strip().splitlines()
            check("stub 可编译", False,
                  type(exc).__name__ + "：" + (_detail[0][:300] if _detail else ""))

    # 5) 临时目录可写（编译与打包都要写临时文件）
    try:
        with tempfile.NamedTemporaryFile(prefix="crft_doctor_", delete=True) as fh:
            fh.write(b"ok")
            fh.flush()
        check("临时目录可写", True, tempfile.gettempdir())
    except OSError as exc:
        check("临时目录可写", False, str(exc))

    # 5.5) site-packages（第三方依赖的来源；构建缺它会直接失败）
    try:
        from .build.pipeline import _site_packages

        site_roots = list(_site_packages() or ())
        check(
            "site-packages",
            bool(site_roots),
            str(len(site_roots)) + " 个根" if site_roots else "系统/用户 site 都不存在；设 CRFT_SITE_PACKAGES",
        )
    except Exception as exc:  # noqa: BLE001 - 体检项失败不影响其它项
        site_roots = []
        check("site-packages", False, type(exc).__name__ + "：" + str(exc))

    # 6) 项目体检（找到 crft.toml 时）：entry 源码/属性、include_files、目录可写、严格 AOT 后端
    config_path = Path(args.config).resolve() if getattr(args, "config", "") else find_config()
    if config_path is not None:
        try:
            cfg = load_config(config_path)
        except ConfigError as exc:
            check("项目配置", False, str(exc))
        else:
            check("项目配置", True, str(config_path))
            rel = cfg.entry_module.replace(".", "/")
            src = None
            for cand in (cfg.project_root / (rel + ".py"), cfg.project_root / rel / "__init__.py"):
                if cand.is_file():
                    src = cand
                    break
            check("入口源码", src is not None, cfg.entry_module if src is None else str(src))
            if src is not None:
                try:
                    from .build.pipeline import _validate_entry_attr

                    _validate_entry_attr(cfg, src)
                    check("入口属性", True, cfg.entry_attr)
                except SystemExit as exc:
                    check("入口属性", False, str(exc).splitlines()[0] if str(exc) else "入口属性缺失")
            patterns = list(getattr(cfg, "include_files", None) or ())
            if patterns:
                unmatched = []
                for pattern in patterns:
                    try:
                        if not any(cfg.project_root.glob(str(pattern))):
                            unmatched.append(str(pattern))
                    except (OSError, ValueError):
                        unmatched.append(str(pattern))
                # **只提醒不判失败** ✅：构建对空模式只警告 ✅（可选依赖/生成文件场景合法 ✅）。
                if unmatched:
                    advisories.append(("数据文件模式没匹配到文件", ", ".join(unmatched)))
                else:
                    check("数据文件模式", True, str(len(patterns)) + " 个模式能匹配")
            probe = cfg.project_root / ".crft-doctor-probe"
            try:
                probe.write_bytes(b"")
                probe.unlink(missing_ok=True)
                check("项目目录可写", True, str(cfg.project_root))
            except OSError as exc:
                check("项目目录可写", False, str(exc))
            declared = list(getattr(cfg, "include_modules", None) or ())
            if declared:
                missing_mods = []
                for top in declared:
                    found = False
                    for root in site_roots:
                        if (root / top / "__init__.py").is_file() or (root / (top + ".py")).is_file():
                            found = True
                            break
                    if not found:
                        missing_mods.append(str(top))
                check("include_modules", not missing_mods,
                      ", ".join(missing_mods) if missing_mods else str(len(declared)) + " 个模块能找到")
            if cfg.strict_aot and cfg.backend != "aot":
                check("严格 AOT 后端", False, "strict_aot 需要 [compiler] backend = \"aot\"（pyc 后端不会 AOT 编译）")

    # **共享缓存体积** ✅：`--clean` 只清工程缓存 ✅，这三个是**用户级**的 ✅ ——
    # 磁盘紧张的用户得看得到它们在哪、多大 ✅（不然只会在系统盘莫名少掉几十 MB ✅）。
    _cache_rows = []
    try:
        from .packaging import caches as _caches

        _cache_rows = _caches.report()
    except Exception:  # noqa: BLE001 - 体检项不能把 doctor 自身打断
        _cache_rows = []

    bad = [name for name, ok, _ in checks if not ok]
    # **`--json`** ✅：CI 里直接判 `ok` ✅（人读输出保持原样 ✅）。
    if getattr(args, "json", False):
        import json as _json

        print(_json.dumps({
            "ok": not bad,
            "checks": [{"name": n, "ok": bool(ok), "detail": d} for n, ok, d in checks],
            "advisories": [{"name": n, "detail": d} for n, d in advisories],
            "failed": bad,
            "toolchain": _toolchain_data(),
            "caches": [
                {"name": name, "path": str(path), "bytes": size}
                for name, path, size in _cache_rows
            ],
        }, ensure_ascii=False, indent=2))
        return EXIT_OK if not bad else EXIT_BUILD_FAIL
    for name, ok, detail in checks:
        mark = "✅" if ok else "❌"
        print("  " + mark + " " + name + (("  " + detail) if detail else ""))
    for name, detail in advisories:
        print("  ⚠️" + " " + name + (("  " + detail) if detail else ""))
    if _cache_rows:
        from .packaging.caches import human_size as _human

        print("  共享缓存（跨工程复用；`--clean` 不清这些）：")
        for name, path, size in _cache_rows:
            print("    · " + name + "  " + _human(size) + "  " + str(path))
    print()
    if bad:
        print("[crft] 体检未通过：" + ", ".join(bad))
        print("  构建 .pyd 需要 Python 头文件 + MSVC；纯 pyc 打包只需要 Python 本身。")
        return EXIT_BUILD_FAIL
    print("[crft] 体检通过：可以构建。")
    return EXIT_OK


def _cache_key(name: str) -> str:
    """缓存的中文显示名 -> 机器标识（与 `cache clear --name` 取值一致）。"""
    return {"标准库": "stdlib", "压缩": "compress", "stub": "stub"}.get(name, name)

def _cmd_cache(args) -> int:
    """**共享缓存的管理入口** —— 看体积 / 清掉。

    为什么需要：这三处缓存是**用户级**的（跨工程复用），`crft build --clean` 不清它们；
    磁盘紧张时要有一个明确、可控的出口，而不是让人去翻 `%LOCALAPPDATA%`。
    """
    import json as _json
    import shutil as _shutil

    from .packaging import caches as _caches

    as_json = bool(getattr(args, "json", False))
    action = getattr(args, "cache_action", "list")
    chosen = getattr(args, "name", None) or "all"
    rows = _caches.report()
    if action == "list":
        if as_json:
            print(_json.dumps({
                # **`key` 是给机器用的稳定标识**（#439）：`name` 是中文显示名，
                # CI 里按 `name` 过滤既别扭也容易随文案变；`key` 与 `--name` 取值一致。
                "caches": [
                    {
                        "key": _cache_key(name),
                        "name": name,
                        "path": str(path),
                        "bytes": size,
                    }
                    for name, path, size in rows
                ],
                "total_bytes": sum(size for _n, _p, size in rows),
            }, ensure_ascii=False, indent=2))
            return EXIT_OK
        print("[crft] 共享缓存（跨工程复用；`crft build --clean` 不清这些）：")
        for name, path, size in rows:
            print("  · " + name.ljust(4) + _caches.human_size(size).rjust(9) + "  " + str(path))
        print("  合计 " + _caches.human_size(sum(size for _n, _p, size in rows)))
        print("  清理：crft cache clear [--name stdlib|compress|stub|all]")
        return EXIT_OK

    # **clear** ✅：只删点名的那几个目录 ✅（默认 all ✅）。
    known = {"stdlib": "标准库", "compress": "压缩", "stub": "stub"}
    if chosen != "all" and chosen not in known:
        print("[crft] --name 只能是 stdlib / compress / stub / all", file=sys.stderr)
        return EXIT_USAGE
    freed = 0
    cleared = []
    for name, path, size in rows:
        if chosen != "all" and known.get(chosen) != name:
            continue
        try:
            if path.is_dir():
                _shutil.rmtree(path, ignore_errors=True)
            cleared.append({"name": name, "path": str(path), "freed_bytes": size})
            freed += size
        except OSError as exc:  # noqa: BLE001 - 删不掉就当没清，别炸
            cleared.append({"name": name, "path": str(path), "freed_bytes": 0, "error": str(exc)[:200]})
    if as_json:
        print(_json.dumps({"cleared": cleared, "freed_bytes": freed}, ensure_ascii=False, indent=2))
        return EXIT_OK
    for item in cleared:
        print("  · 已清理 " + item["name"] + "（释放 " + _caches.human_size(item["freed_bytes"]) + "）  " + item["path"])
    print("[crft] 已释放 " + _caches.human_size(freed) + "（下次构建会按需重建）")
    return EXIT_OK

def _toolchain_data() -> dict:
    """工具链信息 ✅（`info --json` 用 ✅ —— `_print_toolchain` 的机器可读版 ✅）。"""
    import platform as _plat
    import sys as _sys

    data = {
        "python": _sys.version.split()[0],
        "executable": _sys.executable,
        "platform": _plat.platform(),
        "msvc": None,
    }
    try:
        from .packaging.stubbuild import find_vcvars

        data["msvc"] = str(find_vcvars())
    except Exception as exc:  # noqa: BLE001 - 没装 VC 也要能输出其余字段
        data["msvc_error"] = type(exc).__name__
    return data


def _info_data(cfg) -> dict:
    """`info` 的结构化数据 ✅（JSON 输出 ✅ + 人读输出共享同一份来源 ✅）。"""
    import json as _json

    from .build.pipeline import _site_packages
    from .packaging import defaults

    policy = defaults.apply_policy(cfg.policy)
    report_path = cfg.project_root / "build" / "crft" / "report.json"
    last_build = None
    if report_path.is_file():
        try:
            rep = _json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rep = None
        if isinstance(rep, dict):
            cov = (rep.get("aot") or {}).get("coverage") or {}
            last_build = {
                "report": str(report_path),
                "artifacts": [
                    {"path": str(item.get("path", "")), "bytes": int(item.get("bytes") or 0)}
                    for item in (rep.get("artifacts") or [])
                ],
                "targets": [str(p) for p in (rep.get("targets") or [])],
                "aot": {
                    "functions_total": cov.get("functions_total"),
                    "functions_aot": cov.get("functions_aot"),
                    "functions_fallback": cov.get("functions_fallback"),
                    "ratio": cov.get("ratio"),
                },
                "missing_tops": [str(x) for x in (rep.get("missing_tops") or [])],
                "empty_include_patterns": [str(x) for x in (rep.get("empty_include_patterns") or [])],
            }
    return {
        "config": str(cfg.path),
        "project_root": str(cfg.project_root),
        "product": {"name": cfg.name, "version": cfg.version},
        "entry": cfg.entry,
        "targets": list(cfg.targets),
        "backend": cfg.backend,
        "probe": cfg.probe,
        "console": bool(cfg.console),
        # **会编进 exe 的开关**（#484/#485）：光看产物反推不出来，`info` 要能直接回答。
        "uac": str(getattr(cfg, "uac", "asInvoker") or "asInvoker"),
        "icon": str(getattr(cfg, "icon", "") or ""),
        "jobs": int(getattr(cfg, "jobs", 0) or 0),
        "ext_scope": str(getattr(cfg, "ext_scope", "all")),
        "stdlib_scope": str(getattr(cfg, "stdlib_scope", "all")),
        "strict_aot": bool(getattr(cfg, "strict_aot", False)),
        "policy": {
            "exclude_modules": list(policy["exclude_modules"]),
            "exclude_packages": list(policy["exclude_packages"]),
            "native_in_package": list(policy["native_in_package"]),
            "project_tops": list(policy["project_tops"]),
        },
        "include_modules": list(getattr(cfg, "include_modules", None) or []),
        "include_files": list(getattr(cfg, "include_files", None) or []),
        "site_roots": [str(p) for p in _site_packages()],
        "warnings": list(getattr(cfg, "warnings", None) or []),
        "last_build": last_build,
        "toolchain": _toolchain_data(),
    }


def _cmd_info(args) -> int:
    """显示**生效的**配置 ✅（合并后的 ✅ + 裁剪表 ✅）。"""
    from .packaging import defaults

    config_path = Path(args.config).resolve() if args.config else find_config()
    if config_path is None:
        # **面向用户的文案不带内部记号** —— `✅` 是我们写文档/注释的标记，
        # 出现在 CLI 提示里像"没写完"。
        print("[crft] 当前目录及上级都没有 crft.toml；用 --config <路径> 指定，或先 crft init")
        # **没有配置也要能把环境报出来**（报问题时未必在项目目录里）
        _print_toolchain()
        return EXIT_USAGE
    cfg = load_config(config_path)
    # **`--json`** ✅：给人看的告警走 stderr ✅，stdout 只留一份可解析的 JSON ✅。
    if getattr(args, "json", False):
        import json as _json

        # 告警本来就写 stderr ✅ -> stdout 只有 JSON ✅
        _print_config_warnings(cfg)
        print(_json.dumps(_info_data(cfg), ensure_ascii=False, indent=2))
        return EXIT_OK
    _print_config_warnings(cfg)
    print("配置文件：" + str(cfg.path))
    print("项目根  ：" + str(cfg.project_root))
    print("产品    ：" + cfg.name + " " + cfg.version)
    print("入口    ：" + cfg.entry)
    print("目标    ：" + ", ".join(cfg.targets))
    print("后端    ：" + cfg.backend + "（探针 " + cfg.probe + "）")
    print("控制台  ：" + ("保留" if cfg.console else "无"))
    print("并发压缩：" + ("自动" if not getattr(cfg, "jobs", 0) else str(cfg.jobs) + " 路"))
    # **会编进 exe 的开关**（#486）：控制台之外还有 UAC 与图标，`info` 要能直接回答。
    _uac_text = {"asInvoker": "普通权限（asInvoker）", "requireAdministrator": "需要提权（requireAdministrator）",
                  "highestAvailable": "能提就提（highestAvailable）"}
    _uac_value = str(getattr(cfg, "uac", "asInvoker") or "asInvoker")
    print("UAC     ：" + _uac_text.get(_uac_value, _uac_value))
    _icon_value = str(getattr(cfg, "icon", "") or "")
    print("图标    ：" + (_icon_value if _icon_value else "（默认图标）"))
    policy = defaults.apply_policy(cfg.policy)
    print("裁剪模块：" + (", ".join(policy["exclude_modules"]) or "（无）"))
    print("裁剪包  ：" + (", ".join(policy["exclude_packages"]) or "（无）"))
    print("进包原生：" + ", ".join(policy["native_in_package"]))
    print("动态声明：" + (", ".join(getattr(cfg, "include_modules", None) or []) or "（无）"))
    print("数据文件：" + (", ".join(getattr(cfg, "include_files", None) or []) or "（无）"))
    # **第三方包从哪里找** ✅：漏包时最常问的就是这个 ✅（用户 site + 系统 site + CRFT_SITE_PACKAGES）✅。
    from .build.pipeline import _site_packages

    print("site 根：")
    for _root in _site_packages():
        print("  - " + str(_root))
    print("项目顶层：" + (", ".join(policy["project_tops"]) or "（未声明）"))
    # **上次构建摘要** ✅：报“为什么产物不对/为什么缺模块”时先把上一轮结果摆出来 ✅。
    _report_path = cfg.project_root / "build" / "crft" / "report.json"
    from .build.pipeline import _human_bytes

    print("上次构建：")
    if not _report_path.is_file():
        print("  （还没有构建；crft build 之后这里会显示产物/覆盖率/缺失模块）")
    else:
        import json as _json

        try:
            _rep = _json.loads(_report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            print("  report.json 读不了（可忽略；重新构建会覆盖）")
        else:
            for _item in _rep.get("artifacts") or []:
                print("  产物：" + str(_item.get("path", "")) + "  "
                      + _human_bytes(int(_item.get("bytes") or 0)))
            if not _rep.get("artifacts"):
                for _path in _rep.get("targets") or []:
                    print("  产物：" + str(_path))
            _cov = (_rep.get("aot") or {}).get("coverage") or {}
            if _cov.get("functions_total"):
                print("  函数：AOT " + str(_cov.get("functions_aot")) + " / 回退 "
                      + str(_cov.get("functions_fallback")) + " = %.3f" % float(_cov.get("ratio") or 0))
            _miss = _rep.get("missing_tops") or []
            if _miss:
                print("  缺失第三方模块：" + ", ".join(str(x) for x in _miss[:8]))
            _empty = _rep.get("empty_include_patterns") or []
            if _empty:
                print("  空 include_files 模式：" + ", ".join(str(x) for x in _empty[:8]))
            print("  report：" + str(_report_path))
    _print_toolchain()
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    _reconfigure_streams()
    parser = argparse.ArgumentParser(prog="crft", description="自研 Python 打包工具")
    parser.add_argument("--version", action="version", version="crft " + __version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_build = sub.add_parser("build", help="构建产物")
    p_build.add_argument("--config", default="", help="crft.toml 路径（默认向上查找）")
    p_build.add_argument("--target", action="append", choices=["onefile", "onedir"], help="构建目标（可重复）")
    p_build.add_argument("--entry", default="", help="入口 module:attr")
    p_build.add_argument("--console", action="store_true", help="保留控制台窗口（默认 GUI 子系统）")
    p_build.add_argument("--no-console", action="store_true", help="强制无控制台")
    p_build.add_argument("--icon", default="", help="exe 图标（.ico）")
    p_build.add_argument("--backend", choices=["pyc", "aot"], help="编译后端")
    p_build.add_argument("--probe", choices=["on", "off", "strict"], help="差分探针模式")
    p_build.add_argument("--quiet", action="store_true", help="只打印警告/错误与最终摘要")
    p_build.add_argument("--compile-only", action="store_true",
                        help="只做 AOT 编译与覆盖率判定（含严格模式），不打包")
    p_build.add_argument("--stdlib-scope", choices=["all", "closure"], default=None,
                        help="标准库收录口径：all（默认）收全部；closure 只收静态 import 能走到的（更小，动态 import 需 include_modules）")
    p_build.add_argument("--ext-scope", choices=["all", "closure"], default=None,
                        help="标准库 C 扩展收录口径：all（默认）收全部；closure 只收模块闭包里出现过的（更小）")
    p_build.add_argument("--json", action="store_true",
                        help="机器可读构建结果（stdout 只有一份 JSON；警告仍走 stderr）")
    p_build.add_argument("--clean", action="store_true",
                        help="先清空构建缓存（build/crft）再构建；产物目录不动")
    p_build.add_argument("--jobs", type=int, default=None, metavar="N",
                         help="并发压缩路数（0 = 自动；1 = 串行；也可用 CRFT_JOBS 环境变量）")
    # **白名单**：与 --strict-aot 成对放在同一个 parser 上（p_build）——
    # 上一轮就是因为把 --strict-aot 挪到了顶层 parser 才一直报 expected one argument。
    p_build.add_argument(
        "--strict-aot-allow",
        action="append",
        default=[],
        metavar="关键字",
        help="严格模式白名单：回退原因含该关键字时不算失败（可重复）",
    )
    p_build.add_argument(
        "--strict-aot",
        action="store_true",
        help="AOT 严格模式：任何函数/模块回退都让构建失败（CI 用）",
    )
    p_build.add_argument(
        "--include-module",
        action="append",
        default=[],
        metavar="顶层模块",
        help="把动态导入的第三方顶层包装进载荷（可重复；等价于 [payload] include_modules）",
    )
    p_build.add_argument(
        "--include-file",
        action="append",
        default=[],
        metavar="通配符",
        help="把项目数据文件收进载荷（相对项目根的 glob，可重复；等价于 [payload] include_files）",
    )
    p_build.set_defaults(func=_cmd_build)

    p_deps = sub.add_parser("deps", help="打印依赖闭包")
    p_deps.add_argument("--config", default="")
    p_deps.add_argument("--entry", default="")
    p_deps.add_argument("--json", action="store_true",
                        help="输出结构化 JSON（模块 -> 文件）")
    p_deps.set_defaults(func=_cmd_deps)

    p_payload = sub.add_parser("payload", help="解读载荷体积（哪个条目最占地方）")
    p_payload.add_argument("--config", default="")
    p_payload.add_argument("--payload", default="", help="载荷 zip 或 exe（默认取最新产物）")
    p_payload.add_argument("--exe", default="", help="产物 exe / onedir 目录")
    p_payload.add_argument("--top", type=int, default=15, help="列出多少个（默认 15）")
    p_payload.add_argument("--json", action="store_true", help="机器可读输出")
    p_payload.set_defaults(func=_cmd_payload)

    p_verify = sub.add_parser("verify", help="运行产物做冒烟验证")
    p_verify.add_argument("--config", default="")
    p_verify.add_argument("--exe", default="", help="产物路径（默认取 build/public 最新）")
    p_verify.add_argument("--entry", action="store_true",
                          help="跑应用真实入口（默认跑内置冒烟入口）")
    p_verify.add_argument("--zero-disk", action="store_true", help="零落盘复检（独立 TEMP 目录 before/after）")
    p_verify.add_argument("--no-console", action="store_true", help="无标准句柄启动复检（= Explorer 双击）")
    p_verify.add_argument("--json", action="store_true", help="机器可读输出（ok + 各项检查明细）")
    p_verify.set_defaults(func=_cmd_verify)

    p_init = sub.add_parser("init", help="生成项目脚手架")
    p_init.add_argument("directory", help="目标目录")
    p_init.add_argument("--name", default="", help="产品名（默认取目录名）")
    p_init.add_argument("--package", default="", help="包名（默认 app）")
    p_init.add_argument("--force", action="store_true",
                        help="覆盖已存在的文件（默认跳过，避免冲掉你的改动）")
    p_init.set_defaults(func=_cmd_init)

    p_explain = sub.add_parser("explain", help="解释 AOT 覆盖率（哪个函数为什么回退）")
    p_explain.add_argument("--config", default="")
    p_explain.add_argument("--entry", default="")
    p_explain.add_argument("--module", default="", help="只看名字里含这个子串的模块")
    p_explain.add_argument("--json", action="store_true",
                           help="输出结构化 JSON（给 CI/工具用）")
    p_explain.add_argument("--only", choices=["fallback"], help="只列回退函数")
    p_explain.add_argument("--limit", type=int, default=200, help="最多列多少个函数")
    p_explain.add_argument("--top", type=int, default=10, help="回退原因 top N（默认 10）")
    p_explain.add_argument("--ir", action="store_true",
                            help="额外列出每个 AOT 函数的 IR 统计（节点数 / 名字绑定 / 优化遍命中）")
    p_explain.set_defaults(func=_cmd_explain)

    p_doctor = sub.add_parser("doctor", help="环境体检：逐条判定能不能构建")
    p_doctor.add_argument("--config", default="")
    p_doctor.add_argument("--json", action="store_true", help="机器可读输出（ok + 各项检查 + 工具链）")
    p_doctor.set_defaults(func=_cmd_doctor)
    p_cache = sub.add_parser("cache", help="共享缓存：看体积 / 清掉（标准库 / 压缩 / stub）")
    p_cache.add_argument("cache_action", nargs="?", choices=["list", "clear"], default="list",
                         help="list（默认）：看三处缓存的体积；clear：删掉")
    p_cache.add_argument("--name", default="", help="clear 时只清一个：stdlib / compress / stub（默认 all）")
    p_cache.add_argument("--json", action="store_true", help="机器可读输出")
    p_cache.set_defaults(func=_cmd_cache)
    p_info = sub.add_parser("info", help="显示生效的配置")
    p_info.add_argument("--config", default="")
    p_info.add_argument("--json", action="store_true", help="机器可读输出（配置 + 工具链 + 上次构建摘要）")
    p_info.set_defaults(func=_cmd_info)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ConfigError as exc:
        print(f"[crft] 配置错误：{exc}", file=sys.stderr)
        return EXIT_USAGE
    except SystemExit as exc:
        code = exc.code
        if isinstance(code, str):
            print(code, file=sys.stderr)
            return EXIT_BUILD_FAIL
        return int(code) if code else EXIT_OK
    except Exception:  # noqa: BLE001 - 兜底：未预期异常也要给明确的退出码 ✅
        import traceback

        print("[crft] 未预期的错误：", file=sys.stderr)
        traceback.print_exc()
        return EXIT_BUILD_FAIL