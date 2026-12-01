"""重名顶层函数的语义（#438）。

Python 允许同名 def ✅ —— 语义是"**按语句顺序重新绑定**"✅：

```python
def f(): return 1
x = f()          # 1
def f(): return 2
y = f()          # 2
```

以前这种模块**整模块回退** ✅（因为旧口径把回退函数都放到模块体之后 exec ✅ -> 中间那句 `x = f()` 拿不到 ✅）。
现在每个同名 def 都做成"**在源码位置 exec**"的回退函数 ✅ —— 顺序天然正确 ✅，
`importlib.resources._common` 这类模块也因此能编译了 ✅。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def probe():\\n    return 'first'\\n\\n\\nBETWEEN = probe()\\n\\n\\ndef probe():\\n    return 'second'\\n\\n\\nAFTER = probe()\\n\\n\\ndef op_duplicate_names():\\n    return [BETWEEN, AFTER]\\n\\n\\ndef op_duplicate_in_class():\\n    class Helper:\\n        @staticmethod\\n        def build():\\n            return 'v1'\\n\\n        @staticmethod\\n        def build():\\n            return 'v2'\\n\\n    return Helper.build()\\n\"\nFUNCS = [\"op_duplicate_names\",\"op_duplicate_in_class\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_dup_\"))\nsrc_path = tmp / \"dup_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"dup_mod\")\nprint(json.dumps({\"module_ok\": mc.module_ok, \"reason\": mc.module_reason}, ensure_ascii=False), file=sys.stderr)\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"dup_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class DuplicateNamesTest(unittest.TestCase):

    def test_duplicate_top_level_functions(self):
        with tempfile.TemporaryDirectory(prefix="cratix_duprun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2000:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), "模块应当能编译（不再整模块回退）：" + blob[-1500:])
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            self.assertGreaterEqual(data["checked"], 2, "用例太少")


if __name__ == "__main__":
    unittest.main()
