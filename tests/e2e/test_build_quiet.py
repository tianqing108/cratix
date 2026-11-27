"""`cratix build --quiet`：只留警告/错误 + 精简摘要（CI 用）。"""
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


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class QuietBuildTest(unittest.TestCase):

    def test_quiet_keeps_warnings_and_compact_summary(self):
        with tempfile.TemporaryDirectory(prefix="cratix_quiet_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(
                "def main():\n    print('quiet-ok')\n    return 0\n", encoding="utf-8"
            )
            (proj / "cratix.toml").write_text(
                '[project]\nname = "qt"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\ninclude_files = ["app/nope-*.txt"]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)

            def build(*extra):
                proc = subprocess.run(
                    [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml", *extra],
                    cwd=str(proj), env=env, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=1800,
                )
                out = (proc.stdout or "") + (proc.stderr or "")
                self.assertEqual(proc.returncode, 0, out[-1500:])
                return out

            quiet = build("--quiet")
            self.assertIn("构建完成", quiet)
            self.assertIn("产物：", quiet)
            self.assertIn("include_files 模式没有匹配到文件", quiet)  # 警告必须留着
            self.assertNotIn("阶段耗时", quiet)  # 进度/阶段日志要静默
            self.assertNotIn("[payload] 标准库条目", quiet)

            normal = build()
            self.assertIn("阶段耗时", normal)
            self.assertIn("[payload] 标准库条目", normal)


if __name__ == "__main__":
    unittest.main()
