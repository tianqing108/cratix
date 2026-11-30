"""构建末的体积建议 ✅ —— 默认口径带了没人用的 C 扩展时要提示怎么省 ✅。"""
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


APP = "def main():\n    print(\"hint-ok\")\n    return 0\n"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class PayloadHintTest(unittest.TestCase):

    def test_hint_when_unused_extensions_and_silent_with_closure(self):
        with tempfile.TemporaryDirectory(prefix="cratix_hint_") as tmp:
            root = Path(tmp)
            (root / "app").mkdir(parents=True)
            (root / "app" / "__init__.py").write_text("", encoding="utf-8")
            (root / "app" / "main.py").write_text(APP, encoding="utf-8")
            (root / "cratix.toml").write_text(
                '[project]\nname = "hint"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"

            def build(*extra):
                return subprocess.run(
                    [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml", *extra],
                    cwd=str(root), env=env, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=1800,
                )

            first = build()
            self.assertEqual(first.returncode, 0, (first.stdout or "")[-1500:] + (first.stderr or "")[-800:])
            self.assertIn("ext_scope", first.stdout or "", "默认口径应该提示可以换 closure")
            self.assertIn("载荷里带了", first.stdout or "")

            second = build("--ext-scope", "closure")
            self.assertEqual(second.returncode, 0, (second.stdout or "")[-1500:] + (second.stderr or "")[-800:])
            self.assertNotIn("载荷里带了", second.stdout or "", "已经用 closure 就不该再提示")


if __name__ == "__main__":
    unittest.main()
