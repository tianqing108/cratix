"""性能基准的回归护栏（`--min-geo`）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "tests" / "bench"
sys.path.insert(0, str(BENCH))

import bench_aot  # noqa: E402


class MinGeoGuardTest(unittest.TestCase):

    def test_zero_means_no_check(self):
        self.assertFalse(bench_aot._fails_min_geo(0.5, 0.0))

    def test_below_limit_fails(self):
        self.assertTrue(bench_aot._fails_min_geo(1.05, 1.10))

    def test_at_or_above_limit_passes(self):
        self.assertFalse(bench_aot._fails_min_geo(1.10, 1.10))
        self.assertFalse(bench_aot._fails_min_geo(1.31, 1.10))


class BenchCaseSetTest(unittest.TestCase):
    """基准用例集合必须**显式**（数字可比的前提）。

    台账里写的是"GEO 1.55x / 14 个用例"。如果用例集悄悄变了，这个数就不再可比 ——
    所以这里把它钉住：真要改，就同时更新期望列表与文档里的数字。
    """

    EXPECTED = [
        "corpus_basic.add",
        "corpus_basic.control",
        "corpus_basic.strings",
        "corpus_basic.containers",
        "corpus_basic.mixed",
        "corpus_consts.loop_str",
        "corpus_consts.loop_num",
        "corpus_methods.self_calls",
        "corpus_methods.attribute_reads",
        "corpus_real.wordfreq",
        "corpus_real.matrix_ops",
        "corpus_real.build_records",
        "corpus_real.tokenize",
        "corpus_real.dict_items",
    ]

    def test_case_list_matches_expected(self):
        names = [case[0] + "." + case[1] for case in bench_aot.CASES]
        self.assertEqual(names, self.EXPECTED, "基准用例集变了：请同步台账里的 GEO 数字")

if __name__ == "__main__":
    unittest.main()
