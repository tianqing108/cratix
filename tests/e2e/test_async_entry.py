"""async def 直接当入口：明确报错（不再静默退出 0）。

旧口径：入口返回协程对象 -> 返回值不是 int -> 被忽略 -> 进程退出 0（只在 stderr 留
"coroutine was never awaited" 警告）。CI 里就是假绿。
"""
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
    "import asyncio\n"
    "\n"
    "\n"
    "async def _run():\n"
    "    await asyncio.sleep(0)\n"
    "    print('async-work-done')\n"
    "    return 7\n"
    "\n"
    "\n"
    "async def main_async():\n"
    "    return await _run()\n"
    "\n"
    "\n"
    "def main():\n"
    "    return asyncio.run(_run())\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class AsyncEntryTest(unittest.TestCase):

    def test_async_entry_fails_clearly_sync_wrapper_works(self):
        with tempfile.TemporaryDirectory(prefix="cratix_async_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "asd"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = next((proj / "build").rglob("asd_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)

            ok = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(ok.returncode, 7, (ok.stdout or "") + (ok.stderr or ""))
            self.assertIn("async-work-done", ok.stdout or "")

            bad_env = dict(run_env)
            bad_env["CRATIX_ENTRY"] = "app.main:main_async"
            bad = subprocess.run([str(exe)], env=bad_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (bad.stdout or "") + (bad.stderr or "")
            self.assertEqual(bad.returncode, 3, blob[-800:])
            self.assertIn("协程", blob)
            self.assertIn("asyncio.run", blob)


if __name__ == "__main__":
    unittest.main()
