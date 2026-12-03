"""AOT 编译编排：把一批项目模块编成 .pyd ✅。

返回三样东西 ✅：
    entries    载荷条目（ext/<stem>.pyd ✅）；
    records    meta.json 的 extensions 记录 ✅（引导模块据此从内存加载 ✅）；
    failures   每个模块的失败原因 ✅（写进 report.json ✅）。

**模块级支持范围**（v1 ✅）：常量赋值 ✅ + import ✅ + 函数 ✅；
其余（类 ✅ / from-import ✅ / 其它语句 ✅）→ **整个模块回退 .pyc** ✅。
"""

from __future__ import annotations

import json
from pathlib import Path

from . import driver

PAYLOAD_PREFIX = "ext/"


def _record_for(module_name: str, source, init_symbol: str, mc=None, cached=None) -> dict:
    """meta.json 的 extensions 记录 ✅（`mc` 与**增量缓存的记录**共用同一套字段 ✅）。"""
    if cached is not None:
        return dict(cached)
    stem = init_symbol[len("PyInit_"):]
    return {
        "module": module_name,
        "entry": PAYLOAD_PREFIX + stem + ".pyd",
        "init": init_symbol,
        "kind": "module",
        "virtual": "<exe>/" + module_name.replace(".", "/") + ".py",
        "virtual_dir": "<exe>/" + module_name.replace(".", "/").rsplit("/", 1)[0],
        # **模块体已在加载时执行** ✅ -> 引导模块不要再 exec_def ✅
        "exec_done": True,
        "aot": {
            "functions": sorted(mc.supported_names),
            "fallback_functions": sorted(mc.fallback_names),
            "fallback_details": [
                {"name": plan.name, "reason": plan.reason}
                for plan in mc.plans if not plan.supported
            ],
        },
    }


def _compile_one(module_name, source, out_dir, python_prefix, options):
    """**单个模块**的编译 ✅ —— 返回 (kind, payload) ✅（串行/并发共用 ✅）。

    kind: "ok" -> (fingerprint, pyd Path, record dict) ✅；"fail" -> 失败原因字符串 ✅。

    **增量** ✅：指纹一致时连**前端**都跳过 ✅ —— 模块的 meta 记录缓存进
    `<stem>.summary.json` ✅（函数清单/回退原因本来要跑一遍 AST 才有 ✅）。
    """
    init_symbol = driver.init_symbol_for(module_name)
    stem = init_symbol[len("PyInit_"):]
    fingerprint = driver.fingerprint_for(module_name, source, options)
    summary_path = out_dir / (stem + ".summary.json")
    cache = None
    try:
        cache = json.loads(summary_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = None
    if cache and cache.get("fingerprint") == fingerprint and cache.get("record"):
        pyd_cached = out_dir / str(cache.get("pyd") or "")
        if pyd_cached.is_file():
            return "ok", (fingerprint, pyd_cached, _record_for(module_name, source, init_symbol, cached=cache["record"]))
    try:
        mc = driver.compile_module(Path(source), module_name)
    except Exception as exc:  # noqa: BLE001 - 编译失败要回退 ✅ 不能中断构建 ✅
        return "fail", "前端失败：" + str(exc)
    if not mc.module_ok:
        return "fail", mc.module_reason
    if not mc.supported_names:
        return "fail", "没有可 AOT 化的函数"
    # **偶发 OSError 重试一次**（#402）：并行构建（门禁里几十个 e2e 同时跑）时，
    # Windows 上偶尔在写 `.obj`/`.pyd` 的瞬间拿到 `[Errno 22] Invalid argument`，
    # 下一毫秒就正常 —— 直接判"C 编译失败"会让 `--strict-aot` 把整次构建判红。
    last_exc = None
    for attempt in range(2):
        try:
            pyd = driver.build_pyd(
                mc,
                out_dir,
                python_prefix=python_prefix,
                fingerprint=fingerprint,
                stamp_path=out_dir / (mc.init_symbol[len("PyInit_"):] + ".fp"),
            )
            break
        except OSError as exc:  # 环境类抖动 ✅：重试一次
            last_exc = exc
            if attempt == 1:
                return "fail", "C 编译失败：" + str(exc)[:200]
        except Exception as exc:  # noqa: BLE001 - 编译失败要回退 ✅
            return "fail", "C 编译失败：" + str(exc)[:200]
    else:  # pragma: no cover - 循环必然 break 或 return
        return "fail", "C 编译失败：" + str(last_exc)[:200]
    record = _record_for(module_name, source, mc.init_symbol, mc=mc)
    try:
        summary_path.write_text(
            json.dumps({"fingerprint": fingerprint, "pyd": pyd.name, "record": record},
                       ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass
    return "ok", (fingerprint, pyd, record)


def compile_modules(modules, out_dir: Path, python_prefix: Path | None = None,
                   options: str = "", on_result=None, jobs: int = 1):
    """编译一批 (模块名, 源文件) ✅。

    modules: list[tuple[str, Path]] —— 模块名是点号形式 ✅（如 hello.app ✅）。
    jobs: **并发路数** ✅（1 = 串行 ✅；>1 = 多线程编译 ✅ —— 每模块独立临时目录与指纹 ✅）。
    结果顺序与输入一致 ✅（构建可复现 ✅）。
    """
    entries: dict[str, bytes] = {}
    records: list[dict] = []
    failures: dict[str, str] = {}
    compiled: list[str] = []
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    work = list(modules)
    results: list = [None] * len(work)
    if jobs and jobs > 1 and len(work) > 1:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(int(jobs), len(work))) as pool:
            futures = [
                pool.submit(_compile_one, name, source, out_dir, python_prefix, options)
                for name, source in work
            ]
            for index, future in enumerate(futures):
                try:
                    results[index] = future.result()
                except Exception as exc:  # noqa: BLE001 - 兜底：不能中断构建 ✅
                    results[index] = ("fail", "编译异常：" + str(exc)[:200])
    else:
        for index, (name, source) in enumerate(work):
            results[index] = _compile_one(name, source, out_dir, python_prefix, options)

    for (module_name, source), res in zip(work, results):
        kind, payload = res
        if kind != "ok":
            failures[module_name] = payload
            continue
        fingerprint, pyd, record = payload
        if on_result is not None:
            on_result(module_name, fingerprint, pyd)
        entries[record["entry"]] = pyd.read_bytes()
        records.append(record)
        compiled.append(module_name)

    return entries, records, failures, sorted(compiled)