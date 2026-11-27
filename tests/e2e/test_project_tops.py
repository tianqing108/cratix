"""`project_tops`（项目自有顶层包）与站点同名包冲突时的优先级。

场景：第三方包 depmod `import mytop`，站点里也有 `mytop`（VALUE=site），项目根下也有（VALUE=project）。
正确语义：项目版本优先（等同 sys.path 顺序），站点同名包不能覆盖项目条目。
旧行为：站点版本被收进来并覆盖项目条目 -> 产物打印 dep-site。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ProjectTopsTest(unittest.TestCase):

    def test_project_top_shadows_site_package(self):
        with tempfile.TemporaryDirectory(prefix="cratix_tops_") as tmp:
            root = Path(tmp)
            site = root / "site"
            (site / "depmod").mkdir(parents=True)
            (site / "mytop").mkdir(parents=True)
            (site / "depmod" / "__init__.py").write_text(
                "import mytop\nVALUE = 'dep-' + mytop.VALUE\n", encoding="utf-8"
            )
            (site / "mytop" / "__init__.py").write_text("VALUE = 'site'\n", encoding="utf-8")
            proj = root / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "mytop").mkdir()
            (proj / "mytop" / "__init__.py").write_text("VALUE = 'project'\n", encoding="utf-8")
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(
                "import depmod\n\n\ndef main():\n    print('value=' + depmod.VALUE)\n    return 0\n",
                encoding="utf-8",
            )
            (proj / "cratix.toml").write_text(
                '[project]\nname = "tops"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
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
            exe = next((proj / "build").rglob("tops_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            with zipfile.ZipFile(exe) as zf:
                names = zf.namelist()
            self.assertIn("mytop/__init__.pyc", names, "项目顶层包必须进载荷")
            self.assertIn("depmod/__init__.pyc", names)

            run_env = dict(env)
            for key in ("PYTHONPATH", "CRATIX_SITE_PACKAGES"):
                run_env.pop(key, None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            self.assertIn("value=dep-project", run.stdout or "")
            self.assertNotIn("dep-site", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
