"""内建类型方法面的差分模糊测试（#419）。

覆盖 list/dict/str/bytes/set/tuple/int/float 的常用方法，以及 dict 合并运算符、链式比较、
slice 对象、frozenset 与 Counter。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_list_sort():\\n    values = [3, 1, 2]\\n    values.sort()\\n    words = [\\\"bb\\\", \\\"a\\\", \\\"ccc\\\"]\\n    words.sort(key=len)\\n    rev = [1, 3, 2]\\n    rev.sort(reverse=True)\\n    return [values, words, rev, sorted([\\\"b\\\", \\\"a\\\"], key=str.upper)]\\n\\n\\ndef op_list_mutation():\\n    values = [1, 2]\\n    values.append(3)\\n    values.extend([4, 5])\\n    values.insert(0, 0)\\n    popped = values.pop()\\n    values.remove(2)\\n    return [values, popped, values.index(3), values.count(1)]\\n\\n\\ndef op_dict_merge():\\n    left = {\\\"a\\\": 1}\\n    right = {\\\"b\\\": 2, \\\"a\\\": 9}\\n    merged = left | right\\n    left |= {\\\"c\\\": 3}\\n    return [merged, left, dict.fromkeys(\\\"ab\\\", 0), {**right, \\\"d\\\": 4}]\\n\\n\\ndef op_str_prefix_suffix():\\n    text = \\\"report.csv\\\"\\n    return [\\n        text.removeprefix(\\\"report\\\"),\\n        text.removesuffix(\\\".csv\\\"),\\n        \\\"7\\\".zfill(3),\\n        \\\"ab\\\".ljust(4, \\\"-\\\"),\\n        \\\"ab\\\".rjust(4, \\\"-\\\"),\\n        \\\"ab\\\".center(6, \\\"=\\\"),\\n    ]\\n\\n\\ndef op_str_splitlines_translate():\\n    text = \\\"one\\\" + chr(10) + \\\"two\\\" + chr(10) + \\\"three\\\"\\n    table = str.maketrans({\\\"a\\\": \\\"4\\\", \\\"e\\\": \\\"3\\\"})\\n    return [text.splitlines(), text.splitlines(keepends=True), \\\"cafe\\\".translate(table), \\\"a-b-c\\\".partition(\\\"-\\\"), \\\"a-b-c\\\".rpartition(\\\"-\\\")]\\n\\n\\ndef op_bytes_ops():\\n    raw = b\\\"hello\\\"\\n    buffer = bytearray(raw)\\n    buffer.append(33)\\n    return [raw.upper(), raw.find(b\\\"ll\\\"), raw.replace(b\\\"l\\\", b\\\"L\\\"), bytes(buffer), buffer.decode(\\\"ascii\\\")]\\n\\n\\ndef op_set_methods():\\n    left = {1, 2, 3}\\n    right = {1, 2}\\n    return [right.issubset(left), left.issuperset(right), left.union({4}), left.difference({1}), left.intersection({2, 9}), sorted(left.symmetric_difference({3, 4}))]\\n\\n\\ndef op_tuple_ops():\\n    pair = (1, 2, 2, 3)\\n    return [pair.count(2), pair.index(2), pair[1:3], list(reversed(pair)), sorted(set(pair))]\\n\\n\\ndef op_int_float_ops():\\n    return [\\n        (255).bit_length(),\\n        (255).to_bytes(2, \\\"big\\\"),\\n        int.from_bytes(b\\\"\\\\x01\\\\x00\\\", \\\"big\\\"),\\n        (3.75).is_integer(),\\n        (4.0).as_integer_ratio(),\\n        divmod(17, 5),\\n        round(2.675, 2),\\n        abs(-3),\\n        pow(2, 10),\\n    ]\\n\\n\\ndef op_chained_comparisons():\\n    a, b, c = 1, 2, 3\\n    return [a < b < c, a < b > c, 1 <= a <= 1, a != b != 3]\\n\\n\\ndef op_slice_objects():\\n    values = list(range(10))\\n    chunk = slice(2, 8, 2)\\n    return [values[chunk], values[::3], values[::-2][:3], values[1:2], len(values[3:3])]\\n\\n\\ndef op_frozenset_and_counter():\\n    from collections import Counter\\n\\n    frozen = frozenset(\\\"abca\\\")\\n    counter = Counter(\\\"abca\\\")\\n    counter.subtract(\\\"a\\\")\\n    return [sorted(frozen), len(frozen), counter[\\\"a\\\"], sorted(counter.items()), counter.total()]\\n\"\nFUNCS = [\"op_list_sort\",\"op_list_mutation\",\"op_dict_merge\",\"op_str_prefix_suffix\",\"op_str_splitlines_translate\",\"op_bytes_ops\",\"op_set_methods\",\"op_tuple_ops\",\"op_int_float_ops\",\"op_chained_comparisons\",\"op_slice_objects\",\"op_frozenset_and_counter\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_builtins_\"))\nsrc_path = tmp / \"builtins_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"builtins_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"builtins_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class BuiltinMethodSurfaceFuzzTest(unittest.TestCase):

    def test_builtin_methods_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_builtinsrun_") as tmp:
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
            self.assertEqual(data.get("fallback") or [], [], "出现回退：" + repr(data.get("fallback")[:10]))
            self.assertGreaterEqual(data["checked"], 12, "用例太少")


if __name__ == "__main__":
    unittest.main()
