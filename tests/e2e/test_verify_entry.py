"""`cratix verify --entry` 的端到端测试（跑应用真实入口）。

默认的 verify 只跑内置冒烟入口，所以应用入口坏掉也能 PASS；--entry 必须能抓到：
1. 入口正常 -> PASS；
2. 入口抛异常 -> FAIL（退出码非 0）。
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
    vswhere = Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe")
    return vswhere.exists()


OK_SRC = textwrap.dedent('''
    def main():
        print('ok-entry')
        return 0
''')

BAD_SRC = textwrap.dedent('''
    def main():
        raise RuntimeError('boom-from-entry')
''')


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class VerifyEntryTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_ventry_")
        cls.proj = Path(cls._tmp.name) / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text('"""app"""\n', encoding="utf-8")
        (cls.proj / "app" / "ok.py").write_text(OK_SRC, encoding="utf-8")
        (cls.proj / "app" / "bad.py").write_text(BAD_SRC, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "ventry"\nversion = "0.1.0"\nentry = "app.ok:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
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
            raise unittest.SkipTest("构建失败：" + (proc.stdout or "")[-500:])

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _verify(self, extra_env=None):
        env = dict(self.env)
        env.pop("CRATIX_ENTRY", None)
        env.update(extra_env or {})
        return subprocess.run(
            [sys.executable, "-m", "cratix", "verify", "--config", "cratix.toml", "--entry"],
            cwd=str(self.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )

    def test_01_ok_entry_passes(self):
        proc = self._verify()
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-1200:])
        self.assertIn("ok-entry", out)
        self.assertIn("PASS", out)

    def test_02_bad_entry_fails(self):
        # **改成坏入口后重新构建**（sanitized_env 会过滤掉外部 CRATIX_ENTRY，所以不能靠环境变量）
        config = self.proj / "cratix.toml"
        text = config.read_text(encoding="utf-8").replace("app.ok:main", "app.bad:main")
        config.write_text(text, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(self.proj), env=self.env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        self.assertEqual(proc.returncode, 0, (proc.stdout or "")[-800:])
        proc = self._verify({"CRATIX_NO_ERRORBOX": "1"})
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertNotEqual(proc.returncode, 0, out[-1200:])
        self.assertIn("FAIL", out)
        self.assertIn("boom-from-entry", out)


    # **发行/CI 场景** ✅：拿到一个现成 exe ✅（没有 cratix.toml）也要能验 ✅。
    # 以前无条件 load_config ✅ -> 被“找不到 cratix.toml”挡住 ✅。
    def test_03_explicit_exe_without_config(self):
        exe = next((self.proj / "build").rglob("ventry_0.1.0.exe"), None)
        self.assertIsNotNone(exe, "没找到 onefile 产物")
        with tempfile.TemporaryDirectory(prefix="cratix_nocfg_") as tmp:
            env = dict(self.env)
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "verify", "--exe", str(exe)],
                cwd=tmp, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=600,
            )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-1200:])
        self.assertIn("PASS", out)

    def test_04_no_config_and_no_exe_is_usage_error(self):
        with tempfile.TemporaryDirectory(prefix="cratix_nocfg2_") as tmp:
            env = dict(self.env)
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "verify"],
                cwd=tmp, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 3, out[-1200:])
        self.assertIn("cratix.toml", out)


if __name__ == "__main__":
    unittest.main()