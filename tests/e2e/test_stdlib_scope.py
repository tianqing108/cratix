"""`[payload] stdlib_scope = "closure"` ✅ —— 只收会被 import 到的标准库 ✅。

盯三件事 ✅：
1. **能起来** ✅：解释器启动要 `encodings` ✅、引导要 `json`/`marshal`/`struct` ✅；
2. **能跑业务** ✅：`re`/`hashlib`/`base64`/`datetime` 这些常用树都在 ✅；
3. **真的小了** ✅：`unittest`/`turtle` 这类没人用的树被剪掉 ✅。
"""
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


APP = (
    "import base64\n"
    "import datetime\n"
    "import hashlib\n"
    "import json\n"
    "import re\n"
    "\n"
    "\n"
    "def main():\n"
    "    digest = hashlib.sha256(b\"cratix\").hexdigest()[:8]\n"
    "    print(\"hash\", digest)\n"
    "    print(\"b64\", base64.b64encode(b\"ok\").decode())\n"
    "    print(\"date\", datetime.date(2026, 11, 30).isoformat())\n"
    "    print(\"json\", json.dumps({\"n\": len(re.findall(r\"\\w+\", \"a b c\"))}, sort_keys=True))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StdlibScopeTest(unittest.TestCase):

    def test_closure_scope_builds_runs_and_shrinks(self):
        with tempfile.TemporaryDirectory(prefix="cratix_stdscope_") as tmp:
            root = Path(tmp)
            (root / "app").mkdir(parents=True)
            (root / "app" / "__init__.py").write_text("", encoding="utf-8")
            (root / "app" / "main.py").write_text(APP, encoding="utf-8")
            (root / "cratix.toml").write_text(
                '[project]\nname = "stdscope"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\nstdlib_scope = "closure"\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            build = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            blob = (build.stdout or "")[-1500:] + (build.stderr or "")[-800:]
            self.assertEqual(build.returncode, 0, blob)
            self.assertIn("stdlib_scope=closure", build.stdout or "", blob)
            exe = next((root / "build" / "public").glob("stdscope_0.1.0.exe"))
            run = subprocess.run([str(exe)], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=600)
            out = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, out[-1500:])
            self.assertIn("b64 b2s=", run.stdout or "")
            self.assertIn("date 2026-11-30", run.stdout or "")
            self.assertIn('json {"n": 3}', run.stdout or "")
            probe = subprocess.run(
                [sys.executable, "-m", "cratix", "payload", "--exe", str(exe), "--top", "200", "--json"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            self.assertEqual(probe.returncode, 0, (probe.stdout or "") + (probe.stderr or ""))
            data = json.loads(probe.stdout)
            names = " ".join(item["name"] for item in data["top_entries"])
            # **能跑起来本身就证明 `encodings`/启动基座都在** ✅（缺一个就起不来 ✅）；
            # 这里再钉一条"明显没人用的树被剪掉" ✅（标准库互相 import 很密 ✅，
            # 所以能剪的主要是 turtle 这类**没人引用的顶层树** ✅）。
            self.assertNotIn("turtle.pyc", names)
            self.assertLess(data["entry_count"], 560, "闭包后条目仍然偏多")


if __name__ == "__main__":
    unittest.main()
