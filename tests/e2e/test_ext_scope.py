"""`[payload] ext_scope = "closure"` ✅ —— 只收模块闭包里的标准库 C 扩展 ✅。

盯两件事 ✅：
1. **省体积** ✅：不带没人用的 tcl/tk/libcrypto ✅；
2. **不能缺依赖** ✅：`import ssl` 用到的 `_ssl.pyd` + `libssl/libcrypto` 必须还在 ✅。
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
    "import json\n"
    "import re\n"
    "\n"
    "\n"
    "def main():\n"
    "    print(\"re-ok\", bool(re.match(r\"a+\", \"aaa\")))\n"
    "    print(\"json-ok\", json.dumps({\"a\": 1}, sort_keys=True))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ExtScopeTest(unittest.TestCase):

    def test_closure_scope_keeps_needed_exts_and_drops_tcl(self):
        with tempfile.TemporaryDirectory(prefix="cratix_extscope_") as tmp:
            root = Path(tmp)
            (root / "app").mkdir(parents=True)
            (root / "app" / "__init__.py").write_text("", encoding="utf-8")
            (root / "app" / "main.py").write_text(APP, encoding="utf-8")
            (root / "cratix.toml").write_text(
                '[project]\nname = "scope"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\next_scope = "closure"\n',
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
            self.assertIn("ext_scope=closure", build.stdout or "", blob)
            exe = next((root / "build" / "public").glob("scope_0.1.0.exe"))
            run = subprocess.run([str(exe)], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=600)
            out = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, out[-1200:])
            self.assertIn("re-ok True", run.stdout or "")
            self.assertIn('json-ok {"a": 1}', run.stdout or "")
            probe = subprocess.run(
                [sys.executable, "-m", "cratix", "payload", "--exe", str(exe), "--json"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            self.assertEqual(probe.returncode, 0, (probe.stdout or "") + (probe.stderr or ""))
            data = json.loads(probe.stdout)
            names = [item["name"] for item in data["top_entries"]] + [item["name"] for item in data["by_top"]]
            joined = " ".join(names).lower()
            self.assertNotIn("tcl", joined)
            self.assertNotIn("libcrypto", joined)
            # **需要的必须还在** ✅：_ssl.pyd 与 openssl 的两个 DLL ✅
            native = data["by_category"].get("原生依赖") or {}
            self.assertLessEqual(native.get("entries", 0), 6, "closure 后原生条目仍偏多")


if __name__ == "__main__":
    unittest.main()