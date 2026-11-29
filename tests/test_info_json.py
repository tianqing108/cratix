"""`cratix info --json` ✅ —— 配置/工具链/上次构建摘要的机器可读输出 ✅。"""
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

CONFIG = (
    '[project]\nname = "infoproj"\nversion = "1.2.3"\nentry = "app.main:main"\n\n'
    '[build]\ntargets = ["onedir"]\nconsole = false\njobs = 2\n\n'
    '[compiler]\nbackend = "aot"\nprobe = "off"\nstrict_aot = true\n\n'
    '[payload]\nexclude_packages = ["tkinter"]\n'
)


class InfoJsonTest(unittest.TestCase):

    def test_info_json_is_parseable(self):
        with tempfile.TemporaryDirectory(prefix="cratix_info_") as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            (root / "app" / "__init__.py").write_text("", encoding="utf-8")
            (root / "app" / "main.py").write_text("def main():\n    return 0\n", encoding="utf-8")
            (root / "cratix.toml").write_text(CONFIG, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "info", "--json"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            data = json.loads(proc.stdout)
            self.assertEqual(data["product"], {"name": "infoproj", "version": "1.2.3"})
            self.assertEqual(data["entry"], "app.main:main")
            self.assertEqual(data["targets"], ["onedir"])
            self.assertEqual(data["backend"], "aot")
            self.assertFalse(data["console"])
            self.assertEqual(data["jobs"], 2)
            self.assertTrue(data["strict_aot"])
            self.assertIn("tkinter", data["policy"]["exclude_packages"])
            self.assertIn("python", data["toolchain"])
            self.assertIsNone(data["last_build"])

    def test_missing_config_still_reports_usage_error(self):
        with tempfile.TemporaryDirectory(prefix="cratix_info2_") as tmp:
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "info", "--json"],
                cwd=tmp, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=120,
            )
            self.assertEqual(proc.returncode, 3, proc.stdout + proc.stderr)
            self.assertIn("cratix.toml", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
