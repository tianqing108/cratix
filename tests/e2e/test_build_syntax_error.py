"""项目模块语法错误：构建失败信息要**直接带行号**（不用再跑 explain）。"""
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
class SyntaxErrorBuildTest(unittest.TestCase):

    def test_build_reports_syntax_line(self):
        with tempfile.TemporaryDirectory(prefix="cratix_syn_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "bad.py").write_text("def broken(:\n    return 1\n", encoding="utf-8")
            (proj / "app" / "main.py").write_text("import app.bad\n\n\ndef main():\n    return 0\n", encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "syn"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 1, out[-1200:])
            self.assertIn("app/bad.py（第 1 行：invalid syntax）", out)
            self.assertIn("cratix explain", out)


if __name__ == "__main__":
    unittest.main()
