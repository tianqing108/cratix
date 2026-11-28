"""模块级不支持的语句（`type X = ...`）按源码位置执行；控制流里的 async def 也要绑定。"""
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
    "type Alias = list[int]\n"
    "TEMPLATE = t\"hi {1 + 1}\"\n"
    "\n"
    "import sys\n"
    "if sys.platform.startswith('win'):\n"
    "    async def acoro():\n"
    "        return 5\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('alias=' + str(Alias))\n"
    "    print('tpl=' + type(TEMPLATE).__name__)\n"
    "    print('acoro=' + acoro.__name__)\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ModuleStatementFallbackTest(unittest.TestCase):

    def test_type_alias_and_control_flow_async_def(self):
        with tempfile.TemporaryDirectory(prefix="cratix_ta_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "ta"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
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
            # 模块仍是 AOT（type 语句 + 控制流 async def 都只回退自己）
            self.assertIn("模块：AOT 1", out)
            exe = next((proj / "build").rglob("ta_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            self.assertIn("alias=Alias", run.stdout or "")
            self.assertIn("acoro=acoro", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
