"""容器 / 就地修改 / 字符串累加的差分模糊测试 —— 与 CPython 逐条比对。

覆盖：dict 计数与 `setdefault`、列表就地 `+=`/`*=`、切片赋值与 `del`、set 的并交差对称差与就地运算、
`dict.update/pop/setdefault` 的返回值、字符串 `+=` 累加与 `join`/`split`、类实例属性的就地累加、
`enumerate` + `sort(key=lambda ...)`。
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

rng = random.Random(20261205)

TEMPLATES = [
    """
    counts = {}
    for v in items:
        counts[v] = counts.get(v, 0) + 1
    return sorted(counts.items())
    """,
    """
    counts = {}
    for v in items:
        counts[v] = counts.setdefault(v, 0) + 1
    return [sorted(counts), sorted(counts.values())]
    """,
    """
    lst = list(items)
    if lst:
        lst[0] += 10
        lst[-1] *= 2
    lst.append(7)
    lst.extend([1, 2])
    return lst
    """,
    """
    lst = list(items)
    doubled = lst * 2
    sliced = lst[1:3]
    lst[1:3] = [9, 9, 9]
    del lst[:1]
    return [doubled, sliced, lst]
    """,
    """
    s = set(items)
    t = {1, 2, 3}
    return [sorted(s | t), sorted(s & t), sorted(s - t), sorted(s ^ t)]
    """,
    """
    s = set(items)
    s |= {1}
    s -= {2}
    s.add(5)
    s.discard(3)
    return sorted(s)
    """,
    """
    d = {"a": 1, "b": 2}
    d.update({"c": 3})
    popped = d.pop("a", None)
    missing = d.pop("zz", "dflt")
    d.setdefault("k", 9)
    return [sorted(d.items()), popped, missing]
    """,
    """
    acc = ""
    for v in items:
        acc += str(v) + ","
    return [acc, "-".join(str(v) for v in items), acc.strip(",").split(",")]
    """,
    """
    class Box:
        def __init__(self, value):
            self.value = value

    box = Box(0)
    for v in items:
        box.value += v
        box.value *= 2
    return box.value
    """,
    """
    out = []
    for i, v in enumerate(items):
        out.append((i, v, v % 2 == 0))
    out.sort(key=lambda pair: pair[1])
    return out
    """,
]

COUNT = 70
parts = []
for i in range(COUNT):
    body = textwrap.dedent(rng.choice(TEMPLATES)).strip()
    body = chr(10).join("    " + line for line in body.splitlines())
    parts.append("def f%d(items):" % i + chr(10) + body + chr(10))
source = chr(10).join(parts) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_statefuzz_"))
src_path = tmp / "statefuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "statefuzz_mod")
if not mc.module_ok:
    print(json.dumps({"ok": False, "why": "module_ok", "reason": mc.module_reason}))
    sys.exit(0)
if mc.fallback_names:
    print(json.dumps({"ok": False, "why": "fallback", "names": sorted(mc.fallback_names)[:10]}))
    sys.exit(0)
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {}
exec(compile(source, str(src_path), "exec"), ns)

INPUTS = [[3, 1, 2, 1], [], [0], [1, 2, 3, 4, 5], [5, 5, 5], [-1, 0, 1]]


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

print(json.dumps({"ok": True, "checked": checked, "bad": bad}, ensure_ascii=False))
'''


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StateFuzzTest(unittest.TestCase):

    def test_container_and_inplace_ops_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_statefuzzrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 400, "比较次数太少")
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))


if __name__ == "__main__":
    unittest.main()
