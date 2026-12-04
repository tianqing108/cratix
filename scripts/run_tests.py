"""**跑单元测试并报告最慢的用例** ✅。

为什么要这个 ✅：门禁里 300+ 项测试要跑十几分钟 ✅，但"哪几项最慢"以前完全看不见 ✅ ——
优化时只能猜 ✅。这里用自定义 `TextTestResult` 记每项耗时 ✅，跑完打印 top N ✅。

用法 ✅：`python scripts/run_tests.py [--top 20] [--fast] [discover 参数...]` ✅

**`--fast`（#456）** ✅：跳过"每次都要编 C 再跑"的用例 ✅（`tests/e2e` ✅、随机 fuzz ✅、差分套件 ✅），
只跑**纯 Python 侧**的用例（前端 ✅、CLI 文案 ✅、载荷逻辑 ✅、文档/仓库自检 ✅）✅ ——
给"改一行就想知道有没有砸"的场景用 ✅，通常 < 60 s ✅；**提交前仍要跑完整门禁** ✅。
退出码与 unittest 一致（0 全过 / 1 有失败或错误 ✅）。
"""
from __future__ import annotations

import argparse
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TimedResult(unittest.TextTestResult):
    """记下每个用例的耗时 ✅（不改判定逻辑 ✅）。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.durations: list[tuple[float, str]] = []
        self._started = 0.0

    def startTest(self, test):
        self._started = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test):
        self.durations.append((time.perf_counter() - self._started, str(test)))
        super().stopTest(test)


class TimedRunner(unittest.TextTestRunner):
    resultclass = TimedResult


# **快档的显式名单**（#456）✅：这些模块**不编 C** ✅（前端 ✅ / CLI 文案 ✅ / 载荷与配置 ✅ / 文档自检 ✅）✅，
# 合计 30~60 s ✅ —— 给"改一行就想知道有没有砸"的场景 ✅。**提交前仍要跑完整门禁** ✅。
# 为什么不用"按名字猜"✅：第一版就是这么写的 ✅ -> 跑出来 599 s ✅（`test_fallback` / `test_bench_json` /
# `test_scripts_console` 这些名字里不带 fuzz/e2e 的用例照样在编 C ✅）✅ —— **显式名单才靠得住** ✅。
FAST_MODULES = (
    "tests.test_bench_guard",
    "tests.test_cli_doc_sync",
    "tests.test_cli_explain",
    "tests.test_cli_explain_reasons",
    "tests.test_config",
    "tests.test_config_gates",
    "tests.test_coverage_report",
    "tests.test_deps_json",
    "tests.test_docs_env_vars",
    "tests.test_doctor",
    "tests.test_doctor_json",
    "tests.test_explain_json",
    "tests.test_helper_refs",
    "tests.test_info_json",
    "tests.test_info_summary",
    "tests.test_info_toolchain",
    "tests.test_init_safety",
    "tests.test_intflow",
    "tests.test_compiler",
    "tests.test_ir_optimize",
    "tests.test_ir_fingerprint",
    "tests.test_c_size_fingerprint",
    "tests.test_long_path_guard",
    "tests.test_manifest_xml",
    "tests.test_doc_numbers",
    "tests.test_platforms",
    "tests.test_policy_state",
    "tests.test_summary",
    "tests.test_trim_warn",
)


def _fast_suite() -> unittest.TestSuite:
    """按**显式名单**加载快档用例 ✅。"""
    loader = unittest.TestLoader()
    return loader.loadTestsFromNames(list(FAST_MODULES))

def _safe_print(text: str) -> None:
    """按**当前 stdout 编码**安全打印（#480）：子进程输出里可能有 GBK 编不了的字符 ✅。

    为什么需要：并行模式要原样转述失败模块的输出 ✅，而 Windows 控制台默认 GBK ✅ ——
    直接 print 会在**报告失败的路上**再抛一个 UnicodeEncodeError ✅（实测 ✅），把真正的失败盖掉 ✅。
    """
    stream = sys.stdout
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        stream.write(text)
    except UnicodeEncodeError:
        stream.write(text.encode(encoding, "replace").decode(encoding, "replace"))
    stream.flush()

def _module_names(pattern: str) -> list[str]:
    """发现要跑的**测试模块**（并行模式用 ✅）。

    按**模块**并行 ✅（不是按用例 ✅）—— 同一个模块里的用例常常共用同一个工程/缓存 ✅，
    拆开跑会互相踩 ✅。模块之间本来就应该互不依赖 ✅。
    """
    found = []
    for path in sorted((ROOT / "tests").rglob(pattern)):
        if path.name == "__init__.py" or not path.name.startswith("test_"):
            continue
        rel = path.parent.relative_to(ROOT).as_posix().replace("/", ".")
        found.append(rel + "." + path.stem)
    return found


def _run_parallel(modules: list[str], jobs: int, top: int) -> int:
    """**并行跑测试模块**（#480）：每模块一个子进程 ✅，失败模块原样打印输出 ✅。

    为什么要它：完整门禁现在约 43 分钟 ✅，单进程串行跑 ✅ —— 而绝大多数用例都是在**等编译** ✅，
    并发跑能把这部分墙钟时间摊掉 ✅（机器 8 核时接近线性 ✅）。

    口径 ✅：
    1. 每个模块一个 `python -m unittest` 子进程 ✅（进程隔离 ✅、不受 unittest 全局状态影响 ✅）；
    2. 失败模块把**子进程输出原样**打出来 ✅（不丢栈 ✅）；
    3. 退出码：全过 0 ✅、有失败 1 ✅（与串行一致 ✅）。
    """
    import concurrent.futures
    import subprocess
    import time as _time

    jobs = max(1, min(int(jobs), len(modules) or 1))
    started = _time.perf_counter()
    results: list[tuple[str, int, float, str]] = []
    print("[run_tests] 并行：" + str(len(modules)) + " 个模块 / " + str(jobs) + " 路", flush=True)

    def _one(module: str) -> tuple[str, int, float, str]:
        begin = _time.perf_counter()
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", module],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
            env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src") + __import__("os").pathsep
                 + __import__("os").environ.get("PYTHONPATH", "")},
        )
        return module, proc.returncode, _time.perf_counter() - begin, (proc.stdout or "") + (proc.stderr or "")

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        for item in pool.map(_one, modules):
            results.append(item)

    failed = [item for item in results if item[1] != 0]
    elapsed = _time.perf_counter() - started
    for module, code, seconds, output in sorted(results, key=lambda item: item[2], reverse=True)[:max(0, top)]:
        # **不能裸 print**（#480）：GBK 控制台编不了 ❌，会在"报告失败的路上"再抛一次异常，
        # 把真正的失败模块名字盖掉（本轮正是因此看不出哪个模块失败）。
        _safe_print("  %8.2f s  %s%s\n" % (seconds, module, "" if code == 0 else "  [FAIL]"))
    if failed:
        print("", flush=True)
        for module, code, seconds, output in failed:
            _safe_print("===== " + module + " 失败（退出码 " + str(code) + "）=====" + chr(10))
            _safe_print(output[-4000:] + chr(10))
    print("", flush=True)
    print("[run_tests] 并行完成：%d 个模块 / 失败 %d / %.1f s（串行估计更久）"
          % (len(modules), len(failed), elapsed), flush=True)
    return 0 if not failed else 1

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--top", type=int, default=20, help="打印最慢的多少项（默认 20）")
    parser.add_argument("--jobs", type=int, default=0,
                        help="并行跑测试模块（每个模块一个子进程；0 = 串行，默认）")
    parser.add_argument("--fast", action="store_true",
                        help="只跑纯 Python 用例（跳过所有要编 C 的用例）✅")
    parser.add_argument("pattern", nargs="?", default="test_*.py")
    parser.add_argument("tail", nargs="*")
    args = parser.parse_args(argv)

    if args.jobs and args.jobs > 1 and not args.fast:
        return _run_parallel(_module_names(args.pattern), args.jobs, args.top)
    sys.path.insert(0, str(ROOT))
    loader = unittest.TestLoader()
    suite = _fast_suite() if args.fast else loader.discover(
        str(ROOT / "tests"), pattern=args.pattern, top_level_dir=str(ROOT))
    runner = TimedRunner(verbosity=1, buffer=False)
    result = runner.run(suite)
    if isinstance(result, TimedResult) and result.durations:
        rows = sorted(result.durations, reverse=True)[: max(0, args.top)]
        total = sum(item[0] for item in result.durations)
        print("")
        print("== 最慢的 " + str(len(rows)) + " 项（合计 %.1f s）==" % total)
        for seconds, name in rows:
            print("  %8.2f s  %s" % (seconds, name))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
