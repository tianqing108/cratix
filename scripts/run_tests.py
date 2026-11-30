"""**跑单元测试并报告最慢的用例** ✅。

为什么要这个 ✅：门禁里 300+ 项测试要跑十几分钟 ✅，但"哪几项最慢"以前完全看不见 ✅ ——
优化时只能猜 ✅。这里用自定义 `TextTestResult` 记每项耗时 ✅，跑完打印 top N ✅。

用法 ✅：`python scripts/run_tests.py [--top 20] [discover 参数...]` ✅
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--top", type=int, default=20, help="打印最慢的多少项（默认 20）")
    parser.add_argument("pattern", nargs="?", default="test_*.py")
    parser.add_argument("tail", nargs="*")
    args = parser.parse_args(argv)

    sys.path.insert(0, str(ROOT))
    loader = unittest.TestLoader()
    suite = loader.discover(str(ROOT / "tests"), pattern=args.pattern, top_level_dir=str(ROOT))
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
