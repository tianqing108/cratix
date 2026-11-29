"""语句级差分模糊测试 ✅ —— 循环/break/continue/else/try-except-finally/推导式 ✅。"""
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

rng = random.Random(20261201)

TEMPLATES = [
    """
    out = []
    for i in range({a}):
        if i % {b} == 0:
            continue
        out.append(i)
        if i > {c}:
            break
    else:
        out.append(-1)
    return out
    """,
    """
    out = []
    for i, v in enumerate(items):
        try:
            out.append(v // {a})
        except ZeroDivisionError:
            out.append("z")
        finally:
            out.append(i)
    return out
    """,
    """
    out = [x * {a} for x in items if x > {b}]
    d = {{str(x): x + {c} for x in items}}
    return [out, sorted(d.items())]
    """,
    """
    total = 0
    for i in range({a}):
        for j in range({b}):
            if i + j == {c}:
                break
            total = total + i * j
        else:
            total = total + 100
    return [total]
    """,
    """
    out = []
    i = 0
    while i < {a}:
        i = i + 1
        if i == {b}:
            continue
        if i > {c}:
            break
        out.append(i)
    else:
        out.append("done")
    return out
    """,
    """
    first, *rest = items
    head, tail = (items[0], items[1:]) if items else (None, [])
    try:
        picked = [x for x in rest if x % {a} == 0]
    except TypeError:
        picked = ["bad"]
    return [first, rest, head, tail, picked]
    """,
]


def render(template):
    values = dict(a=rng.randint(1, 6), b=rng.randint(1, 4), c=rng.randint(0, 8))
    body = template.format(**values)
    return chr(10).join(line for line in body.splitlines() if line.strip())


COUNT = 60
parts = []
for i in range(COUNT):
    body = render(rng.choice(TEMPLATES))
    parts.append("def f%d(items):" % i + chr(10) + body)
source = chr(10).join(parts) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_stfuzz_"))
src_path = tmp / "stfuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "stfuzz_mod")
if not mc.module_ok:
    print(json.dumps({"ok": False, "why": "module_ok", "reason": mc.module_reason}))
    sys.exit(0)
if mc.fallback_names:
    print(json.dumps({"ok": False, "why": "fallback", "names": sorted(mc.fallback_names)[:5]}))
    sys.exit(0)
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {}
exec(compile(source, str(src_path), "exec"), ns)

INPUTS = [[3, 4, 5, 6], [], [0, 1, 2], [7, 8], [1, 1, 1, 1, 1]]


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

print(json.dumps({"ok": True, "checked": checked, "bad": bad}))'''


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StatementFuzzTest(unittest.TestCase):

    def test_random_statements_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_stfuzzrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 250, "比较次数太少")
            self.assertEqual(data["bad"], [], "AOT 与源码结果不一致：" + repr(data["bad"]))


if __name__ == "__main__":
    unittest.main()