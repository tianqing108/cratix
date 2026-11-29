"""AOT 增量编译：指纹一致时连前端也跳过 ✅（meta 记录走 `<stem>.summary.json` 缓存 ✅）。

**必须在子进程里跑** ✅ —— AOT 产物一旦被加载就会被 Windows 锁住 ✅，
同进程连续加载多个 AOT 模块还会破坏解释器状态 ✅（见 tests/test_aot_build.py 的说明 ✅）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


CHILD = r"""
import json, sys
from pathlib import Path
from unittest import mock
from cratix.compiler import aot, driver

root = Path(sys.argv[1])
source = root / "one.py"
source.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
out = root / "aot"
modules = [("one", source)]
first = aot.compile_modules(modules, out, jobs=1)
with mock.patch.object(driver, "compile_module", side_effect=AssertionError("frontend rerun")):
    second = aot.compile_modules(modules, out, jobs=1)
print(json.dumps({
    "first_ok": "one" in first[3],
    "second_ok": "one" in second[3],
    "same_entries": sorted(first[0]) == sorted(second[0]),
    "same_records": first[1] == second[1],
    "same_failures": first[2] == second[2],
}))
"""


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class IncrementalSummaryTest(unittest.TestCase):

    def test_second_build_skips_frontend(self):
        with tempfile.TemporaryDirectory(prefix="cratix_inc_") as tmp:
            root = Path(tmp)
            script = root / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(script), str(root)],
                env=_child_env(), capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=600,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-1500:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data["first_ok"], blob[-800:])
            self.assertTrue(data["second_ok"], "第二次构建应命中缓存")
            self.assertTrue(data["same_entries"])
            self.assertTrue(data["same_records"])
            self.assertTrue(data["same_failures"])


def _child_env() -> dict:
    import os

    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return env


if __name__ == "__main__":
    unittest.main()
