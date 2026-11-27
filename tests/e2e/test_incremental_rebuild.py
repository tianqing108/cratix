"""增量构建必须反映源码改动（不能把旧载荷当“复用”塞回来）。"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class IncrementalRebuildTest(unittest.TestCase):

    def test_rebuild_reflects_source_change(self):
        with tempfile.TemporaryDirectory(prefix="cratix_inc2_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "helper.py").write_text("VALUE = 'one'\n", encoding="utf-8")
            (proj / "app" / "main.py").write_text(
                "import app.helper\n\n\ndef main():\n    print('value=' + app.helper.VALUE)\n    return 0\n",
                encoding="utf-8",
            )
            (proj / "cratix.toml").write_text(
                '[project]\nname = "inc2"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)

            def build_and_run():
                proc = subprocess.run(
                    [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                    cwd=str(proj), env=env, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=1800,
                )
                out = (proc.stdout or "") + (proc.stderr or "")
                self.assertEqual(proc.returncode, 0, out[-1500:])
                exe = next((proj / "build").rglob("inc2_0.1.0.exe"), None)
                self.assertIsNotNone(exe, "没找到产物")
                run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                     encoding="utf-8", errors="replace", timeout=120)
                self.assertEqual(run.returncode, 0, (run.stdout or "") + (run.stderr or ""))
                return run.stdout or ""

            first = build_and_run()
            self.assertIn("value=one", first)

            (proj / "app" / "helper.py").write_text("VALUE = 'two'\n", encoding="utf-8")
            second = build_and_run()
            self.assertIn("value=two", second, "增量构建必须重新编译改动的模块")

            # **增量产物必须与全量重建逐字节一致**（缓存 correctness 的强不变量）
            exe = next((proj / "build").rglob("inc2_0.1.0.exe"), None)
            inc_sha = hashlib.sha256(exe.read_bytes()).hexdigest()
            shutil.rmtree(proj / "build")
            clean_out = build_and_run()
            self.assertIn("value=two", clean_out)
            exe = next((proj / "build").rglob("inc2_0.1.0.exe"), None)
            clean_sha = hashlib.sha256(exe.read_bytes()).hexdigest()
            self.assertEqual(inc_sha, clean_sha, "增量产物与全量重建必须一致")


if __name__ == "__main__":
    unittest.main()
