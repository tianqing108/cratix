"""注解可读性与 `singledispatch`（#460 / #477）。

三条口径：

1. **模块级**被装饰的函数：`register(func)` ✅ 能用（#460）；
2. **内层**带注解的函数：`annotationlib.get_annotations()` ✅ 可读，**调用两次不崩** ✅（#477）；
3. **内层** `register(func)` ✗ **不支持**（`TypeError`）—— 这是 #477 的**回滚**结果：
   装 `__annotate__` 能让它"能跑"，但内层函数**第二次**调用会访问违例（6 行最小复现：
   第一次正常、第二次 `0xC0000005`）。**宁可注解读不到也不崩。**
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

SOURCE = "from functools import singledispatch\n\n\n@singledispatch\ndef conv(value):\n    return 'base'\n\n\n@conv.register\ndef _(value: int):\n    return 'int'\n\n\ndef op_module_level():\n    return [conv(1), conv(1.5)]\n\n\ndef op_module_annotations():\n    import annotationlib\n    return [conv.__annotations__ if hasattr(conv, '__annotations__') else {},\n            annotationlib.get_annotations(conv)]\n\n\ndef op_inner_annotations():\n    import annotationlib\n\n    def helper(value: int, extra: str = 'x') -> str:\n        return str(value) + extra\n\n    first = annotationlib.get_annotations(helper)\n    second = annotationlib.get_annotations(helper)\n    return [first, second, helper(3)]\n"
FUNCS = ["op_module_level", "op_module_annotations", "op_inner_annotations"]

CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = json.loads(sys.argv[3])\nFUNCS = json.loads(sys.argv[4])\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_ann_'))\nsrc_path = tmp / 'ann_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'ann_mod')\nif not mc.module_ok:\n    print(json.dumps({'ok': False, 'reason': mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {'__name__': 'ann_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\ndef outcome(fn):\n    try:\n        return ['ok', repr(fn())]\n    except BaseException as exc:\n        return ['exc', type(exc).__name__, str(exc)[:60]]\n\nbad = []\ndetail = {}\nfor name in FUNCS:\n    expected = outcome(lambda f=ns[name]: f())\n    actual = outcome(lambda f=getattr(aot, name): f())\n    # 再调一次：以前 #477 的崩就出现在第二次\n    again = outcome(lambda f=getattr(aot, name): f())\n    detail[name] = {'expected': expected, 'actual': actual, 'again': again}\n    if expected[0] == 'ok' and actual != expected:\n        bad.append({'op': name, 'expected': expected, 'actual': actual})\n\nprint(json.dumps({'ok': True, 'detail': detail, 'bad': bad}, ensure_ascii=False))"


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
            detail = data["detail"]
            # **第二次调用也要一致**：这是 #477 那个崩的回归位
            self.assertEqual(detail["op_inner_annotations"]["again"], detail["op_inner_annotations"]["actual"])
            self.assertEqual(detail["op_module_level"]["again"], detail["op_module_level"]["actual"])


if __name__ == "__main__":
    unittest.main()
