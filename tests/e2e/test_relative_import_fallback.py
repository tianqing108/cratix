"""包上下文：回退函数里的相对导入（`from . import helper`）要能解析。"""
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


UTIL = (
    "from . import helper\n"
    "\n"
    "\n"
    "def gen():\n"
    "    yield helper.VALUE\n"
)

MAIN = (
    "from app.util import gen\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('value=' + str(next(gen())))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class RelativeImportFallbackTest(unittest.TestCase):

    def test_fallback_relative_import_works(self):
        with tempfile.TemporaryDirectory(prefix="cratix_relimp_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "helper.py").write_text("VALUE = 42\n", encoding="utf-8")
            (proj / "app" / "util.py").write_text(UTIL, encoding="utf-8")
            (proj / "app" / "main.py").write_text(MAIN, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "relimp"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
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
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = next((proj / "build").rglob("relimp_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            self.assertIn("value=42", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
