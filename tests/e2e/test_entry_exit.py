"""入口的**退出码语义**（以前恒为 0，入口返回 1 也算“成功”）。

CPython 顶层语义：
- 入口返回 int -> 进程退出码；
- `raise SystemExit(code)` -> None 是 0 / int 是该值 / 其他打印后 1；
- 其他异常 -> 4（启动失败，GUI 弹窗，自动化用 CRATIX_NO_ERRORBOX 关掉）。

`cratix verify --entry` 就靠这个判成败：入口返回非 0 必须 FAIL。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


APP = textwrap.dedent("""
    def ret3():
        print('returning 3')
        return 3

    def ok():
        print('ok-none')
        return None

    def ex5():
        raise SystemExit(5)

    def exmsg():
        raise SystemExit('bye-msg')

    def exnone():
        print('before-none')
        raise SystemExit(None)

    def boom():
        raise RuntimeError('boom-from-entry')


    def main():
        return ret3()
""")


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class EntryExitCodeTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_exit_")
        cls.proj = Path(cls._tmp.name) / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "exitc"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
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
            raise unittest.SkipTest("构建失败：" + ((proc.stdout or "") + (proc.stderr or ""))[-500:])
        cls.exe = next((cls.proj / "build").rglob("exitc_0.1.0.exe"), None)
        if cls.exe is None:
            raise unittest.SkipTest("没找到产物")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run(self, attr):
        env = dict(self.env)
        env.pop("CRATIX_ENTRY", None)
        env.pop("CRATIX_DEBUG", None)
        env["CRATIX_NO_ERRORBOX"] = "1"
        env["CRATIX_ENTRY"] = "app.main:" + attr
        return subprocess.run(
            [str(self.exe)], env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )

    def test_01_entry_returns_int_is_exit_code(self):
        proc = self._run("ret3")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 3, out[-800:])
        self.assertIn("returning 3", proc.stdout or "")

    def test_02_entry_returns_none_is_zero(self):
        proc = self._run("ok")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-800:])
        self.assertIn("ok-none", proc.stdout or "")

    def test_03_system_exit_int(self):
        proc = self._run("ex5")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 5, out[-800:])

    def test_04_system_exit_none(self):
        proc = self._run("exnone")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-800:])
        self.assertIn("before-none", proc.stdout or "")

    def test_05_system_exit_message(self):
        proc = self._run("exmsg")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 1, out[-800:])
        self.assertIn("bye-msg", out)

    def test_06_other_exception_is_exit_4(self):
        proc = self._run("boom")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 4, out[-800:])

    def test_07_verify_entry_catches_nonzero_return(self):
        # 配置里的入口 main() 返回 3 -> verify --entry 必须 FAIL（退出码 2）
        env = dict(self.env)
        env.pop("CRATIX_ENTRY", None)
        env["CRATIX_NO_ERRORBOX"] = "1"
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "verify", "--config", "cratix.toml", "--entry"],
            cwd=str(self.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=600,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 2, out[-1200:])
        self.assertIn("FAIL", out)
        self.assertIn("returning 3", out)


if __name__ == "__main__":
    unittest.main()
