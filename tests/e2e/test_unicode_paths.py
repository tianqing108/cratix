"""非 ASCII / 带空格的路径能不能构建（#420）。

Windows 上中文目录、带空格的目录都很常见 ✅ —— 这类路径会同时考验：
- MSVC 命令行里的引号处理 ✅
- 缓存目录 / 临时目录的拼接 ✅
- 引导器里的模块查找 ✅

这里在 `中文 目录/我的 项目` 下**从零写一个最小项目**并 `cratix build` + 跑产物 ✅。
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

CONFIG = "[project]\nname = \"unicode_paths\"\nversion = \"0.1.0\"\nentry = \"app.main:main\"\n\n[build]\ntargets = [\"onefile\"]\nconsole = true\n\n[compiler]\nbackend = \"aot\"\nprobe = \"off\"\nstrict_aot = true\n\n[payload]\n\n"

MAIN = "def add(a, b):\n    return a + b\n\n\ndef main():\n    print(\"中文=ok\")\n    print(\"sum=\" + str(add(2, 3)))\n    return 0\n\n"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class UnicodePathBuildTest(unittest.TestCase):

    def test_build_in_unicode_and_space_path(self):
        with tempfile.TemporaryDirectory(prefix="cratix_uni_") as tmp:
            root = Path(tmp) / "中文 目录" / "我的 项目"
            (root / "app").mkdir(parents=True)
            (root / "app" / "__init__.py").write_text("", encoding="utf-8")
            (root / "app" / "main.py").write_text(MAIN, encoding="utf-8")
            (root / "cratix.toml").write_text(CONFIG, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            build = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1200,
            )
            blob = (build.stdout or "") + (build.stderr or "")
            self.assertEqual(build.returncode, 0, blob[-2000:])
            exe = next((root / "build" / "public").glob("*.exe"))
            run = subprocess.run(
                [str(exe)], cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            out = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, out[-1500:])
            self.assertIn("中文=ok", run.stdout or "", out[-800:])
            self.assertIn("sum=5", run.stdout or "", out[-800:])
            # **CLI 也要能在这种路径下工作**：verify 跑真实入口 + explain 读覆盖率。
            verify = subprocess.run(
                [sys.executable, "-m", "cratix", "verify", "--config", "cratix.toml", "--entry", "--json"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=600,
            )
            vblob = (verify.stdout or "") + (verify.stderr or "")
            self.assertEqual(verify.returncode, 0, vblob[-1500:])
            self.assertIn("\"ok\": true", vblob, vblob[-1200:])
            explain = subprocess.run(
                [sys.executable, "-m", "cratix", "explain", "--config", "cratix.toml", "--json"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=600,
            )
            eblob = (explain.stdout or "") + (explain.stderr or "")
            self.assertEqual(explain.returncode, 0, eblob[-1500:])
            self.assertIn("\"fallback\": 0", eblob, eblob[-1200:])


if __name__ == "__main__":
    unittest.main()
