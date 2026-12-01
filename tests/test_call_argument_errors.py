"""调用参数错误语义的差分测试（#427）。

**这条曾经真的错**：`def f(a, b)` 被 `f(1, 2, 3)` 调用时，AOT 以前**静默忽略**多余参数 ✅
（返回 3 ✅），而源码报 `TypeError: f() takes 2 positional arguments but 3 were given` ✅ ——
调用方把参数个数写错时，AOT 会**悄悄算出个结果** ✅，这是最危险的一类偏差 ✅。

现在锁定四种错误形态的**类型 + 文案**：多余位置参数 ✅、未知关键字 ✅、
位置-only 参数当关键字传 ✅、同一参数传两次 ✅；外加 `*args/**kwargs` 仍然正常 ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def two(a, b):\\n    return a + b\\n\\n\\ndef only_positional(a, /, b=1):\\n    return a + b\\n\\n\\ndef op_too_many_positional():\\n    try:\\n        return [\\\"ok\\\", two(1, 2, 3)]\\n    except TypeError as exc:\\n        return [\\\"exc\\\", str(exc)]\\n\\n\\ndef op_unknown_keyword():\\n    try:\\n        return [\\\"ok\\\", two(1, 2, c=3)]\\n    except TypeError as exc:\\n        return [\\\"exc\\\", str(exc)]\\n\\n\\ndef op_positional_only_as_keyword():\\n    try:\\n        return [\\\"ok\\\", only_positional(a=1)]\\n    except TypeError as exc:\\n        return [\\\"exc\\\", str(exc)]\\n\\n\\ndef op_duplicate_argument():\\n    try:\\n        return [\\\"ok\\\", two(1, a=2)]\\n    except TypeError as exc:\\n        return [\\\"exc\\\", str(exc)]\\n\\n\\ndef op_vararg_and_kwarg_still_fine():\\n    def collect(*items, **extra):\\n        return [len(items), sorted(extra)]\\n\\n    return [collect(1, 2, 3), collect(), collect(a=1)]\\n\"\nFUNCS = [\"op_too_many_positional\",\"op_unknown_keyword\",\"op_positional_only_as_keyword\",\"op_duplicate_argument\",\"op_vararg_and_kwarg_still_fine\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_args_\"))\nsrc_path = tmp / \"args_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"args_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"args_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class CallArgumentErrorsTest(unittest.TestCase):

    def test_argument_errors_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_argsrun_") as tmp:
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
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            self.assertEqual(data.get("fallback") or [], [], "出现回退：" + repr(data.get("fallback")))
            self.assertGreaterEqual(data["checked"], 5, "用例太少")


if __name__ == "__main__":
    unittest.main()
