"""AOT 项目 + 第三方包（pyc）+ importlib.metadata 三件事一起验证。

历史问题：第三方包只收代码、不收 `*.dist-info/METADATA` -> 产物里 `importlib.metadata.version("pluggy")`
（以及 pluggy 自己的 `__getattr__("__version__")`）直接 PackageNotFoundError；
修好后 METADATA 必须用 DEFLATE 存（zipfile 的 ZSTD 解压依赖 compression.zstd，产物里可能没有）。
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

try:
    import pluggy  # noqa: F401
    HAVE_PLUGGY = True
except Exception:  # noqa: BLE001
    HAVE_PLUGGY = False


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


APP = (
    "import importlib.metadata\n"
    "import pluggy\n"
    "\n"
    "\n"
    "def label(name):\n"
    "    return name.upper()\n"
    "\n"
    "\n"
    "def main():\n"
    "    meta = importlib.metadata.version('pluggy')\n"
    "    attr = str(pluggy.__version__)\n"
    "    print('label=' + label('ok'))\n"
    "    print('meta=' + meta)\n"
    "    print('attr=' + attr)\n"
    "    return 0 if meta == attr else 1\n"
)


@unittest.skipUnless(HAVE_PLUGGY, "需要 pluggy（用户 site 或系统 site 均可）")
@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class AotThirdPartyTest(unittest.TestCase):

    def test_metadata_and_aot_module_work_in_product(self):
        with tempfile.TemporaryDirectory(prefix="cratix_aot3rd_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "a3"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml", "--strict-aot"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = next((proj / "build").rglob("a3_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=300)
            stdout = run.stdout or ""
            self.assertEqual(run.returncode, 0, stdout + (run.stderr or ""))
            self.assertIn("label=OK", stdout)
            self.assertRegex(stdout, r"meta=\d")
            self.assertIn("meta=", stdout)
            self.assertIn("attr=", stdout)


if __name__ == "__main__":
    unittest.main()
