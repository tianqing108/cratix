"""注解可读性与 `functools.singledispatch.register(func)`（#460）。

**根因**：3.14 起 `annotationlib.get_annotations()` **优先读 PEP 649 的 `__annotate__`**，
只设 `__annotations__`（3.13 及以前的读法）不够 —— 于是 `register(func)` 报
`TypeError: Invalid first argument to register()`。

**现在两处都覆盖**：

| 位置 | 做法 |
| --- | --- |
| 模块级**被装饰**的函数 | 应用装饰器**之前**设 `__annotations__` + `__annotate__`（顺序很关键：`register` 在装饰那一刻就读注解） |
| **内层**带注解的函数 | 在闭包工厂那条路上设同样两个属性；只设**可调用**对象（拿不准就不设，避免 `TypeError`） |

两者都带上**返回值注解**（`annotationlib.get_annotations()` 里键是 `"return"`）。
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

SOURCE = "from functools import singledispatch\n\n\n@singledispatch\ndef conv(value):\n    return 'base'\n\n\n@conv.register\ndef _(value: int):\n    return 'int'\n\n\ndef op_module_level():\n    return [conv(1), conv(1.5)]\n\n\ndef op_module_annotations():\n    import annotationlib\n    return [conv.__annotations__ if hasattr(conv, '__annotations__') else {},\n            annotationlib.get_annotations(conv)]\n\n\ndef op_inner_singledispatch():\n    from functools import singledispatch as sd\n\n    @sd\n    def local(value):\n        return 'base'\n\n    @local.register\n    def _(value: int):\n        return 'int-local'\n\n    return [local(2), local('x')]\n\n\ndef op_inner_annotations():\n    import annotationlib\n\n    def helper(value: int, extra: str = 'x') -> str:\n        return str(value) + extra\n\n    return [annotationlib.get_annotations(helper), helper(3)]\n"
FUNCS = ["op_module_level", "op_module_annotations", "op_inner_singledispatch", "op_inner_annotations"]

CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = json.loads(sys.argv[3])\nFUNCS = json.loads(sys.argv[4])\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_ann_'))\nsrc_path = tmp / 'ann_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'ann_mod')\nif not mc.module_ok:\n    print(json.dumps({'ok': False, 'reason': mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {'__name__': 'ann_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = ['ok', repr(ns[name]())]\n    except BaseException as exc:\n        expected = ['exc', type(exc).__name__, str(exc)[:100]]\n    try:\n        actual = ['ok', repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = ['exc', type(exc).__name__, str(exc)[:100]]\n    if expected != actual:\n        bad.append({'op': name, 'expected': expected, 'actual': actual})\n\nprint(json.dumps({'ok': True, 'checked': len(FUNCS), 'bad': bad}, ensure_ascii=False))"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class AnnotationsReadableTest(unittest.TestCase):

    def test_annotations_and_singledispatch(self):
        with tempfile.TemporaryDirectory(prefix="cratix_annrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 4, "用例太少")


if __name__ == "__main__":
    unittest.main()
