"""产物 exe 里嵌了**应用清单**（#469）：DPI 感知 + 长路径。

为什么需要：没有清单的 GUI 程序在高 DPI 屏上由系统**位图拉伸**（糊），
也没有 `longPathAware`（>260 的路径运行时照样失败）。

这份测试做两件事：

1. **结构验证** ✅：清单是 PE 资源（RT_MANIFEST），所以它的 XML 文本会以字面量出现在 exe 字节里 ——
   检查 `dpiAwareness` / `longPathAware` / `asInvoker` 三处文本 ✅；
2. **可运行性** ✅：带清单的产物照常启动退出码 0 ✅（清单写错会让进程直接起不来 ✅）。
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

CONFIG = "[project]\nname = \"manapp\"\nversion = \"1.0.0\"\nentry = \"manapp.app:main\"\n\n[build]\ntargets = [\"onedir\"]\nconsole = true\n\n[compiler]\nbackend = \"pyc\"\n"
APP = "def main():\n    print(\"manifest-ok\")\n    return 0\n"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ManifestTest(unittest.TestCase):

    def test_manifest_embedded_and_runs(self):
        with tempfile.TemporaryDirectory(prefix="cratix_man_") as tmp:
            root = Path(tmp)
            pkg = root / "manapp"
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
            blob = exes[0].read_bytes()
            for needle in (b"dpiAwareness", b"longPathAware", b"asInvoker"):
                self.assertIn(needle, blob, "清单里应该有的文本没进产物：" + needle.decode())

            run = subprocess.run(
                [str(exes[0])], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            self.assertEqual(run.returncode, 0, "带清单的产物起不来：" + (run.stdout or "") + (run.stderr or ""))
            self.assertIn("manifest-ok", (run.stdout or ""), "产物输出不对")

    def test_uac_level_admin(self):
        """`[build] uac = "admin"` -> 清单里 `requireAdministrator`（#475）。"""
        with tempfile.TemporaryDirectory(prefix="cratix_uac_") as tmp:
            root = Path(tmp)
            pkg = root / "manapp"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "app.py").write_text(APP, encoding="utf-8")
            cfg = CONFIG.replace("console = true", "console = true\nuac = \"admin\"")
            (root / "cratix.toml").write_text(cfg, encoding="utf-8")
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
            blob = exes[0].read_bytes()
            self.assertIn(b"requireAdministrator", blob, "uac=admin 的清单没进产物")
            self.assertNotIn(b'level=\"asInvoker\"', blob, "uac=admin 时不该还是 asInvoker")


if __name__ == "__main__":
    unittest.main()
