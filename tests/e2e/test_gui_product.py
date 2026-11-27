"""GUI 产物（`console = false`）的行为：退出码 / 输出 / 错误日志 / verify --no-console。

以前只测过 console=true 的产物；“没有控制台”这条路径（失败弹窗、日志落盘、自动化验收）没覆盖。
注意：**PowerShell 不等待 GUI 子进程**（`& exe` 的 $LASTEXITCODE 不可信）—— 这里用 Python subprocess。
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
    "def boom():\n"
    "    raise ValueError('gui-boom')\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('gui-print', flush=True)\n"
    "    return 3\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class GuiProductTest(unittest.TestCase):

    def test_console_false_exit_codes_and_error_log(self):
        with tempfile.TemporaryDirectory(prefix="cratix_gui_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "gui"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = false\n\n'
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
            exe = next((proj / "build").rglob("gui_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)

            ok = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(ok.returncode, 3, (ok.stdout or "") + (ok.stderr or ""))
            self.assertIn("gui-print", ok.stdout or "")

            boom_env = dict(run_env)
            boom_env["CRATIX_ENTRY"] = "app.main:boom"
            boom_env["CRATIX_NO_ERRORBOX"] = "1"  # 自动化：别弹 MessageBox
            boom = subprocess.run([str(exe)], env=boom_env, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=120)
            blob = (boom.stdout or "") + (boom.stderr or "")
            self.assertEqual(boom.returncode, 4, blob[-800:])
            self.assertIn("ValueError: gui-boom", blob)
            log = exe.parent / "stub_error.log"
            self.assertTrue(log.is_file(), "GUI 失败应落盘 stub_error.log")
            self.assertIn("gui-boom", log.read_text(encoding="utf-8", errors="replace"))

            verify = subprocess.run(
                [sys.executable, "-m", "cratix", "verify", "--exe", str(exe), "--no-console"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            vout = (verify.stdout or "") + (verify.stderr or "")
            self.assertEqual(verify.returncode, 0, vout[-1200:])


if __name__ == "__main__":
    unittest.main()
