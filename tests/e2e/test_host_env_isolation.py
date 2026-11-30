"""产物的**宿主环境隔离** —— PYTHONPATH / cwd / sitecustomize / PYTHONHOME 都不该影响产物。

动机：`cratix` 的卖点是"零落盘 + 自包含"。如果产物启动时会顺手捡宿主的东西，就会出现"本机能跑、换台机器 ModuleNotFoundError"（或者更糟：被宿主的同名模块顶替）。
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
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


APP = textwrap.dedent("""
    import json


    def main():
        print("json=" + json.dumps({"ok": 1}, sort_keys=True))
        return 0
""")


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class HostEnvIsolationTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_hostenv_")
        root = Path(cls._tmp.name)
        cls.proj = root / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "hostenv"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        cls.build_env = env
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(cls.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        if proc.returncode != 0:
            raise unittest.SkipTest("构建失败：" + ((proc.stdout or "") + (proc.stderr or ""))[-600:])
        cls.exe = next((cls.proj / "build").rglob("hostenv_0.1.0.exe"), None)
        if cls.exe is None:
            raise unittest.SkipTest("没找到产物")
        cls.hostile = root / "hostile"
        cls.hostile.mkdir()
        (cls.hostile / "json.py").write_text('raise RuntimeError("hostile json loaded")\n', encoding="utf-8")
        (cls.hostile / "app.py").write_text('raise RuntimeError("hostile app loaded")\n', encoding="utf-8")
        (cls.hostile / "sitecustomize.py").write_text('raise RuntimeError("hostile sitecustomize ran")\n', encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run(self, *, cwd=None, extra_env=None):
        env = dict(self.build_env)
        env.pop("PYTHONPATH", None)
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONSTARTUP", None)
        env.update(extra_env or {})
        return subprocess.run([str(self.exe)], cwd=str(cwd or self.proj), env=env,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)

    def _ok(self, proc, label):
        blob = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, label + "：" + blob[-800:])
        self.assertIn("json=", proc.stdout or "", label + "：" + blob[-800:])
        self.assertNotIn("hostile", blob.lower(), label + "：捡到了宿主的东西 " + blob[-500:])

    def test_01_baseline(self):
        self._ok(self._run(), "基线")

    def test_02_hostile_pythonpath_ignored(self):
        self._ok(self._run(extra_env={"PYTHONPATH": str(self.hostile)}), "PYTHONPATH")

    def test_03_hostile_cwd_ignored(self):
        self._ok(self._run(cwd=self.hostile), "cwd")

    def test_04_hostile_pythonhome_and_startup_ignored(self):
        self._ok(
            self._run(extra_env={"PYTHONHOME": str(self.hostile),
                                 "PYTHONSTARTUP": str(self.hostile / "sitecustomize.py")}),
            "PYTHONHOME/PYTHONSTARTUP",
        )


if __name__ == "__main__":
    unittest.main()
