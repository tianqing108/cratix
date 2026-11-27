"""长路径（>260）构建：能构建出来，但必须**响亮警告**产物无法启动。"""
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
class LongPathBuildTest(unittest.TestCase):

    def test_long_path_builds_with_maxpath_warning(self):
        with tempfile.TemporaryDirectory(prefix="cratix_long_") as tmp:
            base = Path(tmp)
            deep = base
            for i in range(12):
                deep = deep / ("segment_%02d_padding" % i)
            proj = deep / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text("def main():\n    return 0\n", encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "lp"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            self.assertGreater(len(str(proj / "build" / "public" / "lp_0.1.0.exe")), 260)
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", str(proj / "cratix.toml")],
                cwd=str(base), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            self.assertIn("超过 Windows MAX_PATH", out)
            self.assertIn("WinError 206", out)
            self.assertTrue((proj / "build" / "public" / "lp_0.1.0.exe").is_file())


if __name__ == "__main__":
    unittest.main()
