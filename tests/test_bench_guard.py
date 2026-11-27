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


if __name__ == "__main__":
    unittest.main()
