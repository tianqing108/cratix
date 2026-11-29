"""类/继承/属性/运算符 差分模糊测试 ✅。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


CHILD = r'''
import json, random, sys, tempfile
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from cratix.compiler import driver, loader

rng = random.Random(20261202)

BLOCKS = [
    """
class A{i}:
    def __init__(self, v):
        self.v = v

    def add(self, k):
        return self.v + k

    def twice(self):
        return self.add(self.v)

def use{i}(n):
    obj = A{i}(n)
    return [obj.add({a}), obj.twice(), obj.v]
    """,
    """
class P{i}:
    def __init__(self, v):
        self._v = v

    @property
    def v(self):
        return self._v * {a}

    @v.setter
    def v(self, value):
        self._v = value + {b}

def use{i}(n):
    obj = P{i}(n)
    obj.v = {c}
    return [obj.v, P{i}.v.__class__.__name__]
    """,
    """
class Base{i}:
    def value(self):
        return {a}

class Child{i}(Base{i}):
    def value(self):
        return super().value() + {b}

def use{i}(n):
    obj = Child{i}()
    return [obj.value(), Base{i}().value()]
    """,
    """
class Num{i}:
    def __init__(self, v):
        self.v = v

    def __add__(self, other):
        return Num{i}(self.v + other.v)

    def __eq__(self, other):
        return self.v == other.v

    def __repr__(self):
        return "N" + str(self.v)

def use{i}(n):
    a = Num{i}(n)
    b = Num{i}({a})
    return [repr(a + b), a == Num{i}(n), a == b]
    """,
    """
class Util{i}:
    factor = {a}

    @classmethod
    def make(cls, v):
        return cls.factor * v

    @staticmethod
    def twice(v):
        return v * 2

def use{i}(n):
    return [Util{i}.make(n), Util{i}.twice(n), Util{i}.factor]
    """,
    """
class One{i}:
    def __init__(self, v):
        self.v = v

    def twice(self):
        return self.v * 2

class Two{i}:
    def run(self, n):
        one = One{i}(n)
        total = 0
        for i in range({a}):
            total = total + one.twice() + one.v
        return total

def use{i}(n):
    return [Two{i}().run(n), One{i}(n).twice()]
    """,
]


COUNT = 36
parts = []
for i in range(COUNT):
    block = rng.choice(BLOCKS).format(
        i=i, a=rng.randint(1, 5), b=rng.randint(0, 4), c=rng.randint(1, 6)
    )
    parts.append(block)
source = chr(10).join(parts)

tmp = Path(tempfile.mkdtemp(prefix="cratix_cfuzz_"))
src_path = tmp / "cfuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "cfuzz_mod")
if not mc.module_ok:
    print(json.dumps({"ok": False, "why": "module_ok", "reason": mc.module_reason}))
    sys.exit(0)
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {}
exec(compile(source, str(src_path), "exec"), ns)


def call(fn, n):
    try:
        return ["ok", repr(fn(n))]
    except BaseException as exc:
        return ["exc", type(exc).__name__]


bad = []
checked = 0
for i in range(COUNT):
    name = "use%d" % i
    for n in (0, 1, 3, -2):
        expected = call(ns[name], n)
        actual = call(getattr(aot, name), n)
        checked += 1
        if expected != actual:
            bad.append({"func": name, "n": n, "expected": expected, "actual": actual})
            if len(bad) >= 5:
                break
    if len(bad) >= 5:
        break

print(json.dumps({
    "ok": True,
    "checked": checked,
    "aot_funcs": len(mc.supported_names),
    "fallback": sorted(mc.fallback_names)[:5],
    "bad": bad,
}))
'''


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ClassFuzzTest(unittest.TestCase):

    def test_random_classes_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_cfuzzrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(__import__("os").environ)
            env["PYTHONPATH"] = str(SRC) + __import__("os").pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC)],
                env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=900,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2000:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertGreaterEqual(data["checked"], 140, "比较次数太少")
            # **不许回退** ✅：类/属性/运算符都该进 AOT ✅（否则这条用例没测到代码生成 ✅）。
            self.assertEqual(data["fallback"], [], "出现函数回退：" + repr(data["fallback"]))
            self.assertGreaterEqual(data["aot_funcs"], 100, "AOT 函数太少：" + str(data["aot_funcs"]))
            self.assertEqual(data["bad"], [], "AOT 与源码结果不一致：" + repr(data["bad"]))


if __name__ == "__main__":
    unittest.main()
