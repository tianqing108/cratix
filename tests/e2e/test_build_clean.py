"""`cratix build --clean` ✅ —— 清掉构建缓存（build/cratix）后重建 ✅，产物目录不动 ✅。"""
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
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


PROJECT = {
    "app/__init__.py": "",
    "app/main.py": "def main():\n    print(\"clean-ok\")\n    return 0\n",
    "cratix.toml": (
        '[project]\nname = "cleanproj"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
        '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
        '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n'
    ),
}


def _build(root: Path, *extra: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml", *extra],
        cwd=str(root), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=1800,
    )


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class CleanBuildTest(unittest.TestCase):

    def test_clean_wipes_cache_but_keeps_products(self):
        with tempfile.TemporaryDirectory(prefix="cratix_clean_") as tmp:
            root = Path(tmp)
            for rel, text in PROJECT.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            first = _build(root)
            blob = (first.stdout or "") + (first.stderr or "")
            self.assertEqual(first.returncode, 0, blob[-1500:])
            cache = root / "build" / "cratix"
            self.assertTrue(cache.is_dir(), "第一次构建应该有缓存目录")
            exe = next((root / "build" / "public").glob("cleanproj_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "第一次构建应该有产物")
            sentinel = cache / "sentinel.txt"
            sentinel.write_text("x", encoding="utf-8")
            second = _build(root, "--clean")
            blob2 = (second.stdout or "") + (second.stderr or "")
            self.assertEqual(second.returncode, 0, blob2[-1500:])
            self.assertIn("--clean", blob2)
            self.assertFalse(sentinel.exists(), "缓存目录应被清空")
            self.assertTrue(cache.is_dir(), "重建后缓存目录应重新出现")
            self.assertTrue(exe.is_file(), "产物目录不该被清")


if __name__ == "__main__":
    unittest.main()
