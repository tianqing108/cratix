"""数值/位运算/比较的差分模糊测试 ✅ —— 与 CPython 逐条比对运算符语义 ✅。"""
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

rng = random.Random(20261202)

TEMPLATES = [
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b, a + b, a - b, a * b):
        out.append(-v)
        out.append(v // 2)
        out.append(v % 3)
    return out
    """,
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b):
        out.append(~v)
        out.append(abs(v))
        out.append(v ** 2)
        out.append(v << 2)
        out.append(v >> 1)
    return out
    """,
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b):
        out.append(v & 5)
        out.append(v | 5)
        out.append(v ^ 5)
        out.append(v & ~3)
    return out
    """,
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b):
        out.append(v / 3)
        out.append(v / -3)
        out.append(round(v / 3, 4))
        out.append(v * 0.5)
        out.append(v + 0.25)
    return out
    """,
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b):
        out.append(v // 3)
        out.append(v % 3)
        out.append(v // -3)
        out.append(v % -3)
    return out
    """,
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b):
        out.append(divmod(v, 3)[0])
        out.append(divmod(v, 3)[1])
        out.append(pow(v, 2, 7))
        out.append(float(v))
    return out
    """,
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b):
        out.append(1 < v < 10)
        out.append(-10 <= v <= 10)
        out.append(v != 0 and v > -100)
        out.append(not v)
        out.append(v == 0 or v == 1)
    return out
    """,
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b):
        out.append("big" if v > b else ("eq" if v == b else "small"))
        out.append(str(v) + "!")
        out.append(format(v / 3, ".3f"))
    return out
    """,
    """
    a, b = items[0], items[1]
    out = []
    for v in (a, b):
        out.append((v, 1) < (b, 0))
        out.append((v, 1) == (a, 1))
        out.append([v, 1] < [a, 2])
    return out
    """,
    """
    a, b = items[0], items[1]
    total = 0
    count = 0
    for v in (a, b, a * b):
        total += v * 2 - 1
        count += 1 if v > 0 else 0
    return [total, count, total / count if count else None]
    """,
]

COUNT = 120
parts = []
for i in range(COUNT):
    _body = textwrap.dedent(rng.choice(TEMPLATES)).strip()
    _body = chr(10).join("    " + _line for _line in _body.splitlines())
    parts.append("def f%d(items):" % i + chr(10) + _body + chr(10))
source = chr(10).join(parts) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_numfuzz_"))
src_path = tmp / "numfuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "numfuzz_mod")
if not mc.module_ok:
    print(json.dumps({"ok": False, "why": "module_ok", "reason": mc.module_reason}))
    sys.exit(0)
if mc.fallback_names:
    print(json.dumps({"ok": False, "why": "fallback", "names": sorted(mc.fallback_names)[:8]}))
    sys.exit(0)
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {}
exec(compile(source, str(src_path), "exec"), ns)

INPUTS = [
    [7, 3], [-7, 3], [7, -3], [-7, -3], [0, 3], [3, 0],
    [1, 1], [9, 4], [-5, 2], [5, -2], [123456, 7], [-1, -1],
]


def call(fn, items):
    try:
        return ["ok", repr(fn(list(items)))]
    except BaseException as exc:
        return ["exc", type(exc).__name__]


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
            if len(bad) >= 5:
                break
    if len(bad) >= 5:
        break

print(json.dumps({"ok": True, "checked": checked, "bad": bad}))
'''


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class NumberFuzzTest(unittest.TestCase):

    def test_numeric_operators_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_numfuzzrun_") as tmp:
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
            self.assertEqual(data["bad"], [], "AOT 与源码结果不一致：" + repr(data["bad"]))
            self.assertGreaterEqual(data["checked"], 1000, "比较次数太少")


if __name__ == "__main__":
    unittest.main()