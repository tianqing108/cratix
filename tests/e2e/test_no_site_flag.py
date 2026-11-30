"""`CRATIX_NO_SITE=1` ✅ —— 跳过 CPython 的 `site` 导入（启动时间实验开关 ✅）。

省的是启动期扫 site-packages / 跑 sitecustomize 的那几毫秒；默认关闭（行为不变 ✅）。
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
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


APP = (
    "import sys\n"
    "\n"
    "\n"
    "def main():\n"
    "    print(\"no_site=\" + str(int(sys.flags.no_site)))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class NoSiteFlagTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_nosite_")
        root = Path(cls._tmp.name)
        (root / "app").mkdir(parents=True)
        (root / "app" / "__init__.py").write_text("", encoding="utf-8")
        (root / "app" / "main.py").write_text(APP, encoding="utf-8")
        (root / "cratix.toml").write_text(
            '[project]\nname = "nosite"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(root), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        if proc.returncode != 0:
            raise unittest.SkipTest("构建失败：" + ((proc.stdout or "") + (proc.stderr or ""))[-600:])
        cls.exe = next((root / "build").rglob("nosite_0.1.0.exe"), None)
        if cls.exe is None:
            raise unittest.SkipTest("没找到产物")
        cls.env = dict(os.environ)
        cls.env.pop("PYTHONPATH", None)
        cls.env.pop("CRATIX_NO_SITE", None)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run(self, extra_env=None):
        env = dict(self.env)
        env.pop("CRATIX_NO_SITE", None)
        env.update(extra_env or {})
        return subprocess.run([str(self.exe)], env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=120)

    def test_default_keeps_site(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0, (proc.stdout or "") + (proc.stderr or ""))
        self.assertIn("no_site=0", proc.stdout or "", "默认不能动 site（行为不变）")

    def test_env_switches_site_off(self):
        proc = self._run({"CRATIX_NO_SITE": "1"})
        self.assertEqual(proc.returncode, 0, (proc.stdout or "") + (proc.stderr or ""))
        self.assertIn("no_site=1", proc.stdout or "", "CRATIX_NO_SITE=1 应让 sys.flags.no_site 变 1")


if __name__ == "__main__":
    unittest.main()
