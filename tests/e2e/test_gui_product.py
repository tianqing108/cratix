"""GUI 产物（`console = false`）的行为：退出码 / 输出 / 错误日志 / verify --no-console。

以前只测过 console=true 的产物；“没有控制台”这条路径（失败弹窗、日志落盘、自动化验收）没覆盖。
注意：**PowerShell 不等待 GUI 子进程**（`& exe` 的 $LASTEXITCODE 不可信）—— 这里用 Python subprocess。
"""
from __future__ import annotations

import os
import shutil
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

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_gui_")
        cls.root = Path(cls._tmp.name)
        cls.proj = cls.root / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "gui"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = false\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        cls.env = dict(os.environ)
        cls.env["PYTHONPATH"] = str(SRC) + os.pathsep + cls.env.get("PYTHONPATH", "")
        cls.env.pop("CRATIX_ENTRY", None)
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(cls.proj), env=cls.env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            raise unittest.SkipTest("构建失败：" + out[-600:])
        cls.exe = next((cls.proj / "build").rglob("gui_0.1.0.exe"), None)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run(self, extra_env=None):
        env = dict(self.env)
        env.pop("PYTHONPATH", None)
        env.update(extra_env or {})
        return subprocess.run([str(self.exe)], env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)

    def test_01_exit_codes_and_verify_no_console(self):
        self.assertIsNotNone(self.exe, "没找到产物")
        ok = self._run()
        self.assertEqual(ok.returncode, 3, (ok.stdout or "") + (ok.stderr or ""))
        self.assertIn("gui-print", ok.stdout or "")

        boom = self._run({"CRATIX_ENTRY": "app.main:boom", "CRATIX_NO_ERRORBOX": "1"})
        blob = (boom.stdout or "") + (boom.stderr or "")
        self.assertEqual(boom.returncode, 4, blob[-800:])
        self.assertIn("ValueError: gui-boom", blob)
        log = self.exe.parent / "stub_error.log"
        self.assertTrue(log.is_file(), "GUI 失败应落盘 stub_error.log")
        self.assertIn("gui-boom", log.read_text(encoding="utf-8", errors="replace"))

        verify = subprocess.run(
            [sys.executable, "-m", "cratix", "verify", "--exe", str(self.exe), "--no-console"],
            cwd=str(self.proj), env=self.env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )
        vout = (verify.stdout or "") + (verify.stderr or "")
        self.assertEqual(verify.returncode, 0, vout[-1200:])

    def test_02_error_log_falls_back_to_temp_when_exe_dir_readonly(self):
        self.assertIsNotNone(self.exe, "没找到产物")
        exe_dir = self.exe.parent
        log = exe_dir / "stub_error.log"
        idle = Path(tempfile.gettempdir()) / "cratix_gui_stub_error.log"
        shutil.rmtree(idle, ignore_errors=True)
        # **模拟只读 exe 目录**：让 stub_error.log 是个目录（打开必然失败），不碰 ACL。
        if log.is_file():
            log.unlink()
        log.mkdir(parents=True, exist_ok=True)
        try:
            boom = self._run({"CRATIX_ENTRY": "app.main:boom", "CRATIX_NO_ERRORBOX": "1"})
            self.assertEqual(boom.returncode, 4, (boom.stdout or "") + (boom.stderr or ""))
            fallback = Path(tempfile.gettempdir()) / "cratix_gui_0.1.0_stub_error.log"
            self.assertTrue(fallback.is_file(), "exe 目录不可写时应回退到 %TEMP%")
            self.assertIn("gui-boom", fallback.read_text(encoding="utf-8", errors="replace"))
        finally:
            shutil.rmtree(log, ignore_errors=True)
            fallback = Path(tempfile.gettempdir()) / "cratix_gui_0.1.0_stub_error.log"
            fallback.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
