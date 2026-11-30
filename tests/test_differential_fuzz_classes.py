"""类语义的差分模糊测试（继承 / super / 运算 / 属性 / 元类 / 序列协议）。

为什么单独一套：类最容易出"语义悄悄偏移"（属性遮蔽、MRO、`super()`、`__slots__`、
`__getattr__`、元类、序列协议）。这里直接与标准库语义逐步比对。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class Base:\\n    kind = \\\"base\\\"\\n\\n    def __init__(self, value):\\n        self.value = value\\n\\n    def describe(self):\\n        return \\\"base:\\\" + str(self.value)\\n\\n    def __add__(self, other):\\n        return Base(self.value + other.value)\\n\\n    def __eq__(self, other):\\n        return isinstance(other, Base) and self.value == other.value\\n\\n    def __hash__(self):\\n        return hash((\\\"base\\\", self.value))\\n\\n    def __len__(self):\\n        return abs(self.value)\\n\\n\\nclass Child(Base):\\n    kind = \\\"child\\\"\\n\\n    def describe(self):\\n        return \\\"child:\\\" + super().describe()\\n\\n    def total(self):\\n        return self.value * 2\\n\\n\\nclass Slot:\\n    __slots__ = (\\\"value\\\", \\\"tag\\\")\\n\\n    def __init__(self, value, tag):\\n        self.value = value\\n        self.tag = tag\\n\\n    def describe(self):\\n        return \\\"slot:%s/%s\\\" % (self.value, self.tag)\\n\\n\\nclass Temp:\\n    def __init__(self, celsius):\\n        self.celsius = celsius\\n\\n    @property\\n    def fahrenheit(self):\\n        return self.celsius * 9 / 5 + 32\\n\\n    @fahrenheit.setter\\n    def fahrenheit(self, value):\\n        self.celsius = (value - 32) * 5 / 9\\n\\n\\nclass Util:\\n    calls = 0\\n\\n    @staticmethod\\n    def double(value):\\n        return value * 2\\n\\n    @classmethod\\n    def make(cls, value):\\n        cls.calls += 1\\n        return cls.__name__ + \\\":\\\" + str(value)\\n\\n\\nclass Proxy:\\n    def __getattr__(self, name):\\n        return \\\"missing:\\\" + name\\n\\n\\nclass Meta(type):\\n    def __new__(mcls, name, bases, ns):\\n        cls = super().__new__(mcls, name, bases, ns)\\n        cls.built = name.upper()\\n        return cls\\n\\n\\nclass Made(metaclass=Meta):\\n    pass\\n\\n\\nclass Vector:\\n    def __init__(self, items):\\n        self.items = list(items)\\n\\n    def __getitem__(self, index):\\n        return self.items[index]\\n\\n    def __len__(self):\\n        return len(self.items)\\n\\n    def __str__(self):\\n        return \\\"vec\\\" + str(self.items)\\n\\n\\nclass Square(Base):\\n    def describe(self):\\n        return \\\"square:\\\" + str(self.value * self.value)\\n\\n\\ndef op_inheritance():\\n    child = Child(3)\\n    return [child.describe(), child.kind, Base.kind, child.total(), isinstance(child, Base)]\\n\\n\\ndef op_super_chain():\\n    return [Child(n).describe() for n in (1, 2)]\\n\\n\\ndef op_operators():\\n    total = Base(2) + Base(5)\\n    return [total.value, Base(2) == Base(2), Base(2) == Base(3), len(Base(-7))]\\n\\n\\ndef op_hash_set():\\n    pairs = {(b.value) for b in [Base(1), Base(1), Base(2)]}\\n    return sorted(pairs)\\n\\n\\ndef op_slots():\\n    slot = Slot(4, \\\"t\\\")\\n    return [slot.describe(), slot.value, slot.tag]\\n\\n\\ndef op_property():\\n    temp = Temp(100)\\n    first = temp.fahrenheit\\n    temp.fahrenheit = 32\\n    return [first, temp.celsius]\\n\\n\\ndef op_static_class():\\n    return [Util.double(21), Util.make(5), Util.make(6), Util.calls]\\n\\n\\ndef op_getattr():\\n    proxy = Proxy()\\n    return [proxy.anything, proxy.other]\\n\\n\\ndef op_metaclass():\\n    return [Made.built, Made.__name__]\\n\\n\\ndef op_sequence():\\n    vector = Vector([1, 2, 3])\\n    return [vector[0], vector[-1], len(vector), str(vector)]\\n\\n\\ndef op_mro():\\n    return [Square(3).describe(), Square(3).kind, isinstance(Square(1), Child)]\\n\\n\\ndef op_class_attrs():\\n    class Local:\\n        tag = \\\"local\\\"\\n        count = 2\\n\\n        def __init__(self):\\n            self.tag = \\\"instance\\\"\\n\\n        def describe(self):\\n            return self.tag + \\\"/\\\" + Local.tag + \\\"/\\\" + str(Local.count)\\n\\n    return [Local().describe(), Local.tag]\\n\\n\\ndef op_nested_class_closure():\\n    class Holder:\\n        def __init__(self, n):\\n            self.n = n\\n\\n        def make(self):\\n            def get():\\n                return self.n * 3\\n            return get\\n\\n    return [Holder(4).make()(), Holder(0).make()()]\\n\"\n\nFUNCS = [\n    \"op_inheritance\", \"op_super_chain\", \"op_operators\", \"op_hash_set\", \"op_slots\",\n    \"op_property\", \"op_static_class\", \"op_getattr\", \"op_metaclass\", \"op_sequence\",\n    \"op_mro\", \"op_class_attrs\", \"op_nested_class_closure\",\n]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_classfuzz_\"))\nsrc_path = tmp / \"classfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"classfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"classfuzz_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ClassFuzzTest(unittest.TestCase):

    def test_class_semantics_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_classfuzzrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 10, "用例太少")
            self.assertEqual(data.get("fallback") or [], [],
                             "类语义用例出现回退：" + repr(data.get("fallback")[:10]))


if __name__ == "__main__":
    unittest.main()
