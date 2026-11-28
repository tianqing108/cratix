"""控制流里的回退 def（`if ...: def gen(): yield`）也要在语句位置绑定，模块仍可 AOT。"""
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


APP = (
    "import sys\n"
    "from contextlib import contextmanager\n"
    "\n"
    "\n"
    "if sys.platform.startswith('win'):\n"
    "    def gen():\n"
    "        yield 1\n"
    "else:\n"
    "    def gen():\n"
    "        yield 2\n"
    "\n"
    "\n"
    "if sys.platform.startswith('win'):\n"
    "    @contextmanager\n"
    "    def cm():\n"
    "        yield 'w'\n"
    "else:\n"
    "    @contextmanager\n"
    "    def cm():\n"
    "        yield 'o'\n"
    "\n"
    "\n"
    "VALUES = list(gen())\n"
    "with cm() as C:\n"
    "    pass\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('values=' + str(VALUES))\n"
    "    print('c=' + C)\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ControlFlowDefFallbackTest(unittest.TestCase):

    def test_control_flow_fallback_def_stays_aot(self):
        with tempfile.TemporaryDirectory(prefix="cratix_cf_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "cf"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            # 模块仍走 AOT（只有两个回退 def，不是整模块回退）
            self.assertIn("模块：AOT 1", out)
            exe = next((proj / "build").rglob("cf_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            self.assertIn("values=[1]", run.stdout or "")
            self.assertIn("c=w", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
