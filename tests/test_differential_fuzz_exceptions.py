"""异常 / `with` / 异常链的差分模糊测试 —— 与 CPython 逐条比对。

覆盖：try/except/else/finally 的返回顺序、裸 `raise` 重抛、`raise … from …` 的 `__cause__`、
自定义上下文管理器的 `__enter__`/`__exit__`（含 `__enter__` 抛错、`__exit__` 返回 False）、
`continue`/`else`/`finally` 的交互。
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

rng = random.Random(20261203)

TEMPLATES = [
    """
    out = []
    try:
        out.append(10 // n)
    except ZeroDivisionError:
        out.append("zero")
    else:
        out.append("ok")
    finally:
        out.append("fin")
    return out
    """,
    """
    out = []
    for v in items:
        try:
            if v % 2 == 0:
                raise ValueError("even")
            out.append(v)
        except ValueError as exc:
            out.append("E:" + str(exc))
        finally:
            out.append("f")
    return out
    """,
    """
    def boom(value):
        raise KeyError(value)

    out = []
    try:
        boom(n)
    except KeyError as exc:
        out.append("K:" + str(exc.args[0]))
    return out
    """,
    """
    out = []
    try:
        try:
            out.append(1 / n)
        except ZeroDivisionError:
            out.append("inner")
            raise
    except ZeroDivisionError:
        out.append("outer")
    return out
    """,
    """
    out = []
    with open_thing(n) as handle:
        out.append(handle)
        out.append("body")
    out.append("after")
    return out
    """,
    """
    out = []
    try:
        with open_thing(n) as handle:
            out.append(handle)
            if n == 0:
                raise RuntimeError("in-with")
    except RuntimeError as exc:
        out.append("caught:" + str(exc))
    return out
    """,
    """
    out = []
    try:
        raise ValueError("cause") from KeyError("root")
    except ValueError as exc:
        out.append(type(exc).__name__)
        out.append(str(exc))
        out.append(type(exc.__cause__).__name__ if exc.__cause__ is not None else "none")
    return out
    """,
    """
    out = []
    for v in items:
        try:
            if v < 0:
                raise LookupError(v)
            if v == 0:
                continue
            out.append(v * 2)
        except LookupError as exc:
            out.append("L" + str(exc.args[0]))
        else:
            out.append("no-error")
        finally:
            out.append("end")
    return out
    """,
    """
    out = []
    try:
        try:
            raise KeyError("ctx")
        except KeyError:
            raise ValueError("plain") from None
    except ValueError as exc:
        out.append(type(exc.__cause__).__name__ if exc.__cause__ is not None else "none")
        out.append(int(bool(exc.__suppress_context__)))
    return out
    """,
]

WRAPPER = """
class Thing:
    def __init__(self, n):
        self.n = n
        self.closed = False

    def __enter__(self):
        if self.n < 0:
            raise OSError("enter-fail")
        return "handle-" + str(self.n)

    def __exit__(self, exc_type, exc, tb):
        self.closed = True
        return False


def open_thing(n):
    return Thing(n)
"""

COUNT = 80
parts = [WRAPPER]
for i in range(COUNT):
    body = textwrap.dedent(rng.choice(TEMPLATES)).strip()
    body = chr(10).join("    " + line for line in body.splitlines())
    parts.append("def f%d(items, n):" % i + chr(10) + body + chr(10))
source = chr(10).join(parts) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_excfuzz_"))
src_path = tmp / "excfuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "excfuzz_mod")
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
    ([1, 2, 3], 2), ([], 0), ([0, 1, -1], 1), ([5], -1), ([2, 4], 3), ([], 5),
]


def call(fn, items, n):
    try:
        return ["ok", repr(fn(list(items), n))]
    except BaseException as exc:
        return ["exc", type(exc).__name__, str(exc)[:80]]


bad = []
checked = 0
for i in range(COUNT):
    name = "f%d" % i
    for items, n in INPUTS:
        expected = call(ns[name], items, n)
        actual = call(getattr(aot, name), items, n)
        checked += 1
        if expected != actual:
            bad.append({"func": name, "items": items, "n": n, "expected": expected, "actual": actual})
            if len(bad) >= 5:
                break
    if len(bad) >= 5:
        break

print(json.dumps({"ok": True, "checked": checked, "bad": bad}))
'''


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ExceptionFuzzTest(unittest.TestCase):

    def test_exception_and_with_semantics_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_excfuzzrun_") as tmp:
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