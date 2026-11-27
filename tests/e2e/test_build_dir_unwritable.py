"""构建目录不可写：要中文错误，不是 PermissionError traceback。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class UnwritableBuildDirTest(unittest.TestCase):

    def test_build_dir_blocked_by_file(self):
        # 用**普通文件**占住 build/ 模拟不可写（不碰 ACL，任何机器都能跑）
        with tempfile.TemporaryDirectory(prefix="cratix_ro_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text("def main():\n    return 0\n", encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "ro"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            (proj / "build").write_text("not a directory", encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=600,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 1, out[-1200:])
            self.assertIn("构建目录不可写", out)
            self.assertIn("只读源码目录", out)
            self.assertNotIn("Traceback (most recent call last)", out)


if __name__ == "__main__":
    unittest.main()
