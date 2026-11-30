"""闭包 / `nonlocal` / 延迟绑定 / 默认参数 / 高阶函数的差分模糊测试。

覆盖：`nonlocal` 计数器、工厂函数捕获参数、循环里默认参数绑定（`i=i` 惯用法）、
闭包修改外层列表、`lambda` 作为参数、方法里返回闭包（捕获 self）、memo 缓存、函数组合。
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


CHILD = r'''
import json, random, sys, tempfile, textwrap
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from cratix.compiler import driver, loader

rng = random.Random(20261206)

TEMPLATES = [
    """
    def counter():
        n = 0

        def step():
            nonlocal n
            n += 1
            return n

        return step

    step = counter()
    out = []
    for _ in items:
        out.append(step())
    return out
    """,
    """
    def build(base):
        def apply(v):
            return base + v
        return apply

    apply = build(10)
    return [apply(v) for v in items]
    """,
    """
    total = 0
    def add(v):
        nonlocal total
        total += v
    for v in items:
        add(v)
    return total
    """,
    """
    fns = []
    for i in range(3):
        def make(i=i):
            return i * 2
        fns.append(make)
    return [f() for f in fns] + list(items)
    """,
    """
    def outer():
        acc = []

        def inner(v):
            acc.append(v * 2)
            return len(acc)

        for v in items:
            inner(v)
        return acc

    return outer()
    """,
    """
    def apply_all(values, fn):
        return [fn(v) for v in values]

    return apply_all(items, lambda v: v + 1) + apply_all(items, lambda v: v * 3)
    """,
    """
    class Holder:
        def __init__(self, value):
            self.value = value

        def make(self):
            def get():
                return self.value * 2
            return get

    holder = Holder(len(items))
    get = holder.make()
    return [get(), holder.value, sorted(items)]
    """,
    """
    cache = {}

    def memo(v):
        if v in cache:
            return cache[v]
        cache[v] = v * v
        return cache[v]

    return [memo(v) for v in items] + [len(cache)]
    """,
    """
    def accumulate(seed):
        state = seed

        def push(v):
            nonlocal state
            state += v
            return state

        return push

    push = accumulate(1)
    return [push(v) for v in items]
    """,
    """
    def compose(f, g):
        def both(v):
            return f(g(v))
        return both

    both = compose(lambda v: v + 100, lambda v: v * 2)
    return [both(v) for v in items]
    """,
]

COUNT = 70
parts = []
for i in range(COUNT):
    body = textwrap.dedent(rng.choice(TEMPLATES)).strip()
    body = chr(10).join("    " + line for line in body.splitlines())
    parts.append("def f%d(items):" % i + chr(10) + body + chr(10))
source = chr(10).join(parts) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_clofuzz_"))
src_path = tmp / "clofuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "clofuzz_mod")
if not mc.module_ok:
    print(json.dumps({"ok": False, "why": "module_ok", "reason": mc.module_reason}))
    sys.exit(0)
fallback_names = sorted(mc.fallback_names)
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {}
exec(compile(source, str(src_path), "exec"), ns)

INPUTS = [[1, 2, 3], [], [0], [5, 5], [-2, 7, 0], [10, 20, 30, 40]]


def call(fn, items):
    try:
        return ["ok", repr(fn(list(items)))]
    except BaseException as exc:
        return ["exc", type(exc).__name__, str(exc)[:80]]


bad = []
checked = 0
for i in range(COUNT):
    name = "f%d" % i
    for items in INPUTS:
        expected = call(ns[name], items)
        actual = call(getattr(aot, name), items)
        checked += 1
        if expected != actual:
            bad.append({"func": name, "items": items, "expected": expected, "actual": actual})
            if len(bad) >= 6:
                break
    if len(bad) >= 6:
        break

print(json.dumps({"ok": True, "checked": checked, "bad": bad, "fallback": fallback_names}, ensure_ascii=False))
'''


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ClosureFuzzTest(unittest.TestCase):

    def test_closures_and_nonlocal_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_clofuzzrun_") as tmp:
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
            # **语义必须全对** ✅（包括"外层函数因嵌套 def 默认值不是字面量而回退"的那些 ✅）
            self.assertGreaterEqual(data["checked"], 300, "比较次数太少")
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            # **AOT 覆盖的硬约束放宽一点** ✅：`for i in ...: def make(i=i)` 这种（默认值要在外层求值 ✅）
            # 现在会让**外层函数整函数回退** ✅（#148 修的访问违例 ✅）—— 这是**正确的取舍** ✅，
            # 所以这里只要求"回退风暴"别出现 ✅（70 个里最多 10 个 ✅）。
            self.assertLessEqual(len(data.get("fallback") or []), 10,
                                 "回退太多（超过 10 / 70）：" + repr(data.get("fallback")[:12]))


if __name__ == "__main__":
    unittest.main()