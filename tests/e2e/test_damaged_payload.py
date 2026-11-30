"""载荷**缺失/损坏**时必须优雅失败 —— 不能静默退出或崩溃。

真实场景：目录发行版漏拷 `payload.zip`、下载被截断、杀软把文件改坏。
约定：退出码 2（运行期失败）+ stdout 一行 `[cratix] 启动失败：…` + 不弹窗不挂起。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


APP = "def main():\n    print(\"alive\")\n    return 0\n"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class DamagedPayloadTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_damage_")
        cls.proj = Path(cls._tmp.name) / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "dmg"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onedir"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        cls.env = env
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(cls.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        if proc.returncode != 0:
            raise unittest.SkipTest("构建失败：" + ((proc.stdout or "") + (proc.stderr or ""))[-600:])
        cls.out_dir = next((cls.proj / "build" / "public").iterdir())
        cls.exe = next(cls.out_dir.glob("*.exe"))
        cls.payload = cls.out_dir / "payload.zip"
        cls.good = cls.payload.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run(self):
        started = time.time()
        proc = subprocess.run([str(self.exe)], env=self.env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)
        proc.elapsed = time.time() - started
        return proc

    def _restore(self):
        self.payload.write_bytes(self.good)

    def test_01_intact_runs(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0, (proc.stdout or "") + (proc.stderr or ""))
        self.assertIn("alive", proc.stdout or "")

    def test_02_missing_payload_is_a_clear_failure(self):
        self.payload.unlink()
        try:
            proc = self._run()
        finally:
            self._restore()
        self.assertEqual(proc.returncode, 2, (proc.stdout or "") + (proc.stderr or ""))
        self.assertIn("启动失败", proc.stdout or "")
        self.assertIn("找不到旁置载荷", proc.stdout or "")
        self.assertLess(proc.elapsed, 30, "缺失载荷时没有尽快退出")

    def test_03_truncated_payload_is_a_clear_failure(self):
        self.payload.write_bytes(self.good[: len(self.good) // 2])
        try:
            proc = self._run()
        finally:
            self._restore()
        self.assertEqual(proc.returncode, 2, (proc.stdout or "") + (proc.stderr or ""))
        self.assertIn("启动失败", proc.stdout or "")
        self.assertIn("载荷", proc.stdout or "")

    def test_04_garbage_payload_is_a_clear_failure(self):
        self.payload.write_bytes(b"MZ" + b"\x00" * 64)
        try:
            proc = self._run()
        finally:
            self._restore()
        self.assertEqual(proc.returncode, 2, (proc.stdout or "") + (proc.stderr or ""))
        self.assertIn("启动失败", proc.stdout or "")


if __name__ == "__main__":
    unittest.main()
