"""静态 import 但站点里找不到的第三方模块：构建期给出**可见警告**并写进 report。

可选依赖（try/except ImportError）很常见，所以只警告不拦构建；但以前只有一行 payload 日志，
report.json 里没有 —— CI 只能等运行时 ModuleNotFoundError。项目自己的顶层包（未解析的子模块）不能误报。
"""
from __future__ import annotations

import json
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
    "import mypkg\n"
    "\n"
    "try:\n"
    "    import totally_missing_mod\n"
    "except ImportError:\n"
    "    totally_missing_mod = None\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('ok:', totally_missing_mod is None, mypkg.nope is None)\n"
    "    return 0\n"
)

MYPKG = "try:\n    from . import nope\nexcept ImportError:\n    nope = None\n"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class MissingTopsTest(unittest.TestCase):

    def test_missing_third_party_is_reported_not_fatal(self):
        with tempfile.TemporaryDirectory(prefix="cratix_missing_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "mypkg").mkdir()
            (proj / "mypkg" / "__init__.py").write_text(MYPKG, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "miss"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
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
            self.assertIn("警告", out)
            self.assertIn("totally_missing_mod", out)
            report = json.loads((proj / "build" / "cratix" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report.get("missing_tops"), ["totally_missing_mod"])
            exe = next((proj / "build").rglob("miss_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=300)
            self.assertEqual(run.returncode, 0, (run.stdout or "") + (run.stderr or ""))
            self.assertIn("ok: True True", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
