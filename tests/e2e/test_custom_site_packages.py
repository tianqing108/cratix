"""`CRATIX_SITE_PACKAGES`（可多根）+ 第三方**包数据文件**。

两个一起测的原因：
- 自定义 site 根是文档里的逃生口，但之前没有端到端覆盖；
- 包数据（`Path(__file__).with_name("data.txt")` 这类）是 certifi/词表类包的真实形态，
  必须能从载荷里读出来（VFS 把 exe 下的虚拟路径映射回 zip 条目）。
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


FAKEDATA_INIT = textwrap.dedent("""
    from pathlib import Path

    DATA = (Path(__file__).with_name('data.txt')).read_text(encoding='utf-8')
""")

APP = textwrap.dedent("""
    import fakedata
    import othermod


    def main():
        print('data=' + fakedata.DATA.strip())
        print('other=' + othermod.VALUE)
        return 0
""")


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class CustomSitePackagesTest(unittest.TestCase):

    def test_two_site_roots_and_package_data(self):
        with tempfile.TemporaryDirectory(prefix="cratix_sites_") as tmp:
            root = Path(tmp)
            site_a = root / "siteA"
            site_b = root / "siteB"
            (site_a / "fakedata").mkdir(parents=True)
            (site_a / "fakedata" / "__init__.py").write_text(FAKEDATA_INIT, encoding="utf-8")
            (site_a / "fakedata" / "data.txt").write_text("hello-data\n", encoding="utf-8")
            site_b.mkdir()
            (site_b / "othermod.py").write_text("VALUE = 'other-root'\n", encoding="utf-8")

            proj = root / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "sites"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["CRATIX_SITE_PACKAGES"] = str(site_a) + os.pathsep + str(site_b)
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = next((proj / "build").rglob("sites_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("CRATIX_SITE_PACKAGES", None)  # 运行期不靠宿主 site：依赖必须来自载荷
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=300)
            stdout = run.stdout or ""
            self.assertEqual(run.returncode, 0, stdout + (run.stderr or ""))
            self.assertIn("data=hello-data", stdout)
            self.assertIn("other=other-root", stdout)


if __name__ == "__main__":
    unittest.main()
