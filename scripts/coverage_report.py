"""生成 **AOT 覆盖率报告** ✅（markdown ✅）—— `docs/aot-coverage.md`。

为什么要这个 ✅：
- 体检脚本只打印**当次**结果 ✅ —— 看不到**趋势** ✅；
- 用户最关心的两个问题是"**能不能用**"和"**哪里会回退**" ✅ ——
  这份报告把"**标准库全量**"的真实数字 ✅ 和"**回退原因排行**" ✅ 固定下来 ✅。

用法 ✅：`python scripts/coverage_report.py [--write]`
（不加 --write 只打印 ✅；加了就写 `docs/aot-coverage.md` ✅）
"""
import collections
import sys
import sysconfig

# **中文 Windows 控制台是 GBK**：报告里的 ✅ 会 UnicodeEncodeError ✅ -> 先切 UTF-8 输出 ✅。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cratix.compiler import driver  # noqa: E402

SKIP = ("site-packages", "lib2to3", "test/")


def _compile_one(task):
    """**子进程里编一个模块** ✅（顶层函数 ✅ —— spawn 才可 pickle ✅）。

    只回**小结果** ✅：模块级原因 / 函数计数 / 每个原因的次数与前 3 个例子 ✅
    （把 `ModuleCompiled` 整个对象传回来既慢又容易踩不可 pickle 的字段 ✅）。
    """
    path_str, name, rel = task
    try:
        from cratix.compiler import driver

        mc = driver.compile_module(Path(path_str), name)
    except Exception as exc:  # noqa: BLE001
        return {"rel": rel, "crash": type(exc).__name__}
    if not mc.module_ok:
        return {
            "rel": rel,
            "module_reason": mc.module_reason.split(chr(65288))[0].strip()[:48],
        }
    reasons = collections.Counter()
    examples = []
    for plan in mc.plans:
        if plan.supported:
            continue
        reason = plan.reason.split(chr(65288))[0].strip()[:48]
        reasons[reason] += 1
        if len(examples) < 64:
            examples.append((reason, rel[:-3].replace("/", ".") + "." + plan.name))
    return {
        "rel": rel,
        "ok": True,
        "aot": len(mc.supported_names),
        "fallback": len(mc.fallback_names),
        "reasons": dict(reasons),
        "examples": examples,
    }


def collect():
    stdlib = Path(sysconfig.get_paths()["stdlib"])
    tasks = []
    for path in sorted(stdlib.rglob("*.py")):
        rel = str(path.relative_to(stdlib)).replace(chr(92), "/")
        if any(part in rel for part in SKIP):
            continue
        tasks.append((str(path), "std." + rel[:-3].replace("/", "."), rel))
    # **多进程并行** ✅：前端 + 代码生成是纯 Python ✅（GIL 下线程没用 ✅）；
    # 一个模块一个任务 ✅ -> 结果按任务顺序聚合 ✅（与串行完全一致的数字 ✅）。
    # 起不来（spawn 受限/环境怪）就退回串行 ✅（宁可慢不能不出报告 ✅）。
    results = None
    try:
        import concurrent.futures as _futures
        import os as _os

        workers = max(1, min(8, (_os.cpu_count() or 4)))
        with _futures.ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_compile_one, tasks, chunksize=8))
    except Exception:  # noqa: BLE001
        results = None
    if results is None:
        results = [_compile_one(task) for task in tasks]

    total = len(results)
    ok = module_fallback = crashes = aot = fallback = 0
    module_reasons = collections.Counter()
    func_reasons = collections.Counter()
    func_examples = collections.defaultdict(list)
    slowest = []
    for item in results:
        rel = item["rel"]
        if "crash" in item:
            crashes += 1
            module_reasons["崩溃：" + item["crash"]] += 1
            continue
        if "module_reason" in item:
            module_fallback += 1
            module_reasons[item["module_reason"]] += 1
            continue
        ok += 1
        aot += item["aot"]
        fallback += item["fallback"]
        bad_count = 0
        for reason, count in item["reasons"].items():
            func_reasons[reason] += count
            bad_count += count
        for reason, example in item["examples"]:
            if len(func_examples[reason]) < 3:
                func_examples[reason].append(example)
        if bad_count:
            slowest.append((bad_count, rel))
    return {
        "total": total, "ok": ok, "module_fallback": module_fallback, "crashes": crashes,
        "aot": aot, "fallback": fallback,
        "module_reasons": module_reasons, "func_reasons": func_reasons,
        "func_examples": func_examples,
        "with_fallback": sorted(slowest, reverse=True)[:15],
    }

def collect_package(root: Path, display: str):
    """**真实第三方包**的体检 ✅（比标准库更接近用户代码 ✅）。"""
    total = ok = module_fallback = crashes = aot = fallback = 0
    reasons = collections.Counter()
    for path in sorted(Path(root).rglob("*.py")):
        rel = path.relative_to(Path(root).parent)
        name = str(rel.with_suffix("")).replace(chr(92), ".").replace("/", ".")
        total += 1
        try:
            mc = driver.compile_module(path, name)
        except Exception as exc:  # noqa: BLE001
            crashes += 1
            reasons["崩溃：" + type(exc).__name__] += 1
            continue
        if not mc.module_ok:
            module_fallback += 1
            reasons["模块级：" + mc.module_reason.split(chr(65288))[0].strip()[:40]] += 1
            continue
        ok += 1
        aot += len(mc.supported_names)
        fallback += len(mc.fallback_names)
        for plan in mc.plans:
            if not plan.supported:
                reasons[plan.reason.split(chr(65288))[0].strip()[:40]] += 1
    return {
        "name": display, "total": total, "ok": ok,
        "module_fallback": module_fallback, "crashes": crashes,
        "aot": aot, "fallback": fallback, "reasons": reasons,
    }


def render(data) -> str:
    total = data["total"]
    func_total = data["aot"] + data["fallback"]
    ratio = (data["aot"] / func_total) if func_total else 0.0
    lines = []
    lines.append("# AOT 覆盖率报告 ✅（自动生成 ✅）")
    lines.append("")
    lines.append("> 由 `scripts/coverage_report.py` 生成 ✅ —— 扫的是**本机标准库** ✅，不是抽样 ✅。")
    lines.append("> 时间 ✅：" + datetime.now().strftime("%Y-%m-%d %H:%M"))
    lines.append("> Python ✅：" + sys.version.split()[0] + "（" + sys.implementation.cache_tag + "）")
    lines.append("")
    lines.append("## 总览")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("| --- | --- |")
    lines.append("| 扫描模块 | " + str(total) + " |")
    lines.append("| **编译成功模块** | **" + str(data["ok"]) + "** |")
    lines.append("| 模块级回退 | " + str(data["module_fallback"]) + " |")
    lines.append("| **崩溃** | **" + str(data["crashes"]) + "** |")
    lines.append("| **函数 AOT** | **" + str(data["aot"]) + "** |")
    lines.append("| 函数回退 | " + str(data["fallback"]) + " |")
    lines.append("| AOT 比例 | **" + format(ratio, ".3f") + "** |")
    lines.append("")
    lines.append("## 函数级回退原因（top 12）")
    lines.append("")
    lines.append("| 次数 | 原因 |")
    lines.append("| --- | --- |")
    for reason, count in data["func_reasons"].most_common(12):
        lines.append("| " + str(count) + " | " + reason.replace("|", "/") + " |")
    lines.append("")
    examples = data.get("func_examples") or {}
    if examples:
        lines.append("## 回退原因示例（top 6 ✅ 每个最多 3 个 ✅）")
        lines.append("")
        lines.append("| 次数 | 原因 | 例子（模块.函数 ✅） |")
        lines.append("| --- | --- | --- |")
        for reason, count in data["func_reasons"].most_common(6):
            shown = examples.get(reason) or []
            cell = "<br>".join(_ for _ in shown) if shown else "-"
            lines.append("| " + str(count) + " | " + reason.replace("|", "/") + " | " + cell.replace("|", "/") + " |")
        lines.append("")
    lines.append("## 模块级回退原因（top 12）")
    lines.append("")
    lines.append("| 次数 | 原因 |")
    lines.append("| --- | --- |")
    for reason, count in data["module_reasons"].most_common(12):
        lines.append("| " + str(count) + " | " + reason.replace("|", "/") + " |")
    lines.append("")
    lines.append("## 回退最多的模块（top 15）")
    lines.append("")
    lines.append("| 回退函数数 | 模块 |")
    lines.append("| --- | --- |")
    for count, rel in data["with_fallback"]:
        lines.append("| " + str(count) + " | " + rel + " |")
    lines.append("")
    third = data.get("third_party")
    if third:
        ft = third["aot"] + third["fallback"]
        three_ratio = (third["aot"] / ft) if ft else 0.0
        lines.append("## 真实第三方包：" + third["name"] + " ✅")
        lines.append("")
        lines.append("> 标准库再好也只是「考试」✅ —— 这段是**真实项目**的体检 ✅（同一套编译器 ✅ 没有特调 ✅）。")
        lines.append("")
        lines.append("| 指标 | 数值 |")
        lines.append("| --- | --- |")
        lines.append("| 模块 | " + str(third["total"]) + " |")
        lines.append("| 编译成功 | **" + str(third["ok"]) + "** |")
        lines.append("| 模块级回退 | " + str(third["module_fallback"]) + " |")
        lines.append("| **崩溃** | **" + str(third["crashes"]) + "** |")
        lines.append("| **函数 AOT** | **" + str(third["aot"]) + "** |")
        lines.append("| 函数回退 | " + str(third["fallback"]) + " |")
        lines.append("| AOT 比例 | **" + format(three_ratio, ".3f") + "** |")
        lines.append("")
        if third["reasons"]:
            lines.append("| 次数 | 回退原因 |")
            lines.append("| --- | --- |")
            for reason, count in third["reasons"].most_common(8):
                lines.append("| " + str(count) + " | " + reason.replace("|", "/") + " |")
            lines.append("")
    lines.append("## 这些回退意味着什么 ✅")
    lines.append("")
    lines.append("- **回退 ≠ 错误** ✅：回退的函数**照常能跑** ✅（用源码 exec ✅，速度与 .pyc 相当 ✅），")
    lines.append("  只是没有享受到 AOT 的收益 ✅；")
    lines.append("- **生成器 ✅ / async ✅** 是最大的两块 ✅ —— 它们需要**协程/生成器状态机** ✅，")
    lines.append("  属于另一个量级的工程 ✅；")
    lines.append("- **模块级回退**很小 ✅ —— 一个不支持的字面量/语句会拖垮整个模块 ✅，")
    lines.append("  所以这块一直在按「原因排行榜」清理 ✅。")
    return chr(10).join(lines) + chr(10)


def _third_party():
    """有就测 ✅ 没有就跳过 ✅（报告要能在任何机器上生成 ✅）。"""
    try:
        import pip  # noqa: F401
    except Exception:  # noqa: BLE001
        return None
    root = Path(pip.__file__).resolve().parent
    if not root.is_dir():
        return None
    return collect_package(root, "pip")


def main() -> int:
    data = collect()
    data["third_party"] = _third_party()
    text = render(data)
    if "--write" in sys.argv:
        out = ROOT / "docs" / "aot-coverage.md"
        out.write_text(text, encoding="utf-8")
        print("已写入 " + str(out))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())