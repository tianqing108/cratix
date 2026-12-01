"""数字与算术的差分（#449）。

**为什么高危** ✅：整数优化把局部**只当 `long long` 存** ✅（`int_safe` ✅），
而 Python 的整数是**任意精度** ✅ —— 一旦某条路径忘了"溢出就退回对象" ✅，结果就悄悄变 ✅。
另外**负数取余/整除**的符号规则 ✅、`bool` 当整数 ✅、`int`/`float` 混算 ✅ 也都是经典坑 ✅。

覆盖 ✅：四则 + `//` + `%` + `divmod` + `**` ✅、**负数**的 `//`/`%`（六种符号组合 ✅）、
浮点四则与 `round` ✅、`0.1+0.2` 这类精度事实 ✅、`inf`/`nan` ✅、int/float 混算 ✅、
位运算（含负数 ✅）、`bool` 参与算术 ✅、比较与链式比较 ✅、除零的三种错误 ✅、
`pow` 三参（含模逆 ✅）、`Decimal`/`Fraction` ✅、大整数（`2 ** 100` ✅）、`abs`/`round`（银行家舍入 ✅）、`int()` 各种进制 ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_int_arithmetic():\\n    a, b = 17, 5\\n    return [a + b, a - b, a * b, a / b, a // b, a % b, divmod(a, b), a ** 2]\\n\\n\\ndef op_negative_floor_mod():\\n    return [-17 // 5, -17 % 5, 17 // -5, 17 % -5, -17 // -5, -17 % -5]\\n\\n\\ndef op_float_arithmetic():\\n    a, b = 7.5, 2.0\\n    return [a + b, a - b, a * b, a / b, a // b, a % b, divmod(a, b), round(a / 3, 3)]\\n\\n\\ndef op_float_edge():\\n    return [0.1 + 0.2, 1 / 3, 2 ** 0.5, float('inf') > 1e308, abs(-0.0), float('nan') != float('nan')]\\n\\n\\ndef op_int_float_mix():\\n    total = 0\\n    total += 1\\n    total += 2.5\\n    total *= 2\\n    return [total, type(total).__name__, int(total), round(total)]\\n\\n\\ndef op_bit_ops():\\n    a, b = 12, 10\\n    return [a & b, a | b, a ^ b, ~a, a << 2, a >> 1, -a & 0xFF, -a >> 1]\\n\\n\\ndef op_bool_arithmetic():\\n    flags = [True, False]\\n    return [True + True, True * 3, False - 1, sum(flags), [int(f) for f in flags], True / 2]\\n\\n\\ndef op_comparisons():\\n    return [1 < 2, 2.5 > 2, 1 == 1.0, 1 is 1, 0.1 + 0.2 == 0.3, 3 <= 3, 'a' < 'b', [1] < [2]]\\n\\n\\ndef op_chained_comparison():\\n    value = 5\\n    return [1 < value < 10, 1 < value > 3, 0 < value < 5, value == 5 == 5.0]\\n\\n\\ndef op_divmod_zero():\\n    results = []\\n    for divisor in (0, 2):\\n        try:\\n            results.append(divmod(10, divisor))\\n        except ZeroDivisionError as exc:\\n            results.append('error:' + str(exc))\\n    try:\\n        10 / 0\\n    except ZeroDivisionError:\\n        results.append('div-zero')\\n    try:\\n        10 // 0\\n    except ZeroDivisionError:\\n        results.append('floordiv-zero')\\n    try:\\n        10 % 0\\n    except ZeroDivisionError:\\n        results.append('mod-zero')\\n    return results\\n\\n\\ndef op_pow_negatives():\\n    return [2 ** 3, (-2) ** 3, (-2) ** 2, 2 ** -1, 4 ** 0.5, pow(2, 10, 1000), pow(3, -1, 7)]\\n\\n\\ndef op_decimal_fraction():\\n    from decimal import Decimal\\n    from fractions import Fraction\\n    d = Decimal('1.1')\\n    f = Fraction(1, 3)\\n    return [str(d + Decimal('2.2')), str(f + f), float(f), str(Decimal(1) / Decimal(3)), fraction_str(Fraction(4, 2))]\\n\\n\\ndef fraction_str(value):\\n    return str(value)\\n\\n\\ndef op_int_big():\\n    value = 2 ** 100\\n    return [value > 0, value // (2 ** 50), value % 1000, len(str(value)), value.bit_length()]\\n\\n\\ndef op_abs_round():\\n    return [abs(-5), abs(-5.5), round(2.5), round(3.5), round(-2.5), round(2.567, 2), round(1234, -2)]\\n\\n\\ndef op_int_conversion():\\n    return [int('42'), int('-17'), int(3.99), int(-3.99), float(7), float('2.5'), int('ff', 16), int('101', 2)]\\n\"\nFUNCS = [\"op_int_arithmetic\",\"op_negative_floor_mod\",\"op_float_arithmetic\",\"op_float_edge\",\"op_int_float_mix\",\"op_bit_ops\",\"op_bool_arithmetic\",\"op_comparisons\",\"op_chained_comparison\",\"op_divmod_zero\",\"op_pow_negatives\",\"op_decimal_fraction\",\"op_int_big\",\"op_abs_round\",\"op_int_conversion\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_num_\"))\nsrc_path = tmp / \"num_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"num_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"num_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": sorted(mc.fallback_names)}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class NumericSemanticsTest(unittest.TestCase):

    def test_numbers_and_arithmetic(self):
        with tempfile.TemporaryDirectory(prefix="cratix_numrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 15, "用例太少")


if __name__ == "__main__":
    unittest.main()
