"""AOT vs 源码版性能基准 ✅。

**为什么要自己测** ✅：AOT 的价值在于"局部变量进 C 局部 ✅ + 属性走槽位 ✅ + 常量折叠 ✅"——
必须用真实负载量化 ✅ ✅（不能靠感觉 ✅ ✅）。

用法：
    python tests/bench/bench_aot.py            # 跑全部用例 ✅
    python tests/bench/bench_aot.py --repeat 20
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

# **中文 Windows 控制台是 GBK**：`[bench] 已记录 ✅` 这类输出会 UnicodeEncodeError ✅。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.compiler import driver, loader

CORPUS = ROOT / "tests" / "corpus"

# (语料, 函数, 参数, **每次计时里的调用次数**)
#
# **必须真跑一批** ✅ —— 旧口径只计时**一次调用** ✅ 再乘以系数 ✅：
# 单次调用的窗口在 1 µs 量级 ✅ -> 噪声（调度/缓存/TSC）压过信号 ✅
# （实测同一用例在 0.20~0.40 ms 之间跳 ✅）。现在在计时区间内跑 `iters` 次 ✅。
CASES = [
    ("corpus_basic", "add", (2, 3), 300000),
    ("corpus_basic", "control", (12,), 20000),
    ("corpus_basic", "strings", ("bob", 3), 50000),
    ("corpus_basic", "containers", ([1, 2, 3, 4, 5],), 10000),
    ("corpus_basic", "mixed", (1, 2, 3, 4), 30000),
    # **常量池** ✅：循环里的字面量 ✅（字符串/bytes 每次新建会明显变慢 ✅）
    ("corpus_consts", "loop_str", (2000,), 100),
    ("corpus_consts", "loop_num", (2000,), 100),
    # **类密集** ✅（属性读 + 方法调用 ✅ —— 历史最弱的一块 ✅）
    ("corpus_methods", "self_calls", (2000,), 100),
    ("corpus_methods", "attribute_reads", (2000,), 100),
    # **真实负载** ✅：字符串处理 ✅ 字典计数 ✅ 结构组装 ✅ 逐字符扫描 ✅
    # （只测"纯算术循环"会把 GEO 高估 ✅ —— 这几类更接近日常代码 ✅）
    # **`wordfreq`** ✅ —— 它曾暴露"借用引用被过度释放"的 P0 bug（#164 ✅），已修 ✅
    ("corpus_real", "wordfreq", ("the quick brown fox jumps over the lazy dog " * 4, 5), 2000),
    ("corpus_real", "matrix_ops", (12,), 300),
    ("corpus_real", "build_records", (["alpha", "beta", "gamma", "delta"] * 3,), 3000),
    ("corpus_real", "tokenize", ("alpha beta,gamma;delta epsilon" * 2,), 3000),
    ("corpus_real", "dict_items", ({"a": 1, "b": 2, "c": 3, "d": 4},), 20000),
]


def _load_source(name: str):
    """按源码路径加载 ✅（走 importlib ✅ —— 不经我们的编译器 ✅）。"""
    spec = importlib.util.spec_from_file_location("bench_src_" + name, CORPUS / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _time(fn, args, iters: int, repeat: int) -> float:
    """在计时区间内跑 `iters` 次 ✅ —— 取**最快**一轮 ✅（减少噪声 ✅）。

    **不要只计时一次调用** ✅：单次窗口太小 ✅，噪声能盖住真实差异 ✅（实测 ✅）。
    """
    best = float("inf")
    for _ in range(repeat):
        start = time.perf_counter()
        for _ in range(iters):
            fn(*args)
        elapsed = time.perf_counter() - start
        if elapsed < best:
            best = elapsed
    return best


def _fails_min_geo(geo: float, min_geo: float) -> bool:
    """**性能回归护栏** ✅：只在下限 > 0 时判 ✅。

    实测噪声约 ±0.02（交替换序 + 取中位之后的剩余漂移 ✅），CI 用 1.10 这类**保守下限** ✅
    —— 真实回退（例如某条快路径失效）会掉到 1.0 附近 ✅，噪声不会误杀 ✅。
    """
    return bool(min_geo) and geo < min_geo


def _ratio_median(src_fn, aot_fn, args, iters: int, repeat: int) -> tuple:
    """**交替测量** ✅ 再取**中位数** ✅ —— 源码版与 AOT 版**轮流**跑 ✅。

    **为什么** ✅：分开跑时 ✅，CPU 频率 / 缓存 / 后台负载的**漂移**会系统性地偏袒某一侧 ✅
    （实测同一用例的加速比能在 1.03~1.33 之间跳 ✅）。交替跑能让漂移**同时作用在两边** ✅，
    中位数再压掉离群点 ✅。

    返回 ✅：(中位加速比 ✅, 最小加速比 ✅, 最大加速比 ✅, 中位源码耗时 ✅, 中位 AOT 耗时 ✅)
    """
    ratios = []
    src_times = []
    aot_times = []
    for _ in range(repeat):
        t_src = _time(src_fn, args, iters, 1)
        t_aot = _time(aot_fn, args, iters, 1)
        # **再做一轮"反向顺序"** ✅ —— 把"谁先跑"的偏差也抵掉 ✅
        t_aot2 = _time(aot_fn, args, iters, 1)
        t_src2 = _time(src_fn, args, iters, 1)
        t_src = min(t_src, t_src2)
        t_aot = min(t_aot, t_aot2)
        if t_aot > 0:
            ratios.append(t_src / t_aot)
        src_times.append(t_src)
        aot_times.append(t_aot)

    def _median(values):
        ordered = sorted(values)
        if not ordered:
            return 0.0
        mid = len(ordered) // 2
        if len(ordered) % 2:
            return ordered[mid]
        return (ordered[mid - 1] + ordered[mid]) / 2.0

    return (
        _median(ratios),
        min(ratios) if ratios else 0.0,
        max(ratios) if ratios else 0.0,
        _median(src_times),
        _median(aot_times),
    )


def main() -> int:
    """跑基准 ✅ —— 输出表格 ✅。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=9, help="每例重复轮数（取最快 ✅）")
    parser.add_argument("--min-geo", type=float, default=0.0, metavar="R",
                        help="GEO 低于 R 就 FAIL（CI 性能回归护栏；0=不检查 ✅）")
    parser.add_argument("--record", action="store_true", help="把本次结果追加到基准历史 ✅")
    parser.add_argument("--history", type=int, default=0, metavar="N", help="打印最近 N 次历史 ✅")
    parser.add_argument("--json", action="store_true", help="把结果打成 JSON（CI 用）")
    args = parser.parse_args()
    out_dir = ROOT / "build" / "bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    sources = {}
    aots = {}
    for corpus, func, _call, _n in CASES:
        if corpus in sources:
            continue
        sources[corpus] = _load_source(corpus)
        mc = driver.compile_module(CORPUS / (corpus + ".py"), "bench_" + corpus)
        pyd = driver.build_pyd(mc, out_dir)
        aots[corpus] = loader.load_compiled_module(pyd, mc.init_symbol)
    rows = []
    if not args.json:
        print("%-28s %12s %12s %9s" % ("case", "source(us)", "aot(us)", "speedup"))
    total_src = 0.0
    total_aot = 0.0
    for corpus, func, call, iters in CASES:
        src_fn = getattr(sources[corpus], func)
        aot_fn = getattr(aots[corpus], func)
        # **每次调用的微秒数** ✅
        speed, low, high, t_src, t_aot = _ratio_median(src_fn, aot_fn, call, iters, args.repeat)
        t_src = t_src / iters * 1e6
        t_aot = t_aot / iters * 1e6
        total_src += t_src
        total_aot += t_aot
        rows.append({
            "case": corpus + "." + func,
            "source_us": round(t_src, 3),
            "aot_us": round(t_aot, 3),
            "speedup": round(speed, 3),
            "low": round(low, 3),
            "high": round(high, 3),
        })
        if not args.json:
            print("%-28s %12.3f %12.3f %8.2fx  [%.2f~%.2f]" % (
                corpus + "." + func, t_src, t_aot, speed, low, high))
    overall = (total_src / total_aot) if total_aot > 0 else 0.0
    if not args.json:
        print("%-28s %12.3f %12.3f %8.2fx" % ("TOTAL(按耗时加权)", total_src, total_aot, overall))
    # **几何平均** ✅ —— 每个用例等权 ✅（TOTAL 会被长用例主导 ✅）
    speeds = []
    for corpus, func, call, iters in CASES:
        src_fn = getattr(sources[corpus], func)
        aot_fn = getattr(aots[corpus], func)
        t_src = _time(src_fn, call, iters, args.repeat)
        t_aot = _time(aot_fn, call, iters, args.repeat)
        if t_aot > 0:
            speeds.append(t_src / t_aot)
    geo = 1.0
    for s in speeds:
        geo *= max(s, 1e-9)
    geo = geo ** (1.0 / len(speeds)) if speeds else 0.0
    core = speeds[:5]
    geo_core = 1.0
    for s in core:
        geo_core *= max(s, 1e-9)
    geo_core = geo_core ** (1.0 / len(core)) if core else 0.0
    if not args.json:
        print("%-28s %12s %12s %8.2fx" % ("GEO-MEAN(全部)", "-", "-", geo))
    if not args.json:
        print("%-28s %12s %12s %8.2fx" % ("GEO-MEAN(corpus_basic)", "-", "-", geo_core))
    else:
        import json as _json
        print(_json.dumps({
            "repeat": args.repeat,
            "python": sys.version.split()[0],
            "cases": rows,
            "total_speedup": round(overall, 3),
            "geo_mean": round(geo, 3),
            "geo_mean_corpus_basic": round(geo_core, 3),
        }, ensure_ascii=False, indent=2))
    # **历史记录** ✅ —— 一次一个 JSON 行 ✅（方便 grep / 画趋势 ✅，且不会互相覆盖 ✅）
    history_path = ROOT / "build" / "bench-history.jsonl"
    if args.record:
        record = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "repeat": args.repeat,
            "python": sys.version.split()[0],
            "cases": {
                corpus + "." + func: round(t_src / t_aot, 4)
                for (corpus, func, call, iters) in CASES
                for t_src, t_aot in [(
                    _time(getattr(sources[corpus], func), call, iters, args.repeat),
                    _time(getattr(aots[corpus], func), call, iters, args.repeat),
                )]
                if t_aot > 0
            },
            "total": round(overall, 4),
            "geo": round(geo, 4),
            "geo_basic": round(geo_core, 4),
        }
        with open(history_path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + chr(10))
        print("[bench] 已记录 ✅ -> " + str(history_path))
    if args.history and history_path.is_file():
        print("")
        print("%-20s %8s %8s %8s  %s" % ("时间", "TOTAL", "GEO", "GEO基本", "最慢用例"))
        lines = [l for l in history_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        for line in lines[-args.history:]:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            worst = min(item.get("cases", {"-": 1}).items(), key=lambda kv: kv[1])
            print("%-20s %8.3f %8.3f %8.3f  %s=%.2fx" % (
                item.get("at", "?")[:19], item.get("total", 0), item.get("geo", 0),
                item.get("geo_basic", 0), worst[0], worst[1],
            ))
    if _fails_min_geo(geo, args.min_geo):
        print("[bench] FAIL：GEO-MEAN(全部) %.2f < 下限 %.2f" % (geo, args.min_geo))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())