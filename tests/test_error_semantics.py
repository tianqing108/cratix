"""常见**错误路径**的差分测试（#428）。

happy path 一致不代表错误路径一致 ✅ —— #427 就是「多余参数被静默忽略」✅，
结果看起来完全正常 ✅。所以这套专门比**异常类型 + 文案** ✅。

覆盖 ✅：`int('abc')` ✅ / 除零 ✅ / `IndexError` ✅ / `KeyError` ✅ / 不支持的操作数 ✅ /
`len(5)` ✅ / `None` 的属性 ✅ / 调用不可调用对象 ✅ / 不可哈希的键 ✅ /
解包过多 ✅ 与过少 ✅（文案带实际个数 ✅）/ 显式 `raise` ✅ / `StopIteration` ✅ /
跨类型比较 ✅ / `chr(-1)` ✅ / `''.join([1])` ✅ / `sorted(1)` ✅ / `int(None)` ✅ / `bytes([300])` ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_int_from_bad():\\n    return int('abc')\\n\\n\\ndef op_div_zero():\\n    return 1 / 0\\n\\n\\ndef op_index_error():\\n    return [1, 2][5]\\n\\n\\ndef op_key_error():\\n    return {'a': 1}['b']\\n\\n\\ndef op_unsupported_operand():\\n    return 1 + 'x'\\n\\n\\ndef op_len_of_int():\\n    return len(5)\\n\\n\\ndef op_none_attribute():\\n    value = None\\n    return value.missing\\n\\n\\ndef op_call_non_callable():\\n    value = 5\\n    return value()\\n\\n\\ndef op_unhashable_key():\\n    return {[1]: 2}\\n\\n\\ndef op_unpack_too_many():\\n    a, b = [1, 2, 3]\\n    return [a, b]\\n\\n\\ndef op_unpack_too_few():\\n    a, b, c = [1, 2]\\n    return [a, b, c]\\n\\n\\ndef op_bare_raise():\\n    raise RuntimeError('plain')\\n\\n\\ndef op_stop_iteration():\\n    return next(iter([]))\\n\\n\\ndef op_compare_str_int():\\n    return 1 < 'a'\\n\\n\\ndef op_chr_out_of_range():\\n    return chr(-1)\\n\\n\\ndef op_join_non_str():\\n    return ''.join([1])\\n\\n\\ndef op_sorted_int():\\n    return sorted(1)\\n\\n\\ndef op_int_of_none():\\n    return int(None)\\n\\n\\ndef op_bytes_out_of_range():\\n    return bytes([300])\\n\"\nFUNCS = [\"op_int_from_bad\",\"op_div_zero\",\"op_index_error\",\"op_key_error\",\"op_unsupported_operand\",\"op_len_of_int\",\"op_none_attribute\",\"op_call_non_callable\",\"op_unhashable_key\",\"op_unpack_too_many\",\"op_unpack_too_few\",\"op_bare_raise\",\"op_stop_iteration\",\"op_compare_str_int\",\"op_chr_out_of_range\",\"op_join_non_str\",\"op_sorted_int\",\"op_int_of_none\",\"op_bytes_out_of_range\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_errors_\"))\nsrc_path = tmp / \"errors_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"errors_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"errors_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ErrorSemanticsTest(unittest.TestCase):

    def test_error_types_and_messages_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_errorsrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 18, "用例太少")


if __name__ == "__main__":
    unittest.main()
