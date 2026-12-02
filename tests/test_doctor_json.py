"""`cratix doctor --json` ✅ —— 体检结果的机器可读输出 ✅。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class DoctorJsonTest(unittest.TestCase):

    def test_doctor_json_matches_exit_code(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "doctor", "--json"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=600,
        )
        blob = (proc.stdout or "") + (proc.stderr or "")
        self.assertIn(proc.returncode, (0, 4), blob[-1500:])
        data = json.loads(proc.stdout)
        self.assertEqual(sorted(data), ["advisories", "caches", "checks", "failed", "ok", "toolchain"])
        names = [item["name"] for item in data["checks"]]
        for required in ("Python 3.12+", "Python 头文件", "MSVC 生成工具", "Resource Compiler (rc.exe)",
                         "stub 可编译", "临时目录可写", "site-packages"):
            self.assertIn(required, names)
        for item in data["checks"]:
            self.assertIsInstance(item["ok"], bool)
            self.assertIsInstance(item["detail"], str)
        self.assertEqual(data["ok"], data["failed"] == [])
        self.assertEqual(data["ok"], proc.returncode == 0)
        self.assertIn("python", data["toolchain"])
        # **共享缓存也要能机器读** ✅：名字 / 路径 / 字节数 ✅（`--clean` 不清它们 ✅）。
        self.assertEqual([item["name"] for item in data["caches"]], ["标准库", "压缩", "stub"])
        for item in data["caches"]:
            self.assertTrue(Path(item["path"]).is_absolute(), item)
            self.assertGreaterEqual(item["bytes"], 0, item)
        # `--json` 模式 stdout 只留 JSON ✅（人类可读的"共享缓存…"那几行只在非 json 模式出现 ✅）。


if __name__ == "__main__":
    unittest.main()
