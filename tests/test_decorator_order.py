"""重名 def 与模块级装饰器的**安装顺序**（#461）。

**问题** ✅：重名顶层 def 走"在源码位置 exec"的路线 ✅，而带装饰器的 def（`@conv.register`）**在 exec 时**
就要用到已装饰的 `conv` ✅ —— 但模块级装饰器的安装块是**统一**放在模块体之前的 ✅，
于是 `conv` 还没被 `singledispatch` 包好就被 `register` 了 ✅（实测 `Invalid first argument to register()` ✅）。

**这轮的口径** ✅：**语义正确优先** ✅ —— 这种组合**整模块按源码执行** ✅（`module_ok = False` ✅）。
正确解法是让装饰器安装**按源码位置插入**（和类创建同一套机制 ✅），那是下一轮的事 ✅。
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

SOURCE = "from functools import singledispatch\n\n\n@singledispatch\ndef conv(value):\n    return 'base'\n\n\n@conv.register\ndef _(value: int):\n    return 'int'\n\n\n@conv.register\ndef _(value: str):\n    return 'str'\n\n\ndef op_multi_register():\n    return [conv(1), conv('a'), conv(1.5)]\n\n\ndef op_duplicate_helpers():\n    return [_() for _ in (1, 2)]\n\n\ndef helper():\n    return 'first'\n\n\nBETWEEN = helper()\n\n\ndef helper():\n    return 'second'\n\n\ndef op_duplicate_order():\n    return [BETWEEN, helper()]\n"
FUNCS = ["op_multi_register", "op_duplicate_order", "op_duplicate_helpers"]

CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = json.loads(sys.argv[3])\nFUNCS = json.loads(sys.argv[4])\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_multi_'))\nsrc_path = tmp / 'multi_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'multi_mod')\nns = {'__name__': 'multi_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\nexpected = {}\nfor name in FUNCS:\n    try:\n        expected[name] = ['ok', repr(ns[name]())]\n    except BaseException as exc:\n        expected[name] = ['exc', type(exc).__name__]\n\nmode = 'aot' if mc.module_ok else 'fallback'\nactual = {}\nif mc.module_ok:\n    pyd = driver.build_pyd(mc, tmp)\n    aot = loader.load_compiled_module(pyd, mc.init_symbol)\n    for name in FUNCS:\n        try:\n            actual[name] = ['ok', repr(getattr(aot, name)())]\n        except BaseException as exc:\n            actual[name] = ['exc', type(exc).__name__]\nprint(json.dumps({'ok': True, 'mode': mode, 'reason': (mc.module_reason or '')[:60],\n                  'expected': expected, 'actual': actual}, ensure_ascii=False))"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class DecoratorOrderTest(unittest.TestCase):

    def test_duplicates_with_decorators(self):
        with tempfile.TemporaryDirectory(prefix="cratix_multirun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC), json.dumps(SOURCE), json.dumps(FUNCS)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2500:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            # **语义优先**：这种组合允许整模块回退，但**不许出错**
            if data["mode"] == "aot":
                self.assertEqual(data["actual"], data["expected"], "AOT 与源码不一致")
            else:
                self.assertIn("安装顺序", data["reason"], data["reason"])


if __name__ == "__main__":
    unittest.main()
