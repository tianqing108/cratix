"""AOT 差分模糊测试 ✅ —— 随机生成表达式 ✅，比较 "AOT 结果" 与 "源码结果" ✅。

**为什么值得有** ✅：微优化改的是代码生成 ✅ —— 手写用例覆盖不到的组合很多 ✅
（切片边界 ✅ / 整数除法负数 ✅ / 布尔短路 ✅ / 元组解包 ✅）。
这里用**固定种子**生成 120 个表达式 ✅，逐个比较值与异常 ✅ —— 失败时能直接看到源码 ✅。

**必须在子进程里跑** ✅ —— AOT 产物一旦加载就会被 Windows 锁住 ✅（见 test_aot_build.py ✅）。
"""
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

rng = random.Random(20261129)
ATOMS = ["a", "b", "c", "n", "len(text)", "text[0]", "text[1:3]", "nums[0]", "nums[-1]",
         "nums[1:3]", "0", "1", "2", "-1", "7", "True", "False"]
BINOPS = ["+", "-", "*", "//", "%", "**", "&", "|", "^", "<<", ">>"]
CMPOPS = ["<", "<=", ">", ">=", "==", "!="]


def expr(depth):
    if depth <= 0 or rng.random() < 0.35:
        return rng.choice(ATOMS)
    kind = rng.random()
    if kind < 0.55:
        return "(" + expr(depth - 1) + " " + rng.choice(BINOPS) + " " + expr(depth - 1) + ")"
    if kind < 0.75:
        return "(" + expr(depth - 1) + " " + rng.choice(CMPOPS) + " " + expr(depth - 1) + ")"
    if kind < 0.85:
        return "(" + expr(depth - 1) + " and " + expr(depth - 1) + ")"
    if kind < 0.95:
        return "(" + expr(depth - 1) + " or " + expr(depth - 1) + ")"
    return "(-" + expr(depth - 1) + ")"


COUNT = 120
funcs = ["def f%d(a, b, c, n, text, nums):" % i + chr(10) + "    return " + expr(3) for i in range(COUNT)]
source = chr(10).join(funcs) + chr(10)

tmp = Path(tempfile.mkdtemp(prefix="cratix_fuzz_"))
src_path = tmp / "fuzz_mod.py"
src_path.write_text(source, encoding="utf-8")

mc = driver.compile_module(src_path, "fuzz_mod")
if not mc.module_ok:
    print(json.dumps({"ok": False, "why": "module_ok", "reason": mc.module_reason}))
    sys.exit(0)
pyd = driver.build_pyd(mc, tmp, alias_init=None)

aot = loader.load_compiled_module(pyd, mc.init_symbol)

ns = {}
exec(compile(source, str(src_path), "exec"), ns)

inputs = [
    (2, 3, 4, 5, "abcdef", [10, 20, 30]),
    (0, 1, 2, 0, "", []),
    (-3, 7, -2, 1, "xy", [7]),
    (True, 2, 3, 4, "a", [1, 2, 3, 4, 5]),
]


def call(fn, args):
    try:
        return ["ok", repr(fn(*args))]
    except BaseException as exc:
        return ["exc", type(exc).__name__]


bad = []
checked = 0
for i in range(COUNT):
    name = "f%d" % i
    for args in inputs:
        expected = call(ns[name], args)
        actual = call(getattr(aot, name), args)
        checked += 1
        if expected != actual:
            bad.append({"func": name, "args": repr(args), "expected": expected, "actual": actual})
            if len(bad) >= 5:
                break
    if len(bad) >= 5:
        break

print(json.dumps({"ok": True, "checked": checked, "bad": bad}))
"""


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class DifferentialFuzzTest(unittest.TestCase):

    def test_random_expressions_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_fuzzrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 480, "比较次数太少")
            self.assertEqual(data["bad"], [], "AOT 与源码结果不一致：" + repr(data["bad"]))


if __name__ == "__main__":
    unittest.main()
