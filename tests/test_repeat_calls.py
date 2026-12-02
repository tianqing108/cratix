"""**重复调用**的稳定性（#478）：每个形态调 150 次，结果必须与源码一致且不崩。

为什么要有这份测试：#477 那个洞（内层带注解的函数**第二次**调用访问违例）**只在第二次**暴露 ——
原来的差分测试每个函数只调一次，正好躲过去。所以这里把"**至少调两次**"变成一个固定动作，
覆盖容易藏引用计数问题的地方：注解闭包 ✅、`singledispatch` ✅、带默认值的闭包 ✅、
类实例化与属性自增 ✅、被捕获的异常 ✅、容器原地修改 ✅。

> 崩了的话整个子进程退出码会是非零（`0xC0000005`），父进程断言到 ✅ —— 也能抓得住。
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

SOURCE = "from functools import singledispatch\n\n\n@singledispatch\ndef conv(value):\n    return 'base'\n\n\n@conv.register\ndef _(value: int):\n    return 'int'\n\n\nclass Counter:\n    def __init__(self, start=0):\n        self.value = start\n\n    def bump(self, by=1):\n        self.value += by\n        return self.value\n\n\ndef op_annotated_inner():\n    import annotationlib\n\n    def helper(value: int, extra: str = 'x') -> str:\n        return str(value) + extra\n\n    return [annotationlib.get_annotations(helper), helper(2)]\n\n\ndef op_singledispatch():\n    return [conv(1), conv('a'), conv(1.5)]\n\n\ndef op_closure_default(flag):\n    base = 10 if flag else 20\n\n    def helper(value, extra=base):\n        return value + extra\n\n    return helper(1)\n\n\ndef op_class_use():\n    counter = Counter(5)\n    counter.bump()\n    counter.bump(3)\n    return counter.value\n\n\ndef op_caught_exception():\n    try:\n        return 1 / 0\n    except ZeroDivisionError:\n        return 'zero'\n\n\ndef op_containers():\n    data = {'a': [1, 2], 'b': (3,)}\n    data['a'].append(4)\n    return [sorted(data), len(data['a']), sum(data['b'])]\n"

CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = json.loads(sys.argv[3])\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_repeat_'))\nsrc_path = tmp / 'repeat_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'repeat_mod')\nif not mc.module_ok:\n    print(json.dumps({'ok': False, 'reason': mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {'__name__': 'repeat_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\ndef outcome(fn, *args):\n    try:\n        return ['ok', repr(fn(*args))]\n    except BaseException as exc:\n        return ['exc', type(exc).__name__, str(exc)[:60]]\n\nCASES = [\n    ('op_annotated_inner', ()),\n    ('op_singledispatch', ()),\n    ('op_closure_default', (True,)),\n    ('op_closure_default', (False,)),\n    ('op_class_use', ()),\n    ('op_caught_exception', ()),\n    ('op_containers', ()),\n]\nREPEAT = 150\nbad = []\nfor name, args in CASES:\n    expected = outcome(ns[name], *args)\n    for index in range(REPEAT):\n        actual = outcome(getattr(aot, name), *args)\n        if actual != expected:\n            bad.append({'op': name, 'args': list(args), 'iteration': index,\n                        'expected': expected, 'actual': actual})\n            break\n\nprint(json.dumps({'ok': True, 'cases': len(CASES), 'repeat': REPEAT, 'bad': bad}, ensure_ascii=False))"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class RepeatCallsTest(unittest.TestCase):

    def test_repeated_calls_are_stable(self):
        with tempfile.TemporaryDirectory(prefix="cratix_repeatrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC), json.dumps(SOURCE)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            # **崩了会是非零退出码**（0xC0000005 之类），这一条就是 #477 的护栏
            self.assertEqual(proc.returncode, 0, blob[-2500:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "重复调用出现不一致：" + repr(data["bad"]))
            self.assertGreaterEqual(data["cases"], 6, "用例太少")
            self.assertGreaterEqual(data["repeat"], 100, "重复次数太少")


if __name__ == "__main__":
    unittest.main()
