"""`crft build --compile-only` ✅ —— 只编不打包 ✅（CI 里验 AOT 覆盖率 ✅）。"""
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
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


GOOD = "def main():\n    print(add(1, 2))\n    return 0\n\n\ndef add(a, b):\n    return a + b\n"
# **"必定回退"的样例**（第 59 轮换）：生成器第 47 轮起默认能编，所以改用仍然不支持的形状 ——
# 函数里**嵌套 async def**（subset 里明确拒绝：嵌套 AsyncFunctionDef）。
BAD = (
    "def main():\n"
    "    print(list(gen()))\n"
    "    return 0\n"
    "\n"
    "\n"
    "def gen():\n"
    "    async def inner():\n"
    "        return 1\n"
    "    return inner\n"
)

CONFIG = (
    '[project]\nname = "conly"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
    '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
    '[compiler]\nbackend = "aot"\nprobe = "off"\nstrict_aot = true\n\n[payload]\n'
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class CompileOnlyTest(unittest.TestCase):

    def _project(self, root: Path, source: str) -> None:
        (root / "app").mkdir(parents=True)
        (root / "app" / "__init__.py").write_text("", encoding="utf-8")
        (root / "app" / "main.py").write_text(source, encoding="utf-8")
        (root / "crft.toml").write_text(CONFIG, encoding="utf-8")

    def _build(self, root: Path, *extra: str):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, "-m", "crft", "build", "--config", "crft.toml", "--compile-only", *extra],
            cwd=str(root), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )

    def test_compile_only_success_writes_report_without_product(self):
        with tempfile.TemporaryDirectory(prefix="crft_conly_") as tmp:
            root = Path(tmp)
            self._project(root, GOOD)
            proc = self._build(root)
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-1500:])
            self.assertIn("仅编译", proc.stdout or "")
            # **不打包** ✅：产物目录里不该有 exe ✅
            self.assertFalse(any((root / "build" / "public").glob("*.exe")) if (root / "build" / "public").is_dir() else False)
            report = json.loads((root / "build" / "crft" / "report.json").read_text(encoding="utf-8"))
            self.assertTrue(report["compile_only"])
            self.assertEqual(report["artifacts"], [])
            self.assertEqual(report["aot"]["functions_fallback"], 0)

    def test_compile_only_strict_fails_on_generator(self):
        with tempfile.TemporaryDirectory(prefix="crft_conly2_") as tmp:
            root = Path(tmp)
            self._project(root, BAD)
            proc = self._build(root)
            blob = (proc.stdout or "") + (proc.stderr or "")
            # 严格 AOT 失败 = 构建失败 ✅（EXIT_BUILD_FAIL = 1 ✅，不是用法错误 ✅）
            self.assertEqual(proc.returncode, 1, blob[-1500:])
            self.assertIn("严格 AOT 失败", blob)
            report = json.loads((root / "build" / "crft" / "report.json").read_text(encoding="utf-8"))
            self.assertGreater(report["aot"]["functions_fallback"], 0)


if __name__ == "__main__":
    unittest.main()
