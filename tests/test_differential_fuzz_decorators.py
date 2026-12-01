"""装饰器语法与语义的差分模糊测试（#408）。

**能 AOT 的部分**（本文件的 `test_*_match_source`）：带参装饰器、类装饰器、
`staticmethod`/`classmethod`/`property` 组合、`lru_cache` + 递归。

**已知缺口**（`test_known_gaps_still_differ` 用 `expectedFailure` 钉住）：
**内层 `def` 上的装饰器** —— 它走的是"嵌套 def"路径（合成 `functools.partial`），装饰器被丢掉：

| 形状 | 源码 | AOT |
| --- | --- | --- |
| `@trace`（内层 `@functools.wraps(fn)`） | `add.__name__ == "add"` | `functools.partial` 没有 `__name__` |
| `@outer` 包内层 `named` | `__name__ == "named"`、`__doc__` 保留 | `_cratix_inner_4`、`None` |
| `@first @second` 叠加 | `first(second(1))` | `1`（装饰器整个丢了） |
| `functools.partial(...)` 当装饰器 | 源码 `TypeError` | AOT 跑通（语义不一致） |
| `@functools.singledispatch` + `.register` | `int`/`str`/`obj` | 全 `obj` |

注意 `_simple_decorator` 里 `add` 是**模块级** `def` ✅，但它的装饰器 `trace` 里又有内层 `def wrapper` ✅ ——
所以根因还是"内层 def 的装饰器" ✅（不是模块级装饰器 ✅）。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"import functools\\n\\n\\ndef trace(fn):\\n    calls = []\\n\\n    @functools.wraps(fn)\\n    def wrapper(*args, **kwargs):\\n        calls.append(len(args))\\n        return fn(*args, **kwargs)\\n\\n    wrapper.calls = calls\\n    return wrapper\\n\\n\\ndef repeated(times):\\n    def decorator(fn):\\n        def wrapper(*args, **kwargs):\\n            return [fn(*args, **kwargs) for _ in range(times)]\\n\\n        return wrapper\\n\\n    return decorator\\n\\n\\ndef tag(name):\\n    def decorator(cls):\\n        cls.tag = name\\n        return cls\\n\\n    return decorator\\n\\n\\n@trace\\ndef add(a, b):\\n    \\\"\\\"\\\"两数相加。\\\"\\\"\\\"\\n    return a + b\\n\\n\\n@repeated(3)\\ndef base(value):\\n    return value * 2\\n\\n\\n@tag(\\\"widget\\\")\\nclass Widget:\\n    kind = \\\"w\\\"\\n\\n\\nclass Math:\\n    factor = 2\\n\\n    @staticmethod\\n    def double(value):\\n        return value * 2\\n\\n    @classmethod\\n    def scaled(cls, value):\\n        return value * cls.factor\\n\\n    @property\\n    def label(self):\\n        return \\\"math:\\\" + str(self.factor)\\n\\n    @trace\\n    def triple(self, value):\\n        return value * 3\\n\\n\\ndef shout(text):\\n    return text.upper() + \\\"!\\\"\\n\\n\\n@functools.lru_cache(maxsize=None)\\ndef fib(n):\\n    if n < 2:\\n        return n\\n    return fib(n - 1) + fib(n - 2)\\n\\n\\ndef op_simple_decorator():\\n    return [add(2, 3), add.__name__, add.__doc__, add.calls]\\n\\n\\ndef op_decorator_with_args():\\n    return [base(4), base(-1)]\\n\\n\\ndef op_class_decorator():\\n    return [Widget.tag, Widget.kind, Widget().tag]\\n\\n\\ndef op_method_decorators():\\n    math = Math()\\n    return [Math.double(3), math.scaled(3), math.label, math.triple(3), math.triple.calls]\\n\\n\\ndef op_wraps_metadata():\\n    def outer(fn):\\n        @functools.wraps(fn)\\n        def inner(*args, **kwargs):\\n            return fn(*args, **kwargs)\\n\\n        return inner\\n\\n    @outer\\n    def named(value):\\n        \\\"\\\"\\\"文档。\\\"\\\"\\\"\\n        return value + 1\\n\\n    return [named.__name__, named.__doc__, named(1)]\\n\\n\\ndef op_stacked_decorators():\\n    def first(fn):\\n        def wrapper(value):\\n            return \\\"first(\\\" + str(fn(value)) + \\\")\\\"\\n\\n        return wrapper\\n\\n    def second(fn):\\n        def wrapper(value):\\n            return \\\"second(\\\" + str(fn(value)) + \\\")\\\"\\n\\n        return wrapper\\n\\n    @first\\n    @second\\n    def core(value):\\n        return value\\n\\n    return [core(1)]\\n\\n\\ndef op_partial_as_decorator():\\n    def log(prefix, fn, value):\\n        return prefix + str(fn(value))\\n\\n    logged = functools.partial(log, \\\"x=\\\")\\n\\n    @logged\\n    def square(value):\\n        return value * value\\n\\n    return [square(4), functools.partial(max, 3)(1, 5)]\\n\\n\\ndef op_lru_cache_and_recursion():\\n    return [fib(10), fib.cache_info().hits > 0, shout(\\\"hi\\\")]\\n\\n\\ndef op_singledispatch():\\n    @functools.singledispatch\\n    def describe(value):\\n        return \\\"obj\\\"\\n\\n    @describe.register\\n    def _(value: int):\\n        return \\\"int\\\"\\n\\n    @describe.register\\n    def _(value: str):\\n        return \\\"str\\\"\\n\\n    return [describe(1), describe(\\\"a\\\"), describe([1])]\\n\"\nFUNCS = [\"op_decorator_with_args\",\"op_class_decorator\",\"op_method_decorators\",\"op_lru_cache_and_recursion\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_decorfuzz_\"))\nsrc_path = tmp / \"decorfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"decorfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"decor_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


GAP_CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"import functools\\n\\n\\ndef trace(fn):\\n    calls = []\\n\\n    @functools.wraps(fn)\\n    def wrapper(*args, **kwargs):\\n        calls.append(len(args))\\n        return fn(*args, **kwargs)\\n\\n    wrapper.calls = calls\\n    return wrapper\\n\\n\\ndef repeated(times):\\n    def decorator(fn):\\n        def wrapper(*args, **kwargs):\\n            return [fn(*args, **kwargs) for _ in range(times)]\\n\\n        return wrapper\\n\\n    return decorator\\n\\n\\ndef tag(name):\\n    def decorator(cls):\\n        cls.tag = name\\n        return cls\\n\\n    return decorator\\n\\n\\n@trace\\ndef add(a, b):\\n    \\\"\\\"\\\"两数相加。\\\"\\\"\\\"\\n    return a + b\\n\\n\\n@repeated(3)\\ndef base(value):\\n    return value * 2\\n\\n\\n@tag(\\\"widget\\\")\\nclass Widget:\\n    kind = \\\"w\\\"\\n\\n\\nclass Math:\\n    factor = 2\\n\\n    @staticmethod\\n    def double(value):\\n        return value * 2\\n\\n    @classmethod\\n    def scaled(cls, value):\\n        return value * cls.factor\\n\\n    @property\\n    def label(self):\\n        return \\\"math:\\\" + str(self.factor)\\n\\n    @trace\\n    def triple(self, value):\\n        return value * 3\\n\\n\\ndef shout(text):\\n    return text.upper() + \\\"!\\\"\\n\\n\\n@functools.lru_cache(maxsize=None)\\ndef fib(n):\\n    if n < 2:\\n        return n\\n    return fib(n - 1) + fib(n - 2)\\n\\n\\ndef op_simple_decorator():\\n    return [add(2, 3), add.__name__, add.__doc__, add.calls]\\n\\n\\ndef op_decorator_with_args():\\n    return [base(4), base(-1)]\\n\\n\\ndef op_class_decorator():\\n    return [Widget.tag, Widget.kind, Widget().tag]\\n\\n\\ndef op_method_decorators():\\n    math = Math()\\n    return [Math.double(3), math.scaled(3), math.label, math.triple(3), math.triple.calls]\\n\\n\\ndef op_wraps_metadata():\\n    def outer(fn):\\n        @functools.wraps(fn)\\n        def inner(*args, **kwargs):\\n            return fn(*args, **kwargs)\\n\\n        return inner\\n\\n    @outer\\n    def named(value):\\n        \\\"\\\"\\\"文档。\\\"\\\"\\\"\\n        return value + 1\\n\\n    return [named.__name__, named.__doc__, named(1)]\\n\\n\\ndef op_stacked_decorators():\\n    def first(fn):\\n        def wrapper(value):\\n            return \\\"first(\\\" + str(fn(value)) + \\\")\\\"\\n\\n        return wrapper\\n\\n    def second(fn):\\n        def wrapper(value):\\n            return \\\"second(\\\" + str(fn(value)) + \\\")\\\"\\n\\n        return wrapper\\n\\n    @first\\n    @second\\n    def core(value):\\n        return value\\n\\n    return [core(1)]\\n\\n\\ndef op_partial_as_decorator():\\n    def log(prefix, fn, value):\\n        return prefix + str(fn(value))\\n\\n    logged = functools.partial(log, \\\"x=\\\")\\n\\n    @logged\\n    def square(value):\\n        return value * value\\n\\n    return [square(4), functools.partial(max, 3)(1, 5)]\\n\\n\\ndef op_lru_cache_and_recursion():\\n    return [fib(10), fib.cache_info().hits > 0, shout(\\\"hi\\\")]\\n\\n\\ndef op_singledispatch():\\n    @functools.singledispatch\\n    def describe(value):\\n        return \\\"obj\\\"\\n\\n    @describe.register\\n    def _(value: int):\\n        return \\\"int\\\"\\n\\n    @describe.register\\n    def _(value: str):\\n        return \\\"str\\\"\\n\\n    return [describe(1), describe(\\\"a\\\"), describe([1])]\\n\"\nFUNCS = [\"op_simple_decorator\",\"op_wraps_metadata\",\"op_stacked_decorators\",\"op_partial_as_decorator\",\"op_singledispatch\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_decorfuzz_\"))\nsrc_path = tmp / \"decorfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"decorfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"decor_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


def _run_child(child: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="cratix_decorrun_") as tmp:
        script = Path(tmp) / "child.py"
        script.write_text(child, encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, str(script), str(Path(tmp)), str(SRC)],
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
        )
        blob = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            raise AssertionError(blob[-2000:])
        return json.loads(proc.stdout.strip().splitlines()[-1])


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class DecoratorFuzzTest(unittest.TestCase):

    def test_supported_decorators_match_source(self):
        data = _run_child(CHILD)
        self.assertTrue(data.get("ok"), repr(data))
        self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
        self.assertEqual(data.get("fallback") or [], [], "出现回退：" + repr(data.get("fallback")[:10]))
        self.assertGreaterEqual(data["checked"], 4, "用例太少")

    @unittest.expectedFailure
    def test_known_gaps_still_differ(self):
        data = _run_child(GAP_CHILD)
        self.assertEqual(data["bad"], [], "已知缺口已消失，改成正向断言：" + repr(data["bad"]))


if __name__ == "__main__":
    unittest.main()
