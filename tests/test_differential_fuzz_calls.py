"""调用约定 / 参数语义的差分模糊测试。

覆盖：位置+默认+`*args`+仅关键字+`**kwargs` 组合、`*`/`**` 解包（含字面量里的星号解包）、
仅关键字必填、`sorted(key=, reverse=)` 稳定性、`min/max/sum`、`zip` 形式、链式比较、
`:=`、`for/else`、嵌套解包、方法绑定、`functools.partial`。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def helper(a, b=2, *args, key=None, **kwargs):\\n    return [a, b, list(args), key, sorted(kwargs.items())]\\n\\n\\ndef op_positional_and_default():\\n    return [helper(1), helper(1, 3), helper(*[1, 4]), helper(1, *[5, 6, 7])]\\n\\n\\ndef op_keyword_forms():\\n    return [\\n        helper(1, key=\\\"k\\\"),\\n        helper(1, 2, key=\\\"k\\\", extra=5),\\n        helper(1, **{\\\"key\\\": \\\"z\\\", \\\"other\\\": 9}),\\n        helper(*[1, 2, 3], key=\\\"w\\\"),\\n    ]\\n\\n\\ndef op_kwonly_required():\\n    def only_kw(a, *, flag, mode=\\\"m\\\"):\\n        return [a, flag, mode]\\n\\n    return [only_kw(1, flag=True), only_kw(1, flag=False, mode=\\\"z\\\")]\\n\\n\\ndef op_star_unpack_literals():\\n    first = [1, 2]\\n    second = {\\\"x\\\": 3}\\n    merged = [0, *first, 9]\\n    pairs = {**second, \\\"y\\\": 4}\\n    combined = (*first, *[7, 8])\\n    setlike = sorted({*first, 5})\\n    chars = [*\\\"ab\\\"]\\n    empty = [*[], 1]\\n    return [merged, pairs, combined, setlike, chars, empty, {**{}}]\\n\\n\\ndef op_sorted_key_stability():\\n    items = [(\\\"b\\\", 2), (\\\"a\\\", 1), (\\\"c\\\", 2), (\\\"d\\\", 1)]\\n    by_second = sorted(items, key=lambda pair: pair[1])\\n    by_first_desc = sorted(items, key=lambda pair: pair[0], reverse=True)\\n    return [by_second, by_first_desc, sorted([3, 1, 2], reverse=True), sorted([])]\\n\\n\\ndef op_min_max_sum():\\n    values = [4, 1, 9, 5]\\n    words = [\\\"bb\\\", \\\"a\\\", \\\"ccc\\\"]\\n    return [min(values), max(values), sum(values), sum(values, 10), min(words, key=len), max(words, key=len)]\\n\\n\\ndef op_zip_forms():\\n    left = [1, 2, 3]\\n    right = [\\\"a\\\", \\\"b\\\"]\\n    return [list(zip(left, right)), list(zip(left, right, strict=False)), dict(zip(right, left))]\\n\\n\\ndef op_chained_compare():\\n    results = []\\n    for value in (0, 1, 2, 3):\\n        results.append(0 < value < 3)\\n        results.append(1 <= value <= 2 or value == 0)\\n    return results\\n\\n\\ndef op_walrus():\\n    data = [1, 2, 3, 4, 5]\\n    total = 0\\n    trimmed = [value for item in data if (value := item * 2) > 4]\\n    if (count := len(trimmed)) > 1:\\n        total = count\\n    return [trimmed, total, (n := 7) + n]\\n\\n\\ndef op_for_else():\\n    log = []\\n    for target in (\\\".\\\", \\\"x\\\"):\\n        for char in [\\\"a\\\", \\\"b\\\"]:\\n            if char == target:\\n                log.append(\\\"found:\\\" + target)\\n                break\\n        else:\\n            log.append(\\\"missing:\\\" + target)\\n    return log\\n\\n\\ndef op_unpack_targets():\\n    a, (b, c) = 1, (2, 3)\\n    first, *middle, last = range(5)\\n    (x, y), z = (\\\"k\\\", \\\"v\\\"), [9]\\n    return [a, b, c, first, middle, last, x, y, z]\\n\\n\\ndef op_method_binding():\\n    text = \\\"abc\\\"\\n    upper = text.upper\\n    adder = (1).__add__\\n    return [upper(), adder(2), str.upper(\\\"x\\\"), list.append]\\n\\n\\ndef op_lambda_and_functools():\\n    import functools\\n\\n    pairs = [(\\\"a\\\", 2), (\\\"b\\\", 1)]\\n    key = functools.partial(min, 5)\\n    mapper = functools.partial(map, lambda v: v + 1)\\n    return [key(7), list(mapper([1, 2])), sorted(pairs, key=functools.itemgetter(1))]\\n\"\nFUNCS = [\"op_positional_and_default\",\"op_keyword_forms\",\"op_kwonly_required\",\"op_star_unpack_literals\",\"op_sorted_key_stability\",\"op_min_max_sum\",\"op_zip_forms\",\"op_chained_compare\",\"op_walrus\",\"op_for_else\",\"op_unpack_targets\",\"op_method_binding\",\"op_lambda_and_functools\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_callfuzz_\"))\nsrc_path = tmp / \"callfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"callfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"callfuzz_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class CallConventionFuzzTest(unittest.TestCase):

    def test_call_semantics_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_callfuzzrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 12, "用例太少")
            self.assertEqual(data.get("fallback") or [], [],
                             "调用约定用例出现回退：" + repr(data.get("fallback")[:10]))


if __name__ == "__main__":
    unittest.main()
