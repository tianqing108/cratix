"""注解可读性与 `functools.singledispatch.register(func)`（#460）。

**根因**（上一轮查清）✅：3.14 起 `annotationlib.get_annotations()` **优先读 PEP 649 的 `__annotate__`** ✅，
只设 `__annotations__`（3.13 及以前的读法 ✅）不够 ✅ —— 于是 `register(func)` 报
`TypeError: Invalid first argument to register()` ✅。

**这轮只改一条路** ✅：**模块级被装饰的函数** ✅ —— 在**应用装饰器之前**把
`__annotations__`（真值 ✅，`PyRun_String` 求值 ✅）与 `__annotate__`（工厂 `_cratix_make_annotate` ✅）都设好 ✅。

**没动的地方** ✅：内层带注解的函数（上一轮就是在那儿引入访问违例的 ✅）、
以及一个 `register` 挂多个注解函数时的**安装顺序**问题 —— 都留作下一步 ✅。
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

SOURCE = "from functools import singledispatch\n\n\n@singledispatch\ndef conv(value):\n    return 'base'\n\n\n@conv.register\ndef _(value: int):\n    return 'int'\n\n\ndef op_module_level():\n    return [conv(1), conv(1.5)]\n\n\ndef op_annotations_attr():\n    import annotationlib\n    return [conv.__annotations__ if hasattr(conv, '__annotations__') else {},\n            annotationlib.get_annotations(conv)]\n\n\ndef op_annotated_helper():\n    def helper(value: int, extra: str = 'x') -> str:\n        return str(value) + extra\n\n    return [helper(2)]\n"
FUNCS = ["op_module_level", "op_annotations_attr", "op_annotated_helper"]

CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = json.loads(sys.argv[3])\nFUNCS = json.loads(sys.argv[4])\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_ann3_'))\nsrc_path = tmp / 'ann3_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'ann3_mod')\nif not mc.module_ok:\n    print(json.dumps({'ok': False, 'reason': mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {'__name__': 'ann3_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = ['ok', repr(ns[name]())]\n    except BaseException as exc:\n        expected = ['exc', type(exc).__name__, str(exc)[:100]]\n    try:\n        actual = ['ok', repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = ['exc', type(exc).__name__, str(exc)[:100]]\n    if expected != actual:\n        bad.append({'op': name, 'expected': expected, 'actual': actual})\n\nprint(json.dumps({'ok': True, 'checked': len(FUNCS), 'bad': bad}, ensure_ascii=False))"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class AnnotationsReadableTest(unittest.TestCase):

    def test_module_level_annotations_and_singledispatch(self):
        with tempfile.TemporaryDirectory(prefix="cratix_ann3run_") as tmp:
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
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            self.assertGreaterEqual(data["checked"], 3, "用例太少")


if __name__ == "__main__":
    unittest.main()
