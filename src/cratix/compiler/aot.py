"""AOT 编译编排：把一批项目模块编成 .pyd ✅。

返回三样东西 ✅：
    entries    载荷条目（ext/<stem>.pyd ✅）；
    records    meta.json 的 extensions 记录 ✅（引导模块据此从内存加载 ✅）；
    failures   每个模块的失败原因 ✅（写进 report.json ✅）。

**模块级支持范围**（v1 ✅）：常量赋值 ✅ + import ✅ + 函数 ✅；
其余（类 ✅ / from-import ✅ / 其它语句 ✅）→ **整个模块回退 .pyc** ✅。
"""

from __future__ import annotations

from pathlib import Path

from . import driver

PAYLOAD_PREFIX = "ext/"


def _compile_one(module_name, source, out_dir, python_prefix, options):
    """**单个模块**的编译 ✅ —— 返回 (kind, payload) ✅（串行/并发共用 ✅）。

    kind: "ok" -> (fingerprint, pyd Path, mc) ✅；"fail" -> 失败原因字符串 ✅。
    """
    try:
        mc = driver.compile_module(Path(source), module_name)
    except Exception as exc:  # noqa: BLE001 - 编译失败要回退 ✅ 不能中断构建 ✅
        return "fail", "前端失败：" + str(exc)
    if not mc.module_ok:
        return "fail", mc.module_reason
    if not mc.supported_names:
        return "fail", "没有可 AOT 化的函数"
    try:
        fingerprint = driver.fingerprint_for(module_name, source, options)
        pyd = driver.build_pyd(
            mc,
            out_dir,
            python_prefix=python_prefix,
            fingerprint=fingerprint,
            stamp_path=out_dir / (mc.init_symbol[len("PyInit_"):] + ".fp"),
        )
    except Exception as exc:  # noqa: BLE001 - 编译失败要回退 ✅
        return "fail", "C 编译失败：" + str(exc)[:200]
    return "ok", (fingerprint, pyd, mc)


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
        fingerprint, pyd, mc = payload
        if on_result is not None:
            on_result(module_name, fingerprint, pyd)
        stem = mc.init_symbol[len("PyInit_"):]
        entry = PAYLOAD_PREFIX + stem + ".pyd"
        entries[entry] = pyd.read_bytes()
        rel = Path(source).name
        records.append(
            {
                "module": module_name,
                "entry": entry,
                "init": mc.init_symbol,
                "kind": "module",
                "virtual": "<exe>/" + module_name.replace(".", "/") + ".py",
                "virtual_dir": "<exe>/" + module_name.replace(".", "/").rsplit("/", 1)[0],
                # **模块体已在加载时执行** ✅（多阶段 ✅ → FromDefAndSpec2 调了 exec 槽位 ✅）
                # → 引导模块**不要**再调 exec_def ✅（否则会重跑一遍 ✅）
                "exec_done": True,
                "aot": {
                    "functions": sorted(mc.supported_names),
                    "fallback_functions": sorted(mc.fallback_names),
                    # 名字 + 原因：严格模式白名单要按"原因"匹配
                    "fallback_details": [
                        {"name": plan.name, "reason": plan.reason}
                        for plan in mc.plans if not plan.supported
                    ],
                },
            }
        )
        compiled.append(module_name)

    return entries, records, failures, sorted(compiled)