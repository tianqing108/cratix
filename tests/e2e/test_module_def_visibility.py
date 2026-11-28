"""模块体里的 def 必须**按源码位置绑定**：否则模块体调用回退函数/async def 会 NameError。"""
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


GEN = (
    "def gen():\n"
    "    yield 1\n"
    "\n"
    "\n"
    "VALUES = list(gen())\n"
)

ASYNC = (
    "async def af():\n"
    "    return 1\n"
)

DEC = (
    "from contextlib import contextmanager\n"
    "\n"
    "\n"
    "@contextmanager\n"
    "def cm():\n"
    "    yield 'x'\n"
    "\n"
    "\n"
    "with cm() as CMDECIMAL:\n"
    "    pass\n"
)

MAIN = (
    "import app.genmod\n"
    "import app.asyncmod\n"
    "import app.decmod\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('values=' + str(app.genmod.VALUES))\n"
    "    print('async=' + app.asyncmod.af.__name__)\n"
    "    print('dec=' + app.decmod.CMDECIMAL)\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ModuleDefVisibilityTest(unittest.TestCase):

    def test_module_level_defs_visible_at_source_position(self):
        with tempfile.TemporaryDirectory(prefix="cratix_vis_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "genmod.py").write_text(GEN, encoding="utf-8")
            (proj / "app" / "asyncmod.py").write_text(ASYNC, encoding="utf-8")
            (proj / "app" / "decmod.py").write_text(DEC, encoding="utf-8")
            (proj / "app" / "main.py").write_text(MAIN, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "vis"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            exe = next((proj / "build").rglob("vis_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            self.assertIn("values=[1]", run.stdout or "")
            self.assertIn("async=af", run.stdout or "")
            self.assertIn("dec=x", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
