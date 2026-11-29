"""字符串/列表方法差分模糊测试 ✅ —— 覆盖"直译"的那批方法 ✅。"""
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


CHILD = r"""
import json, random, sys, tempfile
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from cratix.compiler import driver, loader

rng = random.Random(20261130)
LITERALS = ["'a'", "'ab'", "' '", "'-'", "'AB'", "'xyz'", "''"]
STR_OPS0 = ["upper()", "lower()", "title()", "capitalize()", "swapcase()", "casefold()",
            "strip()", "lstrip()", "rstrip()", "split()", "rsplit()", "splitlines()",
            "isalnum()", "isalpha()", "isdigit()", "isspace()", "islower()", "isupper()",
            "isidentifier()"]
STR_OPS1 = ["split({lit})", "find({lit})", "rfind({lit})", "count({lit})",
            "startswith({lit})", "endswith({lit})", "replace({lit}, 'Z')"]
LIST_OPS = ["append(9)", "sort()", "reverse()", "pop()", "count(1)", "index(1)"]


def str_expr(depth):
    base = "s"
    for _ in range(depth):
        roll = rng.random()
        if roll < 0.45:
            base = base + "." + rng.choice(STR_OPS0)
        elif roll < 0.8:
            base = base + "." + rng.choice(STR_OPS1).format(lit=rng.choice(LITERALS))
        elif roll < 0.9:
            base = base + "[" + rng.choice(["0", "1", "-1", "1:3", ":2", "2:"]) + "]"
        else:
            base = "(" + base + " + " + rng.choice(LITERALS) + ")"
    return base


def list_expr():
    parts = ["items"]
    for _ in range(rng.randint(1, 3)):
        parts.append(rng.choice(LIST_OPS))
    return "items" + "".join("." + p for p in parts[1:])


COUNT = 80
funcs = []
for i in range(COUNT):
    if i % 2 == 0:
        body = "    return " + str_expr(rng.randint(1, 3))
        funcs.append("def f%d(s, items):" % i + chr(10) + body)
    else:
        body = "    out = " + list_expr() + chr(10) + "    return [out, items]"
        funcs.append("def f%d(s, items):" % i + chr(10) + body)
source = chr(10).join(funcs) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_sfuzz_"))
src_path = tmp / "sfuzz_mod.py"
src_path.write_text(source, encoding="utf-8")
mc = driver.compile_module(src_path, "sfuzz_mod")
if not mc.module_ok:
    print(json.dumps({"ok": False, "why": "module_ok", "reason": mc.module_reason}))
    sys.exit(0)
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {}
exec(compile(source, str(src_path), "exec"), ns)

STRS = ["hello world", "  padded  ", "a-b-c", "MiXeD Case", "", "line1\nline2", "1234"]


def call(fn, s):
    try:
        return ["ok", repr(fn(s, [1, 2, 1]))]
    except BaseException as exc:
        return ["exc", type(exc).__name__]


bad = []
checked = 0
for i in range(COUNT):
    name = "f%d" % i
    for s in STRS:
        expected = call(ns[name], s)
        actual = call(getattr(aot, name), s)
        checked += 1
        if expected != actual:
            bad.append({"func": name, "src": source.split(chr(10))[i * 2 + 1], "input": s,
                        "expected": expected, "actual": actual})
            if len(bad) >= 5:
                break
    if len(bad) >= 5:
        break

print(json.dumps({"ok": True, "checked": checked, "bad": bad}))
"""


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StringFuzzTest(unittest.TestCase):

    def test_string_and_list_methods_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_sfuzzrun_") as tmp:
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
            self.assertTrue(data.get("ok"), blob[-1500:])
            self.assertGreaterEqual(data["checked"], 500, "比较次数太少")
            self.assertEqual(data["bad"], [], "AOT 与源码结果不一致：" + repr(data["bad"]))


if __name__ == "__main__":
    unittest.main()
