"""产物 exe 的 **版本资源**（#468）。

以前：exe 只有图标，**没有 VS_VERSIONINFO** —— 资源管理器"属性 -> 详细信息"一片空白，
升级器 / 卸载器 / 商店审核也没法按版本号判断。

现在：`[project] name/version` 会写进 stub 的版本资源（名字/版本也进 stub 缓存指纹，改了必重编）。
这份测试用 PowerShell 读 PE 的版本资源来验（Windows 自带，不引第三方库）。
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

CONFIG = "[project]\nname = \"verapp\"\nversion = \"2.3.4\"\nentry = \"verapp.app:main\"\n\n[build]\ntargets = [\"onedir\"]\nconsole = true\n\n[compiler]\nbackend = \"pyc\"\n"
APP = "def main():\n    return 0\n"
PS_CMD = "$v = (Get-Item -LiteralPath '@EXE@').VersionInfo; Write-Output ($v.FileVersion + '|' + $v.ProductVersion + '|' + $v.ProductName + '|' + $v.FileDescription)"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class VersionResourceTest(unittest.TestCase):

    def test_exe_has_version_info(self):
        shell = shutil.which("pwsh") or shutil.which("powershell")
        if shell is None:
            self.skipTest("没有 PowerShell，读不了 PE 版本资源")
        with tempfile.TemporaryDirectory(prefix="cratix_ver_") as tmp:
            root = Path(tmp)
            pkg = root / "verapp"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "app.py").write_text(APP, encoding="utf-8")
            (root / "cratix.toml").write_text(CONFIG, encoding="utf-8")

            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            build = subprocess.run(
                [sys.executable, "-m", "cratix", "build"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            self.assertEqual(build.returncode, 0, (build.stdout or "")[-2000:] + (build.stderr or "")[-2000:])
            exes = sorted((root / "build" / "public").rglob("*.exe"))
            self.assertTrue(exes, "没找到产物 exe")
            target = exes[0]

            proc = subprocess.run(
                [shell, "-NoProfile", "-Command", PS_CMD.replace("@EXE@", str(target))],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
            )
            out = (proc.stdout or "").strip()
            self.assertEqual(proc.returncode, 0, (proc.stderr or "")[-500:])
            fields = out.split("|")
            self.assertEqual(len(fields), 4, "输出格式不对：" + out)
            file_version, product_version, product_name, description = fields
            self.assertEqual(file_version, "2.3.4", "FileVersion 不对：" + out)
            self.assertEqual(product_version, "2.3.4", "ProductVersion 不对：" + out)
            self.assertEqual(product_name, "verapp", "ProductName 不对：" + out)
            self.assertEqual(description, "verapp", "FileDescription 不对：" + out)


if __name__ == "__main__":
    unittest.main()
