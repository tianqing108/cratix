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
    "tests.test_long_path_guard",
    "tests.test_platforms",
    "tests.test_policy_state",
    "tests.test_summary",
    "tests.test_trim_warn",
)


def _fast_suite() -> unittest.TestSuite:
    """按**显式名单**加载快档用例 ✅。"""
    loader = unittest.TestLoader()
    return loader.loadTestsFromNames(list(FAST_MODULES))

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--top", type=int, default=20, help="打印最慢的多少项（默认 20）")
    parser.add_argument("--fast", action="store_true",
                        help="只跑纯 Python 用例（跳过所有要编 C 的用例）✅")
    parser.add_argument("pattern", nargs="?", default="test_*.py")
    parser.add_argument("tail", nargs="*")
    args = parser.parse_args(argv)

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
