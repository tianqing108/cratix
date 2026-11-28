"""AOT 类与标准库协议：`dataclasses` / `copy` / `deepcopy` / `__dict__` / 继承内置类。"""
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
    "import copy\n"
    "import dataclasses\n"
    "\n"
    "\n"
    "@dataclasses.dataclass\n"
    "class P:\n"
    "    x: int\n"
    "    y: int = 0\n"
    "\n"
    "\n"
    "class L(list):\n"
    "    pass\n"
    "\n"
    "\n"
    "def main():\n"
    "    p = P(1, 2)\n"
    "    q = copy.copy(p)\n"
    "    r = copy.deepcopy(p)\n"
    "    print('copy=' + str((q.x, q.y)))\n"
    "    print('deep=' + str((r.x, r.y, r is not p)))\n"
    "    print('eq=' + str(p == P(1, 2)))\n"
    "    print('repr=' + repr(p))\n"
    "    print('dict=' + str(sorted(p.__dict__)))\n"
    "    print('list=' + str(L([1, 2])))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StdlibClassProtocolsTest(unittest.TestCase):

    def test_dataclass_and_copy_work_aot(self):
        with tempfile.TemporaryDirectory(prefix="cratix_dc_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "dc"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            exe = next((proj / "build").rglob("dc_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            self.assertIn("copy=(1, 2)", run.stdout or "")
            self.assertIn("deep=(1, 2, True)", run.stdout or "")
            self.assertIn("eq=True", run.stdout or "")
            self.assertIn("repr=P(x=1, y=2)", run.stdout or "")
            self.assertIn("dict=['x', 'y']", run.stdout or "")
            self.assertIn("list=[1, 2]", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
