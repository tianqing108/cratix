"""崩溃前 stdout 必须被冲掉（否则用户 print 的上下文全丢）。

旧行为：入口抛异常 -> stub 直接 return 4、跳过 Py_FinalizeEx -> 缓冲的 print 丢失，
崩溃日志里只剩 traceback，看不到“崩之前发生了什么”。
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
    "import sys\n"
    "\n"
    "\n"
    "def boom_unflushed():\n"
    "    print('before-crash')          # 故意不 flush\n"
    "    sys.stdout.write('partial-line')\n"
    "    raise ValueError('kaboom')\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('normal-line')\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class CrashOutputTest(unittest.TestCase):

    def test_flush_before_crash_exit(self):
        with tempfile.TemporaryDirectory(prefix="cratix_flush_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "fl"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            exe = next((proj / "build").rglob("fl_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)

            bad_env = dict(run_env)
            bad_env["CRATIX_ENTRY"] = "app.main:boom_unflushed"
            bad = subprocess.run([str(exe)], env=bad_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            stdout = bad.stdout or ""
            stderr = bad.stderr or ""
            self.assertEqual(bad.returncode, 4, stdout + stderr)
            self.assertIn("before-crash", stdout)
            self.assertIn("partial-line", stdout)
            self.assertIn("ValueError: kaboom", stderr)


if __name__ == "__main__":
    unittest.main()
