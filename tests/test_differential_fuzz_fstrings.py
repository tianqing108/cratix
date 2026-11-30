"""f-string / 格式化规格的差分模糊测试 —— 与 CPython 逐条比对。

覆盖：`!r`/`!s`、对齐与填充（`>`/`<`/`^`）、宽度（字面量 + 变量）、精度（`:.3f`/`.2`/`.3e`）、
整数格式（`08d`/`+d`/`#x`/`o`/`b`）、表达式在插槽里（三元 / `or` / `len()` / 整除取余）。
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

rng = random.Random(20261204)

TEMPLATES = [
    """
    return f"{{{a}}}"
    """,
    """
    return f"{a:>6}|{b:<6}|{a:^6}|"
    """,
    """
    return f"{a:.3f}|{b:.1f}|{a / 3:.4f}"
    """,
    """
    return f"{a:08d}|{b:+d}|{a:#x}|{b:o}|{a:b}"
    """,
    """
    return f"{name!r}|{name!s}|{name:>8}|{name:.2}"
    """,
    """
    return f"{flag}|{flag!r}|{int(flag)}"
    """,
    """
    return f"{a}{name}{b}{flag}"
    """,
    """
    width = 9
    return f"{a:{width}d}|{name:{width}}|{b:>{width}.2f}"
    """,
    """
    return f"{a if a else b}|{name or 'x'}|{len(name)}"
    """,
    """
    return f"{a // b}|{a % b}|{a / b:.3e}"
    """,
]

COUNT = 90
parts = []
for i in range(COUNT):
    body = textwrap.dedent(rng.choice(TEMPLATES)).strip()
    body = chr(10).join("    " + line for line in body.splitlines())
    parts.append("def f%d(items, name, flag):" % i + chr(10) + body + chr(10))
source = chr(10).join(parts) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_fsfuzz_"))
src_path = tmp / "fsfuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "fsfuzz_mod")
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
    ([7, 3], "abc", True),
    ([0, 1], "", False),
    ([-12, 5], "中文名字", True),
    ([123456, 7], "x", False),
    ([2, 0], " padded ", True),
    ([9, 4], "Q", False),
]


def call(fn, items, name, flag):
    try:
        return ["ok", repr(fn(list(items), name, flag))]
    except BaseException as exc:
        return ["exc", type(exc).__name__, str(exc)[:80]]


bad = []
checked = 0
for i in range(COUNT):
    name = "f%d" % i
    for items, text, flag in INPUTS:
        expected = call(ns[name], items, text, flag)
        actual = call(getattr(aot, name), items, text, flag)
        checked += 1
        if expected != actual:
            bad.append({"func": name, "items": items, "name": text, "flag": flag,
                        "expected": expected, "actual": actual})
            if len(bad) >= 6:
                break
    if len(bad) >= 6:
        break

print(json.dumps({"ok": True, "checked": checked, "bad": bad}, ensure_ascii=False))
'''


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class FStringFuzzTest(unittest.TestCase):

    def test_fstring_specs_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_fsfuzzrun_") as tmp:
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
