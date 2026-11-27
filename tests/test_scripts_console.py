"""脚本在中文 Windows 控制台（GBK / cp936）下打印 ✅ 不能崩。

真 bug：python scripts/check.py --full 会起子进程跑探针/克隆自检，它们直接 print ✅ ->
子进程 stdout 是 cp936 -> UnicodeEncodeError -> 门里“探针 FAIL / 克隆自检 FAIL”（实际是脚本自己崩了）。
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class ScriptsConsoleTest(unittest.TestCase):

    def test_gate_child_env_forces_utf8(self):
        """check.py 给子进程的环境必须带 PYTHONIOENCODING=utf-8。"""
        path = ROOT / "scripts" / "check.py"
        spec = importlib.util.spec_from_file_location("cratix_check_script", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module._env().get("PYTHONIOENCODING"), "utf-8")

    def test_emoji_scripts_switch_stream_to_utf8(self):
        """会**打印** ✅/❌ 的脚本必须先 reconfigure 成 UTF-8（否则 cp936 控制台崩）。"""
        for name in ("check.py", "check_clone.py", "probe_package.py", "coverage_report.py"):
            text = (ROOT / "scripts" / name).read_text(encoding="utf-8", errors="replace")
            self.assertIn("reconfigure", text, name)

    def test_probe_survives_gbk_console(self):
        """探针在 cp936 控制台下也要跑完并正常打印汇总行（不是 UnicodeEncodeError）。"""
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "cp936"
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "scripts/probe_package.py", "--package", "pluggy",
             "--limit", "2", "--batch", "5", "--strict"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-1200:])
        self.assertNotIn("UnicodeEncodeError", out)
        self.assertIn("合计", out)


if __name__ == "__main__":
    unittest.main()
