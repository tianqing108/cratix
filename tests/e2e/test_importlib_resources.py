"""`importlib.resources` 读**第三方包里的数据文件**。

历史 bug：包数据条目用 ZSTD 存，而产物里 zipfile 的 ZSTD 解压依赖 compression.zstd
（在 zipfile 导入那一刻尝试导入，引导模块早期导入 zipfile 时还没装好扩展）->
importlib.resources / importlib.metadata 都报 "Compression requires the (missing) compression.zstd module"。
修法：只有原生二进制（.pyd/.dll/...）用 ZSTD，其它条目一律 DEFLATE（zipfile 原生支持）。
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
    "import importlib.resources as r\n"
    "\n"
    "\n"
    "def main():\n"
    "    txt = r.files('resdata').joinpath('data.txt').read_text(encoding='utf-8')\n"
    "    data = r.files('resdata').joinpath('sub', 'blob.bin').read_bytes()\n"
    "    print('txt=' + txt.strip())\n"
    "    print('bin=' + data.decode('ascii'))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ImportlibResourcesTest(unittest.TestCase):

    def test_resource_data_is_readable_from_payload(self):
        with tempfile.TemporaryDirectory(prefix="cratix_res_") as tmp:
            root = Path(tmp)
            site = root / "site"
            (site / "resdata" / "sub").mkdir(parents=True)
            (site / "resdata" / "__init__.py").write_text("", encoding="utf-8")
            (site / "resdata" / "data.txt").write_text("resources-hello\n", encoding="utf-8")
            (site / "resdata" / "sub" / "blob.bin").write_bytes(b"binary-payload")
            proj = root / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "res"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\ninclude_modules = ["resdata"]\n',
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
            exe = next((proj / "build").rglob("res_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run_env.pop("CRATIX_SITE_PACKAGES", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=300)
            stdout = run.stdout or ""
            self.assertEqual(run.returncode, 0, stdout + (run.stderr or ""))
            self.assertIn("txt=resources-hello", stdout)
            self.assertIn("bin=binary-payload", stdout)


if __name__ == "__main__":
    unittest.main()
