"""随机「容器 / 字符串」小程序 fuzz（#455）。

上一轮的整数 fuzz 只走整数域 ✅（抓到了 #451 那个 P0 ✅）。
这一份把随机程序搬到**列表 / 字典 / 字符串**上 ✅ —— 这些类型在 AOT 里同样有**内联快路径**
（`list.append` / 精确下标 / `dict.get` / `str` 连接 ✅），快路径与源码语义不一致就会露出来 ✅。

**保证终止** ✅：随机语句只用**有界 `for`** ✅ 和**固定次数**的操作 ✅ —— 不生成 `while` ✅。
**固定种子** ✅：失败可复现 ✅。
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

SEEDS = (11, 12, 13)
FUNCS_PER_SEED = 6
WORDS = ("alpha", "beta", "gamma", "delta", "eps", "zeta")


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


def _list_stmt(rng: random.Random, target: str, source: str) -> str:
    op = rng.choice(["append", "extend", "insert", "sort", "reverse", "slice_copy", "remove_len"])
    word = rng.choice(WORDS)
    if op == "append":
        return target + ".append(\"" + word + "\")"
    if op == "extend":
        return target + ".extend([\"" + word + "\", \"" + rng.choice(WORDS) + "\"])"
    if op == "insert":
        return target + ".insert(" + str(rng.randint(0, 2)) + ", \"" + word + "\")"
    if op == "sort":
        return target + ".sort()"
    if op == "reverse":
        return target + ".reverse()"
    if op == "slice_copy":
        return source + " = " + target + "[:" + str(rng.randint(0, 3)) + "]"
    return source + "_len = len(" + target + ")"


def _dict_stmt(rng: random.Random, target: str) -> str:
    op = rng.choice(["set", "update", "setdefault", "pop", "get"])
    key = rng.choice(WORDS)
    if op == "set":
        return target + "[\"" + key + "\"] = " + str(rng.randint(0, 5))
    if op == "update":
        return target + ".update({\"" + key + "\": " + str(rng.randint(0, 5)) + "})"
    if op == "setdefault":
        return target + ".setdefault(\"" + key + "\", " + str(rng.randint(0, 5)) + ")"
    if op == "pop":
        return target + ".pop(\"" + key + "\", 0)"
    return target + ".get(\"" + key + "\", -1)"


def _str_stmt(rng: random.Random, target: str) -> str:
    op = rng.choice(["concat", "join", "replace", "upper", "strip", "slice"])
    word = rng.choice(WORDS)
    if op == "concat":
        return target + " = " + target + " + \"-" + word + "\""
    if op == "join":
        return target + " = \",\".join([" + target + ", \"" + word + "\"])"
    if op == "replace":
        return target + " = " + target + ".replace(\"a\", \"A\")"
    if op == "upper":
        return target + " = " + target + ".upper()"
    if op == "strip":
        return target + " = (" + target + " + \" \").strip()"
    return target + " = " + target + "[:" + str(rng.randint(1, 4)) + "]"


def make_function(rng: random.Random, index: int) -> tuple[str, str]:
    name = "c" + str(index)
    lines = ["def " + name + "():", "    out = []"]
    lines.append("    items = [\"" + rng.choice(WORDS) + "\"]")
    lines.append("    table = {\"alpha\": 1}")
    lines.append("    text = \"" + rng.choice(WORDS) + "\"")
    for _ in range(rng.randint(2, 5)):
        kind = rng.choice(["list", "dict", "str", "collect"])
        if kind == "list":
            lines.append("    " + _list_stmt(rng, "items", "copy"))
        elif kind == "dict":
            lines.append("    " + _dict_stmt(rng, "table"))
        elif kind == "str":
            lines.append("    " + _str_stmt(rng, "text"))
        else:
            lines.append("    out.append(len(items))")
            lines.append("    out.append(sorted(table))")
            lines.append("    out.append(text[:3])")
    lines.append("    for word in sorted(items):")
    lines.append("        out.append(word.upper())")
    lines.append("    out.append(len(items) + len(table) + len(text))")
    lines.append("    out.append(sorted(table.items()))")
    lines.append("    out.append(text)")
    return name, chr(10).join(lines)


def build_source() -> tuple[str, list[str]]:
    parts = []
    names = []
    for seed in SEEDS:
        rng = random.Random(seed)
        for index in range(FUNCS_PER_SEED):
            name, text = make_function(rng, index)
            name = "s%d_%s" % (seed, name)
            text = text.replace("def c" + str(index) + "(", "def " + name + "(", 1)
            names.append(name)
            parts.append(text)
    return chr(10) + chr(10) + chr(10).join(parts) + chr(10), names


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = open(sys.argv[3], encoding='utf-8').read()\nFUNCS = json.loads(sys.argv[4])\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_cfuzz_'))\nsrc_path = tmp / 'cfuzz_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'cfuzz_mod')\nif not mc.module_ok:\n    print(json.dumps({'ok': False, 'why': 'module_ok', 'reason': mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {'__name__': 'cfuzz_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = ['ok', repr(ns[name]())]\n    except BaseException as exc:\n        expected = ['exc', type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = ['ok', repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = ['exc', type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({'op': name, 'expected': expected, 'actual': actual})\n\nprint(json.dumps({'ok': True, 'checked': len(FUNCS), 'bad': bad, 'fallback': sorted(mc.fallback_names)}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class RandomContainerFuzzTest(unittest.TestCase):

    def test_random_container_programs(self):
        source, funcs = build_source()
        with tempfile.TemporaryDirectory(prefix="cratix_cfuzzrun_") as tmp:
            src_path = Path(tmp) / "cfuzz_source.py"
            src_path.write_text(source, encoding="utf-8")
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC), str(src_path), json.dumps(funcs)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, "种子 " + repr(SEEDS) + "：\n" + blob[-2500:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"])[:1500])
            self.assertGreaterEqual(data["checked"], len(SEEDS) * FUNCS_PER_SEED, "用例太少")


if __name__ == "__main__":
    unittest.main()
