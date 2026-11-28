"""AOT 异常提示：未捕获路径补 `cratix AOT: 模块:函数` 备注 ✅。"""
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
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


MAIN = (
    "def inner():\n"
    "    raise ValueError('boom')\n"
    "\n"
    "\n"
    "def outer():\n"
    "    inner()\n"
    "\n"
    "\n"
    "def local_handled():\n"
    "    notes = []\n"
    "    try:\n"
    "        raise ValueError('local')\n"
    "    except ValueError as exc:\n"
    "        notes = list(getattr(exc, '__notes__', []))\n"
    "    return notes\n"
    "\n"
    "\n"
    "def main():\n"
    "    notes = []\n"
    "    try:\n"
    "        outer()\n"
    "    except ValueError as exc:\n"
    "        notes = list(getattr(exc, '__notes__', []))\n"
    "    print('count=' + str(len(notes)))\n"
    "    for note in notes:\n"
    "        print('note=' + note)\n"
    "    print('local=' + str(local_handled()))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class AotExceptionNotesTest(unittest.TestCase):

    def test_uncaught_chain_gets_notes(self):
        with tempfile.TemporaryDirectory(prefix="cratix_notes_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(MAIN, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "notes"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            exe = next((proj / "build").rglob("notes_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            self.assertIn("count=2", run.stdout or "", blob)
            self.assertIn("cratix AOT: app.main:inner", run.stdout or "", blob)
            self.assertIn("cratix AOT: app.main:outer", run.stdout or "", blob)
            self.assertIn("local=[]", run.stdout or "", blob)


if __name__ == "__main__":
    unittest.main()
