"""`importlib.metadata.entry_points(group=...)` 在产物里发现插件（entry_points.txt 也进载荷）。

场景：自定义 site 根里一个普通 dist（带 dist-info/entry_points.txt），应用用 entry_points 枚举，
再 `EntryPoint.load()` 加载插件。载荷只收 METADATA 时这条路是断的（枚举为空）。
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
    "import importlib.metadata\n"
    "\n"
    "\n"
    "def main():\n"
    "    eps = importlib.metadata.entry_points(group='myapp.plugins')\n"
    "    ep = next(iter(eps.select(name='demo')))\n"
    "    print('ep=' + ep.value)\n"
    "    print('result=' + str(ep.load()()))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class EntryPointsTest(unittest.TestCase):

    def test_plugin_entry_point_is_discoverable(self):
        with tempfile.TemporaryDirectory(prefix="cratix_ep_") as tmp:
            root = Path(tmp)
            site = root / "site"
            (site / "pluginpkg").mkdir(parents=True)
            (site / "pluginpkg" / "__init__.py").write_text(
                "def hook():\n    return 'plugin-hooked'\n", encoding="utf-8")
            info = site / "pluginpkg-1.0.dist-info"
            info.mkdir()
            (info / "METADATA").write_text(
                "Metadata-Version: 2.1\nName: pluginpkg\nVersion: 1.0\n", encoding="utf-8")
            (info / "entry_points.txt").write_text(
                "[myapp.plugins]\ndemo = pluginpkg:hook\n", encoding="utf-8")
            proj = root / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "ep"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\ninclude_modules = ["pluginpkg"]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["CRATIX_SITE_PACKAGES"] = str(site)
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = next((proj / "build").rglob("ep_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run_env.pop("CRATIX_SITE_PACKAGES", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=300)
            stdout = run.stdout or ""
            self.assertEqual(run.returncode, 0, stdout + (run.stderr or ""))
            self.assertIn("ep=pluginpkg:hook", stdout)
            self.assertIn("result=plugin-hooked", stdout)


if __name__ == "__main__":
    unittest.main()
