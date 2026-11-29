"""`cratix verify --json` ✅ —— 冒烟/零落盘/无句柄复检的机器可读结果 ✅。"""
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
    "app/main.py": "def main():\n    print(\"verify-json\")\n    return 0\n",
    "cratix.toml": (
        '[project]\nname = "vjson"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
        '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
        '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n'
    ),
}


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class VerifyJsonTest(unittest.TestCase):

    def test_verify_json_reports_checks(self):
        with tempfile.TemporaryDirectory(prefix="cratix_vjson_") as tmp:
            root = Path(tmp)
            for rel, text in PROJECT.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            build = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            self.assertEqual(build.returncode, 0, (build.stdout + build.stderr)[-1500:])
            exe = next((root / "build" / "public").glob("vjson_0.1.0.exe"))
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "verify", "--exe", str(exe), "--entry", "--json"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=600,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-1500:])
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertTrue(Path(data["exe"]).is_file())
            run = data["checks"]["run"]
            self.assertTrue(run["ok"])
            self.assertEqual(run["mode"], "entry")
            self.assertEqual(run["exit_code"], 0)
            self.assertIn("verify-json", run["stdout_first_line"])


if __name__ == "__main__":
    unittest.main()
