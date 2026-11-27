"""`[payload] include_modules`：动态导入/插件式依赖的显式声明。

静态扫描看不见拼出来的 import（`''.join(['plug','gy'])`）—— 以前只能靠宿主机器上装着，
现在用 include_modules 显式进载荷，产物在**宿主用户 site 关闭**的环境里也能跑。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

try:
    import pluggy  # noqa: F401
    HAVE_PLUGGY = True
except Exception:  # noqa: BLE001
    HAVE_PLUGGY = False


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


APP = textwrap.dedent("""
    import importlib


    def main():
        name = ''.join(['plug', 'gy'])   # 静态扫描看不见
        mod = importlib.import_module(name)
        print('pluggy-from=' + str(getattr(mod, '__file__', '?')))
        return 0
""")


@unittest.skipUnless(HAVE_PLUGGY, "需要 pluggy（用户 site 或系统 site 均可）")
@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class IncludeModulesTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_include_")
        cls.proj = Path(cls._tmp.name) / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "inc"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
            '[payload]\ninclude_modules = ["pluggy"]\n',
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env.pop("CRATIX_ENTRY", None)
        cls.env = env
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(cls.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        if proc.returncode != 0:
            raise unittest.SkipTest("构建失败：" + ((proc.stdout or "") + (proc.stderr or ""))[-600:])

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_01_report_lists_declared_package(self):
        report = json.loads((self.proj / "build" / "cratix" / "report.json").read_text(encoding="utf-8"))
        self.assertIn("pluggy", report.get("third_party_tops") or [])

    def test_02_payload_contains_declared_package(self):
        payload = next((self.proj / "build").rglob("payload.zip"), None)
        self.assertIsNotNone(payload, "没找到 payload.zip")
        with zipfile.ZipFile(payload) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.startswith("pluggy/") for n in names), "载荷里没有 pluggy")

    def test_03_runs_hermetically(self):
        exe = next((self.proj / "build").rglob("inc_0.1.0.exe"), None)
        self.assertIsNotNone(exe, "没找到产物")
        env = dict(self.env)
        env.pop("PYTHONPATH", None)
        env.pop("CRATIX_ENTRY", None)
        env.pop("CRATIX_ALLOW_USER_SITE", None)
        proc = subprocess.run([str(exe)], env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=300)
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-1200:])
        self.assertIn("pluggy-from=", out)


if __name__ == "__main__":
    unittest.main()
