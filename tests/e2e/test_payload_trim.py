"""裁剪表真的生效：载荷里没有 wave，产物导入 wave 失败。

背景：`apply_policy` 曾经在“收集之后”才生效（#237）-> exclude_* 被静默忽略。
这条用例从**载荷字节**（exe 本身就是 zip）和**运行期**两头验证。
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


APP = (
    "import wave\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('wave=' + str(wave.__name__))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class PayloadTrimTest(unittest.TestCase):

    def test_exclude_stdlib_removes_module_from_payload(self):
        with tempfile.TemporaryDirectory(prefix="cratix_trim_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "trim"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\nexclude_stdlib = ["wave"]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            self.assertIn("被裁剪表排除", out)
            exe = next((proj / "build").rglob("trim_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            with zipfile.ZipFile(exe) as zf:
                names = zf.namelist()
            self.assertFalse([n for n in names if n == "wave.pyc" or n.startswith("wave/")],
                             "wave 应该被裁剪表排除")

            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(run.returncode, 3, (run.stdout or "") + (run.stderr or ""))
            self.assertIn("wave", (run.stderr or ""))


if __name__ == "__main__":
    unittest.main()
