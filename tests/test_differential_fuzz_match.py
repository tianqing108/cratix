"""`match` 语句（结构化模式匹配）的差分模糊测试。

覆盖：字面量/OR 模式、序列模式（含 `*rest`）、元组模式、映射模式（含 `**rest`）、
类模式（`__match_args__` 位置/关键字）、守卫 `if`、`as` 捕获、嵌套模式、`str() | bytes()`、
`case [*_]`、`None` 模式。要求结果与 CPython 一致（允许少量回退，但不许崩）。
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

rng = random.Random(20261207)

PRELUDE = """
class Point:
    __match_args__ = ("x", "y")

    def __init__(self, x, y):
        self.x = x
        self.y = y
"""

TEMPLATES = [
    """
    match v:
        case 0 | 1:
            return "small"
        case int() as n if n > 100:
            return ["big", n]
        case int():
            return "int"
        case _:
            return "other"
    """,
    """
    match v:
        case [a, b]:
            return ["pair", a, b]
        case [a, *rest]:
            return ["seq", a, rest]
        case _:
            return "not-seq"
    """,
    """
    match v:
        case (x, y, z):
            return ["triple", x, y, z]
        case (x, y):
            return ["double", x, y]
        case _:
            return "no"
    """,
    """
    match v:
        case {"k": val}:
            return ["mapped", val]
        case {"k": val, **rest}:
            return ["mapped-rest", val, sorted(rest)]
        case _:
            return "no-map"
    """,
    """
    match v:
        case Point(x=0, y=0):
            return "origin"
        case Point(0, y):
            return ["on-y", y]
        case Point(x, y) if x == y:
            return ["diag", x]
        case Point():
            return "point"
        case _:
            return "other"
    """,
    """
    match v:
        case {"items": [first, *rest]}:
            return ["nested", first, rest]
        case {"count": n} if n > 2:
            return ["count", n]
        case _:
            return "none"
    """,
    """
    match v:
        case str() | bytes():
            return ["texty", type(v).__name__]
        case [*_] as whole:
            return ["listy", len(whole)]
        case None:
            return "none"
        case _:
            return "else"
    """,
    """
    match v:
        case [a, b] if a > b:
            return ["desc", a, b]
        case [a, b]:
            return ["asc", a, b]
        case []:
            return "empty"
        case _:
            return "other"
    """,
]

COUNT = 60
parts = [PRELUDE]
for i in range(COUNT):
    body = textwrap.dedent(rng.choice(TEMPLATES)).strip()
    body = chr(10).join("    " + line for line in body.splitlines())
    parts.append("def f%d(v):" % i + chr(10) + body + chr(10))
source = chr(10).join(parts) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_matchfuzz_"))
src_path = tmp / "matchfuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "matchfuzz_mod")
if not mc.module_ok:
    print(json.dumps({"ok": False, "why": "module_ok", "reason": mc.module_reason}))
    sys.exit(0)
fallback_names = sorted(mc.fallback_names)
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {}
exec(compile(source, str(src_path), "exec"), ns)
Point = ns["Point"]
Point2 = aot.Point if hasattr(aot, "Point") else None

CASES = [
    0, 1, 5, 150, -3,
    [1, 2], [3, 1], [], [7, 8, 9],
    (4, 5), (1, 2, 3),
    {"k": 9}, {"k": 1, "z": 2},
    {"items": [1, 2, 3]}, {"count": 5}, {"count": 1},
    "text", None,
]


def call(fn, value):
    try:
        return ["ok", repr(fn(value))]
    except BaseException as exc:
        return ["exc", type(exc).__name__, str(exc)[:80]]


bad = []
checked = 0
for i in range(COUNT):
    name = "f%d" % i
    for value in CASES:
        expected = call(ns[name], value)
        try:
            actual = call(getattr(aot, name), value)
        except BaseException as exc:
            actual = ["crash", type(exc).__name__]
        checked += 1
        if expected != actual:
            bad.append({"func": name, "value": repr(value), "expected": expected, "actual": actual})
            if len(bad) >= 6:
                break
    if len(bad) >= 6:
        break

# Point 实例单独比一轮（类模式）
point_src = ns["Point"](1, 1)
point_aot = None
if Point2 is not None:
    point_aot = Point2(1, 1)
for i in range(COUNT):
    name = "f%d" % i
    if point_aot is None:
        break
    expected = call(ns[name], point_src)
    actual = call(getattr(aot, name), point_aot)
    checked += 1
    if expected != actual:
        bad.append({"func": name, "value": "Point(1,1)", "expected": expected, "actual": actual})
        if len(bad) >= 6:
            break

print(json.dumps({"ok": True, "checked": checked, "bad": bad, "fallback": fallback_names}, ensure_ascii=False))
'''


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class MatchFuzzTest(unittest.TestCase):

    def test_match_patterns_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_matchfuzzrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 300, "比较次数太少：" + str(data["checked"]))
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            # **已知缺口** ✅：`case Point(x=0, y=0)` 这种"**类模式带子模式**"还没 AOT ✅
            # （`_match_condition` 里明确 `raise Unsupported` ✅，见 ROADMAP #374 的下一步 ✅）——
            # 本轮先守住"语义必须对 + 不许崩 + 回退不会失控" ✅：60 个里 13 个回退 ✅。
            self.assertLessEqual(len(data.get("fallback") or []), 15,
                                 "match 回退太多：" + repr(data.get("fallback")[:15]))


if __name__ == "__main__":
    unittest.main()