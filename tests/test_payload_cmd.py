"""`cratix payload` ✅ —— 载荷体积解读（条目/类别/顶层目录/最大值）✅。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _make_payload(path: Path) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta.json", "x" * 100)
        zf.writestr("meta.marshal", "y" * 50)
        zf.writestr("hello/__init__.pyc", "a" * 1000)
        zf.writestr("hello/app.pyc", "b" * 2000)
        zf.writestr("native/python314.dll", "c" * 5000)
        zf.writestr("extstd/_zstd.pyd", "d" * 4000)
        zf.writestr("data/blob.bin", "e" * 300)


class PayloadCommandTest(unittest.TestCase):

    def _run(self, args):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        return subprocess.run(
            [sys.executable, "-m", "cratix", "payload", *args],
            env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )

    def test_payload_json_counts(self):
        with tempfile.TemporaryDirectory(prefix="cratix_payload_") as tmp:
            payload = Path(tmp) / "payload.zip"
            _make_payload(payload)
            proc = self._run(["--payload", str(payload), "--top", "3", "--json"])
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-1200:])
            data = json.loads(proc.stdout)
            self.assertEqual(data["entry_count"], 7)
            self.assertEqual(data["total_uncompressed"], 100 + 50 + 1000 + 2000 + 5000 + 4000 + 300)
            self.assertGreater(data["total_compressed"], 0)
            self.assertLessEqual(data["total_compressed"], data["total_uncompressed"])
            cats = data["by_category"]
            self.assertEqual(cats["原生依赖"]["entries"], 2)
            self.assertEqual(cats["代码"]["entries"], 2)
            self.assertEqual(cats["清单/元数据"]["entries"], 2)
            self.assertEqual(cats["数据"]["entries"], 1)
            tops = {item["name"] for item in data["by_top"]}
            # **清单类条目在 zip 根** ✅ -> 顶层名是文件名本身 ✅（--top 3 只列最大的三个 ✅）。
            self.assertIn("native", tops)
            self.assertIn("hello", tops)
            self.assertIn("extstd", tops)
            self.assertEqual(len(data["top_entries"]), 3)
            # 最大的条目应该是 5 KB 的 native/python314.dll ✅
            self.assertEqual(data["top_entries"][0]["name"], "native/python314.dll")

    def test_missing_payload_is_usage_error(self):
        with tempfile.TemporaryDirectory(prefix="cratix_payload2_") as tmp:
            proc = self._run(["--payload", str(Path(tmp) / "nope.zip"), "--json"])
            self.assertEqual(proc.returncode, 2, (proc.stdout or "") + (proc.stderr or ""))
            self.assertIn("找不到载荷", proc.stderr or "")


if __name__ == "__main__":
    unittest.main()
