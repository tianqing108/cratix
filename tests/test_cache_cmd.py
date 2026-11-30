"""`cratix cache` —— 共享缓存的体积查看与清理。

测试要点：**绝不动真实缓存**（用 `CRATIX_*_CACHE` 指到临时目录）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class CacheCommandTest(unittest.TestCase):

    def _run(self, root: Path, *argv):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        env["CRATIX_STDLIB_CACHE"] = str(root / "stdlib")
        env["CRATIX_COMPRESS_CACHE"] = str(root / "compress")
        env["CRATIX_STUB_CACHE"] = str(root / "stub")
        return subprocess.run(
            [sys.executable, "-m", "cratix", "cache", *argv],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )

    def _seed(self, root: Path) -> None:
        for name, size in (("stdlib", 4096), ("compress", 2048), ("stub", 1024)):
            target = root / name / "sub"
            target.mkdir(parents=True)
            (target / "blob.bin").write_bytes(b"x" * size)

    def test_list_reports_all_three_with_sizes(self):
        with tempfile.TemporaryDirectory(prefix="cratix_cache_list_") as tmp:
            root = Path(tmp)
            self._seed(root)
            proc = self._run(root, "list", "--json")
            self.assertEqual(proc.returncode, 0, (proc.stdout or "") + (proc.stderr or ""))
            data = json.loads(proc.stdout)
            self.assertEqual([row["name"] for row in data["caches"]], ["标准库", "压缩", "stub"])
            self.assertEqual([row["bytes"] for row in data["caches"]], [4096, 2048, 1024])
            self.assertEqual(data["total_bytes"], 7168)
            # 人类可读模式要给出清理命令提示
            human = self._run(root, "list")
            self.assertEqual(human.returncode, 0)
            self.assertIn("共享缓存", human.stdout)
            self.assertIn("cratix cache clear", human.stdout)

    def test_clear_all_and_single(self):
        with tempfile.TemporaryDirectory(prefix="cratix_cache_clear_") as tmp:
            root = Path(tmp)
            self._seed(root)
            one = self._run(root, "clear", "--name", "compress", "--json")
            self.assertEqual(one.returncode, 0, (one.stdout or "") + (one.stderr or ""))
            data = json.loads(one.stdout)
            self.assertEqual([row["name"] for row in data["cleared"]], ["压缩"])
            self.assertEqual(data["freed_bytes"], 2048)
            self.assertFalse((root / "compress").exists(), "compress 应该被删掉")
            self.assertTrue((root / "stdlib").exists(), "没点名的不能动")
            self.assertTrue((root / "stub").exists(), "没点名的不能动")
            rest = self._run(root, "clear", "--json")
            self.assertEqual(rest.returncode, 0)
            data = json.loads(rest.stdout)
            # 三个都会出现在结果里（压缩已经空 -> 释放 0），总量是剩下的两部分
            self.assertEqual(len(data["cleared"]), 3)
            self.assertEqual(data["freed_bytes"], 4096 + 1024)
            self.assertFalse((root / "stdlib").exists())
            self.assertFalse((root / "stub").exists())
            bad = self._run(root, "clear", "--name", "nope")
            self.assertEqual(bad.returncode, 3, "非法 --name 是用法错误（3）")


if __name__ == "__main__":
    unittest.main()
