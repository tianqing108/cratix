"""内层函数的 `inspect.signature` 要带**默认值**（#459）；没有签名的情形也钉住 ✅。

两条口径 ✅：

1. **有非常量默认值的内层 def** ✅（走闭包工厂 ✅）：`__signature__` 里现在**带默认值** ✅ ——
   以前只有参数名字 ✅，`inspect.signature(helper)` 看不到 `extra=base` ✅。
2. **没有捕获 / 默认值 / 装饰器 / 注解的内层 def** ✅：它是**原生 C 函数** ✅，
   `inspect.signature` 会抛 `ValueError: no signature found for builtin` ✅ ——
   这是 `docs/limitations.md` 里**写明**的取舍 ✅（省掉一层 Python wrapper 的开销 ✅）。这条只**钉住我们的行为** ✅。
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

SOURCE = "def op_inner_default(flag):\n    base = 10 if flag else 20\n\n    def helper(value, extra=base):\n        return value + extra\n\n    import inspect\n    sig = inspect.signature(helper)\n    names = [param.name for param in sig.parameters.values()]\n    defaults = [repr(param.default) for param in sig.parameters.values()]\n    return [names, defaults, helper(1), helper(1, 5)]\n\n\ndef op_inner_plain():\n    def helper(value):\n        return value * 2\n\n    import inspect\n    try:\n        inspect.signature(helper)\n    except ValueError as exc:\n        return ['valueerror', str(exc)[:40]]\n    return ['signature-ok', helper(3)]\n"
FUNCS = ["op_inner_default", "op_inner_plain"]

CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = json.loads(sys.argv[3])\nFUNCS = json.loads(sys.argv[4])\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_sig_'))\nsrc_path = tmp / 'sig_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'sig_mod')\nif not mc.module_ok:\n    print(json.dumps({'ok': False, 'why': 'module_ok', 'reason': mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {'__name__': 'sig_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\ndef outcome(fn):\n    try:\n        return ['ok', repr(fn())]\n    except BaseException as exc:\n        return ['exc', type(exc).__name__, str(exc)[:100]]\n\nbad = []\nfor name, arg in (('op_inner_default', True), ('op_inner_default', False)):\n    expected = outcome(lambda f=ns[name], a=arg: f(a))\n    actual = outcome(lambda f=getattr(aot, name), a=arg: f(a))\n    if expected != actual:\n        bad.append({'op': name + str(arg), 'expected': expected, 'actual': actual})\n\n# **已知取舍**：没有捕获/默认值/装饰器的内层 def 是原生 C 函数，没有签名。\nplain_aot = outcome(lambda f=getattr(aot, 'op_inner_plain'): f())\nplain_src = outcome(lambda f=ns['op_inner_plain']: f())\nprint(json.dumps({'ok': True, 'checked': 2, 'bad': bad,\n                  'plain_aot': plain_aot, 'plain_src': plain_src}, ensure_ascii=False))"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ClosureSignatureTest(unittest.TestCase):

    def test_signature_includes_defaults(self):
        with tempfile.TemporaryDirectory(prefix="cratix_sigrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC), json.dumps(SOURCE), json.dumps(FUNCS)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2000:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            # **钉住已知取舍**：原生 C 路径的内层 def 没有签名
            self.assertEqual(data["plain_aot"][0], "ok", data["plain_aot"])
            self.assertIn("valueerror", data["plain_aot"][1], data["plain_aot"])
            self.assertIn("signature-ok", data["plain_src"][1], data["plain_src"])


if __name__ == "__main__":
    unittest.main()
