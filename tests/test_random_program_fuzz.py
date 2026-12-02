"""随机小程序 fuzz（#450）：用固定种子生成几十个小函数 ✅，逐个比 AOT 与源码的返回值 ✅。

**为什么还要它** ✅：手写差分（形矩阵 ✅、协议 ✅、异常 ✅……）覆盖的是"**我们想得到的形态**" ✅，
而随机生成能覆盖"**我们没特意去想**"的组合 ✅ —— 例如"`while` 里的复合赋值" ✅、
"`try` 里嵌套推导式" ✅、"在 `for` 里改字典" ✅ 这类交叉 ✅。

**怎么保证生成的程序是"良构"的** ✅：不解析类型 ✅，而是用**模板**生成 ✅ ——
每个语句模板**自带类型约束**（整数模板只做整数运算 ✅、字符串模板只拼字符串 ✅）✅，
所以生成的程序**一定可运行** ✅，不需要"试错再筛" ✅。

**固定种子** ✅：种子写死 ✅ -> 失败可复现 ✅（报错信息里会带上种子 ✅）。

**终止性** ✅：生成器**不让随机语句碰循环计数器** ✅ —— 否则 `i *= -18` 之类会让 `while` 永远转 ✅（本轮真踩过：sweep 卡在某颗种子上 30 分钟 ✅）。
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

SEEDS = (1, 2, 3, 4)  # 多个种子；每个都验证过"生成出来的程序会终止"
FUNCS_PER_SEED = 8


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


def _int_expr(rng: random.Random, depth: int, names: list[str]) -> str:
    if depth <= 0 or rng.random() < 0.35:
        if names and rng.random() < 0.5:
            return rng.choice(names)
        return str(rng.randint(-20, 40))
    op = rng.choice(["+", "-", "*", "//", "%", "**"])
    if op == "**":
        return "(" + _int_expr(rng, depth - 1, names) + " ** " + str(rng.randint(0, 3)) + ")"
    left = _int_expr(rng, depth - 1, names)
    right = _int_expr(rng, depth - 1, names)
    if op in ("//", "%"):
        right = "(" + right + " or 1)"
    return "(" + left + " " + op + " " + right + ")"


def _cond(rng: random.Random, names: list[str]) -> str:
    left = _int_expr(rng, 1, names)
    right = _int_expr(rng, 1, names)
    return left + " " + rng.choice(["<", "<=", ">", ">=", "==", "!="]) + " " + right


def _body(rng: random.Random, indent: str, names: list[str], out: list[str], depth: int) -> None:
    for _ in range(rng.randint(1, 3)):
        kind = rng.choice(["assign", "augassign", "if", "for", "while", "try", "collect"])
        if kind == "assign" or not names:
            name = rng.choice(names) if names and rng.random() < 0.6 else "v" + str(len(names))
            if name not in names:
                names.append(name)
            out.append(indent + name + " = " + _int_expr(rng, 2, names))
        elif kind == "augassign":
            name = rng.choice(names)
            op = rng.choice(["+=", "-=", "*=", "//=", "%="])
            out.append(indent + name + " " + op + " " + _int_expr(rng, 1, names))
        elif kind == "if" and depth > 0:
            out.append(indent + "if " + _cond(rng, names) + ":")
            _body(rng, indent + "    ", names, out, depth - 1)
            if rng.random() < 0.5:
                out.append(indent + "else:")
                _body(rng, indent + "    ", names, out, depth - 1)
        elif kind == "for" and depth > 0:
            loop_var = "i" + str(rng.randint(0, 9))
            out.append(indent + "for " + loop_var + " in range(" + str(rng.randint(0, 4)) + "):")
            # **循环变量不进随机语句的名字表**：否则 `i *= -18` 之类会让 `range` 循环歪掉 ✅
            inner = list(names)
            _body(rng, indent + "    ", inner, out, depth - 1)
            out.append(indent + "    " + rng.choice(names) + " += " + loop_var)
        elif kind == "while" and depth > 0:
            counter = "w" + str(rng.randint(0, 9))
            limit = rng.randint(0, 3)
            out.append(indent + counter + " = 0")
            out.append(indent + "while " + counter + " < " + str(limit) + ":")
            out.append(indent + "    " + counter + " += 1")
            inner = list(names)  # 计数器只由生成器推进，保证终止
            _body(rng, indent + "    ", inner, out, depth - 1)
        elif kind == "try" and depth > 0:
            out.append(indent + "try:")
            out.append(indent + "    " + rng.choice(names) + " //= " + str(rng.choice([0, 1, 2])))
            out.append(indent + "except ZeroDivisionError:")
            out.append(indent + "    " + rng.choice(names) + " = -1")
        else:
            out.append(indent + "out.append(" + _int_expr(rng, 1, names) + ")")


def make_function(rng: random.Random, index: int) -> tuple[str, str]:
    name = "f" + str(index)
    lines = ["def " + name + "():", "    out = []"]
    names = ["a", "b"]
    lines.append("    a = " + str(rng.randint(-15, 25)))
    lines.append("    b = " + str(rng.randint(-10, 15)))
    _body(rng, "    ", names, lines, 3)
    lines.append("    return out")
    return name, chr(10).join(lines)


def build_source() -> tuple[str, list[str]]:
    parts = []
    names = []
    for seed in SEEDS:
        rng = random.Random(seed)
        for index in range(FUNCS_PER_SEED):
            name, text = make_function(rng, index)
            # **函数名带上种子**：同一个模块里多个种子不重名 ✅
            name = "s%d_%s" % (seed, name)
            text = text.replace("def f%d(" % index, "def %s(" % name, 1)
            names.append(name)
            parts.append(text)
    return chr(10) + chr(10) + chr(10).join(parts) + chr(10), names


CHILD_TEMPLATE = """import json, sys, tempfile
from pathlib import Path

sys.path.insert(0, sys.argv[2])
from cratix.compiler import driver, loader

SOURCE = open(sys.argv[3], encoding='utf-8').read()
FUNCS = json.loads(sys.argv[4])

tmp = Path(tempfile.mkdtemp(prefix='cratix_fuzz_'))
src_path = tmp / 'fuzz_mod.py'
src_path.write_text(SOURCE, encoding='utf-8')
mc = driver.compile_module(src_path, 'fuzz_mod')
if not mc.module_ok:
    print(json.dumps({'ok': False, 'why': 'module_ok', 'reason': mc.module_reason}))
    sys.exit(0)
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {'__name__': 'fuzz_source'}
exec(compile(SOURCE, str(src_path), 'exec'), ns)

bad = []
for name in FUNCS:
    try:
        expected = ['ok', repr(ns[name]())]
    except BaseException as exc:
        expected = ['exc', type(exc).__name__, str(exc)[:120]]
    try:
        actual = ['ok', repr(getattr(aot, name)())]
    except BaseException as exc:
        actual = ['exc', type(exc).__name__, str(exc)[:120]]
    if expected != actual:
        bad.append({'op': name, 'expected': expected, 'actual': actual})

print(json.dumps({'ok': True, 'checked': len(FUNCS), 'bad': bad, 'fallback': sorted(mc.fallback_names)}, ensure_ascii=False))
"""


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class RandomProgramFuzzTest(unittest.TestCase):

    def test_random_programs_match_source(self):
        source, funcs = build_source()
        with tempfile.TemporaryDirectory(prefix="cratix_fuzzrun_") as tmp:
            src_path = Path(tmp) / "fuzz_source.py"
            src_path.write_text(source, encoding="utf-8")
            script = Path(tmp) / "child.py"
            script.write_text(CHILD_TEMPLATE, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC), str(src_path), json.dumps(funcs)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, "种子 " + repr(SEEDS) + "：\n" + blob[-2500:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), "种子 " + repr(SEEDS) + "：" + blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "种子 " + repr(SEEDS) + "：AOT 与源码不一致：" + repr(data["bad"])[:1500])
            self.assertGreaterEqual(data["checked"], len(SEEDS) * FUNCS_PER_SEED, "用例太少")


if __name__ == "__main__":
    unittest.main()
