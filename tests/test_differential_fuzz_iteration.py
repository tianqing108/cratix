"""迭代协议与容器协议的差分模糊测试。

覆盖：自定义 `__iter__`/`__next__`、`__contains__`/`__len__`/`__getitem__`（含只实现 `__getitem__` 的旧式迭代）、
dict 视图与迭代中修改、dict 方法、set 运算与原地修改、`reversed`/`enumerate(start)`、
`any`/`all`/`sum`/`min`/`max` 的生成器形式、`zip(strict=True)`、成员判断矩阵、`list.count/index`、`min/max(default=)`。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class CountDown:\\n    def __init__(self, start):\\n        self.current = start\\n\\n    def __iter__(self):\\n        return self\\n\\n    def __next__(self):\\n        if self.current <= 0:\\n            raise StopIteration\\n        value = self.current\\n        self.current -= 1\\n        return value\\n\\n\\nclass Bag:\\n    def __init__(self, items):\\n        self.items = list(items)\\n\\n    def __contains__(self, value):\\n        return value in self.items\\n\\n    def __len__(self):\\n        return len(self.items)\\n\\n    def __getitem__(self, index):\\n        return self.items[index]\\n\\n\\nclass Sparse:\\n    def __init__(self):\\n        self.data = {0: 'a', 2: 'c'}\\n\\n    def __getitem__(self, index):\\n        if index >= 4:\\n            raise IndexError(index)\\n        return self.data.get(index, '.')\\n\\n\\ndef op_iter_protocol():\\n    return [list(CountDown(3)), sum(CountDown(4)), [v * 2 for v in CountDown(2)]]\\n\\n\\ndef op_contains_len_getitem():\\n    bag = Bag([1, 2, 3])\\n    return [2 in bag, 9 in bag, len(bag), bag[1], bag[-1], list(bag)]\\n\\n\\ndef op_getitem_only_iteration():\\n    sparse = Sparse()\\n    return [list(sparse), [c for c in sparse]]\\n\\n\\ndef op_dict_views():\\n    data = {\\\"a\\\": 1, \\\"b\\\": 2, \\\"c\\\": 3}\\n    keys = list(data.keys())\\n    values = list(data.values())\\n    items = list(data.items())\\n    return [keys, values, items, sum(data.values()), sorted(data), \\\"a\\\" in data, dict(data.items())]\\n\\n\\ndef op_dict_mutation_guard():\\n    data = {\\\"a\\\": 1, \\\"b\\\": 2}\\n    message = \\\"none\\\"\\n    try:\\n        for key in data:\\n            if key == \\\"a\\\":\\n                data[\\\"c\\\"] = 3\\n    except RuntimeError as exc:\\n        message = type(exc).__name__\\n    return [message, sorted(data)]\\n\\n\\ndef op_dict_methods():\\n    data = {\\\"a\\\": 1}\\n    data.setdefault(\\\"b\\\", 2)\\n    data.setdefault(\\\"a\\\", 9)\\n    data.update({\\\"c\\\": 3})\\n    popped = data.pop(\\\"b\\\")\\n    missing = data.pop(\\\"zz\\\", \\\"dflt\\\")\\n    return [sorted(data.items()), popped, missing, data.get(\\\"a\\\"), data.get(\\\"q\\\"), len(data)]\\n\\n\\ndef op_set_operations():\\n    left = {1, 2, 3}\\n    right = {3, 4}\\n    return [sorted(left | right), sorted(left & right), sorted(left - right), sorted(left ^ right), left <= {1, 2, 3, 4}, left.isdisjoint({9})]\\n\\n\\ndef op_set_mutation():\\n    values = set()\\n    values.add(1)\\n    values.add(1)\\n    values.discard(2)\\n    values.update([3, 4])\\n    removed = values.pop() if False else \\\"skip\\\"\\n    try:\\n        values.remove(99)\\n    except KeyError as exc:\\n        removed = type(exc).__name__\\n    return [sorted(values), removed, len(values)]\\n\\n\\ndef op_reversed_enumerate():\\n    values = [3, 1, 2]\\n    return [list(reversed(values)), sorted(values), [i for i, v in enumerate(values)], [i for i, v in enumerate(values, 10)], list(enumerate(\\\"ab\\\"))]\\n\\n\\ndef op_any_all_generators():\\n    values = [0, 1, 2]\\n    return [any(v > 1 for v in values), all(v >= 0 for v in values), any([]), all([]), sum(v * 2 for v in values), max(v for v in values), min(v for v in values)]\\n\\n\\ndef op_zip_stop_and_strict():\\n    strict_error = \\\"none\\\"\\n    try:\\n        list(zip([1, 2], [3], strict=True))\\n    except ValueError as exc:\\n        strict_error = type(exc).__name__\\n    return [list(zip([1, 2, 3], \\\"ab\\\")), list(zip()), strict_error]\\n\\n\\ndef op_membership_matrix():\\n    text = \\\"hello\\\"\\n    values = [1, 2]\\n    mapping = {\\\"k\\\": 1}\\n    tags = {\\\"a\\\", \\\"b\\\"}\\n    return [\\\"ell\\\" in text, \\\"z\\\" in text, 2 in values, 3 in values, \\\"k\\\" in mapping, \\\"v\\\" in mapping, \\\"a\\\" in tags, \\\"z\\\" in tags]\\n\\n\\ndef op_list_search():\\n    values = [1, 2, 2, 3]\\n    return [values.count(2), values.index(2), values.index(3), list(reversed(values)), values[::-1], sorted(set(values))]\\n\\n\\ndef op_min_max_defaults():\\n    pairs = [(\\\"a\\\", 2), (\\\"b\\\", 1)]\\n    return [min(pairs, key=lambda p: p[1])[0], max(pairs, key=lambda p: p[1])[0], min([], default=None), max([], default=\\\"none\\\")]\\n\\n\\ndef op_counter_defaultdict():\\n    from collections import Counter, defaultdict, deque\\n\\n    counter = Counter(\\\"abca\\\")\\n    counter.update([\\\"c\\\", \\\"c\\\"])\\n    grouped = defaultdict(list)\\n    for word in (\\\"aa\\\", \\\"ab\\\", \\\"bb\\\"):\\n        grouped[word[0]].append(word)\\n    dq = deque([1, 2, 3], maxlen=3)\\n    dq.appendleft(0)\\n    return [counter.most_common(2), sorted(grouped.items()), list(dq), max(dq), min(dq)]\\n\\n\\ndef op_itertools():\\n    import itertools\\n\\n    return [\\n        list(itertools.islice(itertools.count(5), 4)),\\n        list(itertools.chain(\\\"ab\\\", [1, 2])),\\n        [(key, [v for _, v in group]) for key, group in itertools.groupby(\\\"aabbbcc\\\", key=lambda c: c)],\\n        list(itertools.pairwise([1, 2, 3])),\\n        list(itertools.accumulate([1, 2, 3])),\\n    ]\\n\\n\\ndef op_heapq_bisect():\\n    import bisect\\n    import heapq\\n\\n    values = [5, 1, 4]\\n    heapq.heapify(values)\\n    first = heapq.heappop(values)\\n    ordered = [3, 5, 7]\\n    return [first, values, heapq.nsmallest(1, [9, 2]), bisect.bisect_left(ordered, 5), bisect.bisect_right(ordered, 5), bisect.insort(ordered, 4) or ordered]\\n\\n\\ndef op_reduce_and_nested_comprehension():\\n    import functools\\n\\n    grid = [[1, 2], [3, 4]]\\n    flat = [value for row in grid for value in row if value % 2 == 0]\\n    pairs = {(x, y) for x in range(2) for y in range(2) if x != y}\\n    nested = {key: [v * key for v in range(3)] for key in (1, 2)}\\n    return [flat, sorted(pairs), nested, functools.reduce(lambda a, b: a * b, [1, 2, 3, 4], 1)]\\n\\n\\ndef op_view_consumers():\\n    data = {\\\"a\\\": 1, \\\"b\\\": 2}\\n    return [\\n        \\\",\\\".join(sorted(data.keys())),\\n        sum(data.values()),\\n        sorted(data.items(), key=lambda item: item[1]),\\n        list(map(str, data.keys())),\\n        dict.fromkeys(\\\"ab\\\", 7),\\n    ]\\n\"\nFUNCS = [\"op_iter_protocol\", \"op_contains_len_getitem\", \"op_getitem_only_iteration\", \"op_dict_views\", \"op_dict_mutation_guard\", \"op_dict_methods\", \"op_set_operations\", \"op_set_mutation\", \"op_reversed_enumerate\", \"op_any_all_generators\", \"op_zip_stop_and_strict\", \"op_membership_matrix\", \"op_list_search\", \"op_min_max_defaults\", \"op_counter_defaultdict\", \"op_itertools\", \"op_heapq_bisect\", \"op_reduce_and_nested_comprehension\", \"op_view_consumers\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_iterfuzz_\"))\nsrc_path = tmp / \"iterfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"iterfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"iterfuzz_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class IterationFuzzTest(unittest.TestCase):

    def test_iteration_protocols_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_iterfuzzrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 18, "用例太少")


if __name__ == "__main__":
    unittest.main()
