"""鸭子类型（dunder 协议）差分模糊测试（#397）。

覆盖：`__call__`、`__bool__`、`__hash__`/`__eq__`/`__lt__`（集合去重 + 字典键 + 排序）、
`__format__`/`__bytes__`/`__index__`、`__reversed__`、`dict.__missing__`、
`__enter__`/`__exit__`（含抑制异常）、`__set_name__`、`__init_subclass__`。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class Adder:\\n    def __init__(self, base):\\n        self.base = base\\n\\n    def __call__(self, value):\\n        return self.base + value\\n\\n\\nclass Truthy:\\n    def __init__(self, flag):\\n        self.flag = flag\\n\\n    def __bool__(self):\\n        return self.flag\\n\\n\\nclass Key:\\n    def __init__(self, name):\\n        self.name = name\\n\\n    def __hash__(self):\\n        return hash(self.name)\\n\\n    def __eq__(self, other):\\n        return isinstance(other, Key) and other.name == self.name\\n\\n    def __lt__(self, other):\\n        return self.name < other.name\\n\\n\\nclass Size:\\n    def __init__(self, value):\\n        self.value = value\\n\\n    def __format__(self, spec):\\n        return format(str(self.value), spec)\\n\\n    def __bytes__(self):\\n        return self.value.encode()\\n\\n    def __index__(self):\\n        return len(self.value)\\n\\n\\nclass Reverse:\\n    def __init__(self, items):\\n        self.items = list(items)\\n\\n    def __len__(self):\\n        return len(self.items)\\n\\n    def __getitem__(self, index):\\n        return self.items[index]\\n\\n    def __reversed__(self):\\n        return iter(self.items[::-1])\\n\\n\\nclass DefaultDict(dict):\\n    def __missing__(self, key):\\n        return \\\"missing:\\\" + str(key)\\n\\n\\nclass Guard:\\n    def __init__(self, swallow):\\n        self.swallow = swallow\\n        self.log = []\\n\\n    def __enter__(self):\\n        self.log.append(\\\"enter\\\")\\n        return self\\n\\n    def __exit__(self, kind, value, tb):\\n        self.log.append(\\\"exit:\\\" + (kind.__name__ if kind else \\\"none\\\"))\\n        return self.swallow\\n\\n\\nclass Named:\\n    def __set_name__(self, owner, name):\\n        self.bound = owner.__name__ + \\\".\\\" + name\\n\\n\\nclass Base:\\n    registry = []\\n\\n    def __init_subclass__(cls, **kwargs):\\n        super().__init_subclass__(**kwargs)\\n        Base.registry.append(cls.__name__)\\n\\n\\nclass Child(Base):\\n    pass\\n\\n\\nclass Child2(Base):\\n    pass\\n\\n\\ndef op_call():\\n    add = Adder(10)\\n    return [add(5), add(-3), [add(v) for v in (1, 2)]]\\n\\n\\ndef op_bool():\\n    return [bool(Truthy(True)), bool(Truthy(False)), 1 if Truthy(False) else 0, all([Truthy(True), Truthy(True)])]\\n\\n\\ndef op_hash_eq_sort():\\n    keys = {Key(\\\"b\\\"), Key(\\\"a\\\"), Key(\\\"b\\\")}\\n    mapping = {Key(\\\"x\\\"): 1}\\n    return [len(keys), Key(\\\"a\\\") in keys, Key(\\\"z\\\") in keys, mapping[Key(\\\"x\\\")], [k.name for k in sorted(keys)]]\\n\\n\\ndef op_format_bytes_index():\\n    size = Size(\\\"abc\\\")\\n    text = \\\"x\\\" * size\\n    return [format(size, \\\">5\\\"), bytes(size), text, len(text)]\\n\\n\\ndef op_reversed_protocol():\\n    rev = Reverse([1, 2, 3])\\n    return [list(reversed(rev)), [v for v in rev], len(rev), rev[0], rev[-1]]\\n\\n\\ndef op_missing():\\n    data = DefaultDict({\\\"a\\\": 1})\\n    return [data[\\\"a\\\"], data[\\\"b\\\"], \\\"b\\\" in data, len(data), sorted(data.items())]\\n\\n\\ndef op_context_manager():\\n    guard = Guard(False)\\n    with guard as handle:\\n        handle.log.append(\\\"body\\\")\\n    quiet = Guard(True)\\n    with quiet:\\n        raise ValueError(\\\"boom\\\")\\n    return [guard.log, quiet.log]\\n\\n\\ndef op_set_name():\\n    class Holder:\\n        field = Named()\\n\\n    return [Holder.field.bound, type(Holder.field).__name__]\\n\\n\\ndef op_init_subclass():\\n    return [list(Base.registry), len(Base.registry)]\\n\\n\\nclass Money:\\n    def __init__(self, amount):\\n        self.amount = amount\\n\\n    def __add__(self, other):\\n        if isinstance(other, Money):\\n            return Money(self.amount + other.amount)\\n        return Money(self.amount + other)\\n\\n    def __radd__(self, other):\\n        return Money(other + self.amount)\\n\\n    def __iadd__(self, other):\\n        self.amount = self.amount + other\\n        return self\\n\\n    def __eq__(self, other):\\n        if not isinstance(other, Money):\\n            return NotImplemented\\n        return self.amount == other.amount\\n\\n    def __repr__(self):\\n        return \\\"Money(\\\" + str(self.amount) + \\\")\\\"\\n\\n    def __str__(self):\\n        return \\\"$\\\" + str(self.amount)\\n\\n\\nclass Slotted:\\n    __slots__ = (\\\"value\\\",)\\n\\n    def __init__(self, value):\\n        self.value = value\\n\\n\\ndef op_reflected_and_inplace():\\n    cash = Money(5)\\n    left = 3 + cash\\n    total = Money(1)\\n    total += 4\\n    return [repr(left), repr(cash + 2), repr(cash + Money(2)), repr(total), str(Money(7))]\\n\\n\\ndef op_notimplemented_eq():\\n    cash = Money(5)\\n    same = Money(5)\\n    # **\\u4e0d\\u53ef\\u54c8\\u5e0c**\\uff08\\u5b9a\\u4e49\\u4e86 __eq__ \\u6ca1\\u5b9a\\u4e49 __hash__ \\u2705\\uff09\\uff1a\\u6d88\\u606f\\u91cc\\u5e26\\u6a21\\u5757\\u540d \\u2705\\uff0c\\u53ea\\u6bd4\\\"\\u4f1a\\u4e0d\\u4f1a\\u62a5\\\" \\u2705\\u3002\\n    try:\\n        unhashable = cash in {Money(5)}\\n    except TypeError as exc:\\n        unhashable = type(exc).__name__\\n    return [cash == same, cash == 5, cash in [Money(5)], unhashable]\\n\\n\\ndef op_slots():\\n    item = Slotted(3)\\n    barred = \\\"no\\\"\\n    try:\\n        item.other = 1\\n    except AttributeError as exc:\\n        barred = type(exc).__name__\\n    return [item.value, barred, hasattr(item, \\\"__dict__\\\")]\\n\\n\\ndef op_abstract():\\n    import abc\\n\\n    class Shape(abc.ABC):\\n        @abc.abstractmethod\\n        def area(self):\\n            raise NotImplementedError\\n\\n    class Square(Shape):\\n        def __init__(self, side):\\n            self.side = side\\n\\n        def area(self):\\n            return self.side * self.side\\n\\n    caught = \\\"none\\\"\\n    try:\\n        Shape()\\n    except TypeError as exc:\\n        caught = type(exc).__name__\\n    return [Square(3).area(), caught, isinstance(Square(1), Shape)]\\n\\n\\ndef op_operator_module():\\n    import operator\\n\\n    values = [3, 1, 2]\\n    return [operator.itemgetter(1)(values), operator.attrgetter(\\\"amount\\\")(Money(9)),\\n            operator.add(2, 3), operator.truth(Money(0)), sorted(values, key=operator.neg)]\\n\"\nFUNCS = [\"op_call\", \"op_bool\", \"op_hash_eq_sort\", \"op_format_bytes_index\", \"op_reversed_protocol\", \"op_missing\", \"op_context_manager\", \"op_set_name\", \"op_init_subclass\", \"op_reflected_and_inplace\", \"op_notimplemented_eq\", \"op_slots\", \"op_abstract\", \"op_operator_module\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_dunderfuzz_\"))\nsrc_path = tmp / \"dunderfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"dunderfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"dunder_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class DunderFuzzTest(unittest.TestCase):

    def test_dunder_protocols_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_dunderrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 14, "用例太少")


if __name__ == "__main__":
    unittest.main()
