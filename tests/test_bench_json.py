"""`tests/bench/bench_aot.py --json` 的结构（给 CI/工具用）。

基准本身要真编译语料，单次约 30–60 s，所以这里只跑 1 轮、只验结构。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
BENCH = ROOT / "tests" / "bench" / "bench_aot.py"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class BenchJsonTest(unittest.TestCase):

    def test_json_shape(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, str(BENCH), "--repeat", "1", "--json"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )
        self.assertEqual(proc.returncode, 0, (proc.stderr or "")[-800:])
        data = json.loads(proc.stdout)
        for key in ("repeat", "python", "cases", "total_speedup", "geo_mean", "geo_mean_corpus_basic"):
            self.assertIn(key, data)
        self.assertGreaterEqual(len(data["cases"]), 10)
        first = data["cases"][0]
        for key in ("case", "source_us", "aot_us", "speedup", "low", "high"):
            self.assertIn(key, first)
        self.assertGreater(first["speedup"], 0)
        # **人类可读的表格不许混进 JSON**（以前分隔线会漏出来）。
        self.assertNotIn("GEO-MEAN", proc.stdout)


if __name__ == "__main__":
    unittest.main()
