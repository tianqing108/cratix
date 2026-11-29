"""`cratix build --json` ✅ —— stdout 只有一份构建结果 JSON ✅，摘要转 stderr ✅。"""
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


PROJECT = {
    "app/__init__.py": "",
    "app/main.py": "def main():\n    print(\"json-build\")\n    return 0\n",
    "cratix.toml": (
        '[project]\nname = "jsonbuild"\nversion = "0.2.0"\nentry = "app.main:main"\n\n'
        '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
        '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n'
    ),
}


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class BuildJsonTest(unittest.TestCase):

    def test_build_json_stdout_is_pure_json(self):
        with tempfile.TemporaryDirectory(prefix="cratix_bjson_") as tmp:
            root = Path(tmp)
            for rel, text in PROJECT.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml", "--json"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            self.assertEqual(proc.returncode, 0, (proc.stdout + proc.stderr)[-1500:])
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertEqual(data["error"], "")
            self.assertEqual(data["product"], "jsonbuild")
            self.assertEqual(data["version"], "0.2.0")
            self.assertGreaterEqual(len(data["artifacts"]), 1)
            for item in data["artifacts"]:
                self.assertTrue(Path(item["path"]).is_file(), item["path"])
                self.assertGreater(item["bytes"], 0)
            self.assertEqual(len(data["exe_sha256"]), 64)
            self.assertGreaterEqual(data["entry_count"], 1)
            self.assertGreaterEqual(data["modules"]["aot"], 1)
            self.assertEqual(data["modules"]["compile_failures"], 0)
            self.assertEqual(data["aot"]["functions_fallback"], 0)
            self.assertGreaterEqual(float(data["total_seconds"]), 0.0)
            # **摘要仍在 stderr** ✅（stdout 纯净 ✅ 但信息没丢 ✅）
            self.assertIn("构建完成", proc.stderr)


if __name__ == "__main__":
    unittest.main()
