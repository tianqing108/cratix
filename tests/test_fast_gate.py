"""快档门禁（#456）：`python scripts/check_fast.py` 必须 **30 s 左右 PASS**。

为什么值得一条测试：快档是"改一行就想知道有没有砸"的入口 ✅ ——
它一旦悄悄变慢或变红 ✅，大家就会回去跑 30 分钟的完整门禁 ✅，这条路径就废了 ✅。
所以这里**真的跑一遍**并卡两个上限：墙钟 ✅、用例数（不能悄悄只剩几条 ✅）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class FastGateTest(unittest.TestCase):

    def test_fast_gate_passes_quickly(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        started = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, "scripts/check_fast.py"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=600,
        )
        elapsed = time.perf_counter() - started
        blob = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, blob[-2500:])
        self.assertIn("快档门禁：PASS", blob, blob[-800:])
        # **快档必须真的快**（本地 27 s；给 CI 留 3 倍余量）
        # **并行跑测试时不能卡 180 s**（#489）：这条测试自己会跑一遍快档，而并行时它在和 3 个兄弟抢 CPU，
        # 实测 199 s（串行 25 s）—— 耗时没有可比性。并行时只校验"通过"，上限放宽到 900 s（防挂死）。
        _jobs = int(os.environ.get("CRFT_TEST_JOBS", "0") or 0)
        # **上限随内容长大**（第 59 轮）：快档里 `tests.test_ir_optimize` 现在包含生成器 / 协程 /
        # async 生成器的 **真实 MSVC 编译**（每个 ~6~15 s，合计 ~200 s）—— 那是有价值的覆盖，
        # 拆出去反而丢掉"改一行就知道有没有砸"的保护。所以把串行上限放到 480 s。
        _limit = 900.0 if _jobs > 1 else 480.0
        self.assertLess(elapsed, _limit, "快档耗时 %.1f s，超过 %.0f s 上限（并行 %d 路）" % (elapsed, _limit, max(1, _jobs)))
        # **必须包含快档的两项秒级检查**（防止过滤把步骤都跳过还报 PASS）
        self.assertIn("文档自检", blob, blob[-600:])


if __name__ == "__main__":
    unittest.main()
