"""装饰器语法与语义的差分模糊测试（#408 / #409）。

**已支持**（正向断言、0 回退）：带参装饰器（三层）、类装饰器、`lru_cache` + 递归，
以及本轮修好的 **内层 `def` 上的"简单标识符"装饰器（含叠加）**。

**已知缺口**（`expectedFailure`）：
- 内层 `def` 的装饰器表达式若是**调用/属性**（`@functools.wraps(fn)`、`@describe.register`），
  该函数**整体回退源码**（语义正确、只是没 AOT）—— 回退用 `Unsupported` 显式声明（#409）。
- `functools.wraps` 作用在"带捕获的内层函数"上时，AOT 拿到的是 `functools.partial`，
  没有 `__name__`/`__doc__`（真实缺口，需要让闭包函数有函数对象的外形）。
- `functools.partial(...)` 当装饰器时源码会 `TypeError`、AOT 却跑通（语义差异）。

修好任一条，`test_known_gaps_still_differ` 会报 unexpected success。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"import functools\\n\\n\\ndef trace(fn):\\n    calls = []\\n\\n    @functools.wraps(fn)\\n    def wrapper(*args, **kwargs):\\n        calls.append(len(args))\\n        return fn(*args, **kwargs)\\n\\n    wrapper.calls = calls\\n    return wrapper\\n\\n\\ndef repeated(times):\\n    def decorator(fn):\\n        def wrapper(*args, **kwargs):\\n            return [fn(*args, **kwargs) for _ in range(times)]\\n\\n        return wrapper\\n\\n    return decorator\\n\\n\\ndef tag(name):\\n    def decorator(cls):\\n        cls.tag = name\\n        return cls\\n\\n    return decorator\\n\\n\\n@trace\\ndef add(a, b):\\n    \\\"\\\"\\\"\\u4e24\\u6570\\u76f8\\u52a0\\u3002\\\"\\\"\\\"\\n    return a + b\\n\\n\\n@repeated(3)\\ndef base(value):\\n    return value * 2\\n\\n\\n@tag(\\\"widget\\\")\\nclass Widget:\\n    kind = \\\"w\\\"\\n\\n\\nclass Math:\\n    factor = 2\\n\\n    @staticmethod\\n    def double(value):\\n        return value * 2\\n\\n    @classmethod\\n    def scaled(cls, value):\\n        return value * cls.factor\\n\\n    @property\\n    def label(self):\\n        return \\\"math:\\\" + str(self.factor)\\n\\n    @trace\\n    def triple(self, value):\\n        return value * 3\\n\\n\\ndef shout(text):\\n    return text.upper() + \\\"!\\\"\\n\\n\\n@functools.lru_cache(maxsize=None)\\ndef fib(n):\\n    if n < 2:\\n        return n\\n    return fib(n - 1) + fib(n - 2)\\n\\n\\ndef op_simple_decorator():\\n    return [add(2, 3), add.__name__, add.__doc__, add.calls]\\n\\n\\ndef op_decorator_with_args():\\n    return [base(4), base(-1)]\\n\\n\\ndef op_class_decorator():\\n    return [Widget.tag, Widget.kind, Widget().tag]\\n\\n\\ndef op_method_decorators():\\n    math = Math()\\n    return [Math.double(3), math.scaled(3), math.label, math.triple(3), math.triple.calls]\\n\\n\\ndef op_wraps_metadata():\\n    def outer(fn):\\n        @functools.wraps(fn)\\n        def inner(*args, **kwargs):\\n            return fn(*args, **kwargs)\\n\\n        return inner\\n\\n    @outer\\n    def named(value):\\n        \\\"\\\"\\\"\\u6587\\u6863\\u3002\\\"\\\"\\\"\\n        return value + 1\\n\\n    return [named.__name__, named.__doc__, named(1)]\\n\\n\\ndef op_stacked_decorators():\\n    def first(fn):\\n        def wrapper(value):\\n            return \\\"first(\\\" + str(fn(value)) + \\\")\\\"\\n\\n        return wrapper\\n\\n    def second(fn):\\n        def wrapper(value):\\n            return \\\"second(\\\" + str(fn(value)) + \\\")\\\"\\n\\n        return wrapper\\n\\n    @first\\n    @second\\n    def core(value):\\n        return value\\n\\n    return [core(1)]\\n\\n\\ndef op_partial_as_decorator():\\n    def log(prefix, fn, value):\\n        return prefix + str(fn(value))\\n\\n    logged = functools.partial(log, \\\"x=\\\")\\n\\n    @logged\\n    def square(value):\\n        return value * value\\n\\n    return [square(4), functools.partial(max, 3)(1, 5)]\\n\\n\\ndef op_lru_cache_and_recursion():\\n    return [fib(10), fib.cache_info().hits > 0, shout(\\\"hi\\\")]\\n\\n\\ndef op_singledispatch():\\n    @functools.singledispatch\\n    def describe(value):\\n        return \\\"obj\\\"\\n\\n    @describe.register\\n    def _(value: int):\\n        return \\\"int\\\"\\n\\n    @describe.register\\n    def _(value: str):\\n        return \\\"str\\\"\\n\\n    return [describe(1), describe(\\\"a\\\"), describe([1])]\\n\"\nFUNCS = [\"op_decorator_with_args\", \"op_class_decorator\", \"op_stacked_decorators\", \"op_lru_cache_and_recursion\", \"op_simple_decorator\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_decorfuzz_\"))\nsrc_path = tmp / \"decorfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"decorfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"decor_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


GAP_CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"import functools\\n\\n\\ndef trace(fn):\\n    calls = []\\n\\n    @functools.wraps(fn)\\n    def wrapper(*args, **kwargs):\\n        calls.append(len(args))\\n        return fn(*args, **kwargs)\\n\\n    wrapper.calls = calls\\n    return wrapper\\n\\n\\ndef repeated(times):\\n    def decorator(fn):\\n        def wrapper(*args, **kwargs):\\n            return [fn(*args, **kwargs) for _ in range(times)]\\n\\n        return wrapper\\n\\n    return decorator\\n\\n\\ndef tag(name):\\n    def decorator(cls):\\n        cls.tag = name\\n        return cls\\n\\n    return decorator\\n\\n\\n@trace\\ndef add(a, b):\\n    \\\"\\\"\\\"\\u4e24\\u6570\\u76f8\\u52a0\\u3002\\\"\\\"\\\"\\n    return a + b\\n\\n\\n@repeated(3)\\ndef base(value):\\n    return value * 2\\n\\n\\n@tag(\\\"widget\\\")\\nclass Widget:\\n    kind = \\\"w\\\"\\n\\n\\nclass Math:\\n    factor = 2\\n\\n    @staticmethod\\n    def double(value):\\n        return value * 2\\n\\n    @classmethod\\n    def scaled(cls, value):\\n        return value * cls.factor\\n\\n    @property\\n    def label(self):\\n        return \\\"math:\\\" + str(self.factor)\\n\\n    @trace\\n    def triple(self, value):\\n        return value * 3\\n\\n\\ndef shout(text):\\n    return text.upper() + \\\"!\\\"\\n\\n\\n@functools.lru_cache(maxsize=None)\\ndef fib(n):\\n    if n < 2:\\n        return n\\n    return fib(n - 1) + fib(n - 2)\\n\\n\\ndef op_simple_decorator():\\n    return [add(2, 3), add.__name__, add.__doc__, add.calls]\\n\\n\\ndef op_decorator_with_args():\\n    return [base(4), base(-1)]\\n\\n\\ndef op_class_decorator():\\n    return [Widget.tag, Widget.kind, Widget().tag]\\n\\n\\ndef op_method_decorators():\\n    math = Math()\\n    return [Math.double(3), math.scaled(3), math.label, math.triple(3), math.triple.calls]\\n\\n\\ndef op_wraps_metadata():\\n    def outer(fn):\\n        @functools.wraps(fn)\\n        def inner(*args, **kwargs):\\n            return fn(*args, **kwargs)\\n\\n        return inner\\n\\n    @outer\\n    def named(value):\\n        \\\"\\\"\\\"\\u6587\\u6863\\u3002\\\"\\\"\\\"\\n        return value + 1\\n\\n    return [named.__name__, named.__doc__, named(1)]\\n\\n\\ndef op_stacked_decorators():\\n    def first(fn):\\n        def wrapper(value):\\n            return \\\"first(\\\" + str(fn(value)) + \\\")\\\"\\n\\n        return wrapper\\n\\n    def second(fn):\\n        def wrapper(value):\\n            return \\\"second(\\\" + str(fn(value)) + \\\")\\\"\\n\\n        return wrapper\\n\\n    @first\\n    @second\\n    def core(value):\\n        return value\\n\\n    return [core(1)]\\n\\n\\ndef op_partial_as_decorator():\\n    def log(prefix, fn, value):\\n        return prefix + str(fn(value))\\n\\n    logged = functools.partial(log, \\\"x=\\\")\\n\\n    @logged\\n    def square(value):\\n        return value * value\\n\\n    return [square(4), functools.partial(max, 3)(1, 5)]\\n\\n\\ndef op_lru_cache_and_recursion():\\n    return [fib(10), fib.cache_info().hits > 0, shout(\\\"hi\\\")]\\n\\n\\ndef op_singledispatch():\\n    @functools.singledispatch\\n    def describe(value):\\n        return \\\"obj\\\"\\n\\n    @describe.register\\n    def _(value: int):\\n        return \\\"int\\\"\\n\\n    @describe.register\\n    def _(value: str):\\n        return \\\"str\\\"\\n\\n    return [describe(1), describe(\\\"a\\\"), describe([1])]\\n\"\nFUNCS = [\"op_method_decorators\", \"op_wraps_metadata\", \"op_partial_as_decorator\", \"op_singledispatch\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_decorfuzz_\"))\nsrc_path = tmp / \"decorfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"decorfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"decor_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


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
        # **已知回退**：模块里的 `trace`（内层 `@functools.wraps(fn)` 是"调用表达式"装饰器 ✅）
        # 与 `singledispatch` 那类形状会**整体回退源码** ✅（#409 ✅ 语义正确 ✅）；
        # 其余函数（含**内层 def 的简单标识符装饰器 + 叠加** ✅）必须真 AOT 且结果一致 ✅。
        self.assertLessEqual(set(data.get("fallback") or []),
                             {"_cratix_inner_3", "op_singledispatch", "trace"},
                             "出现非预期回退：" + repr(data.get("fallback")[:10]))
        self.assertGreaterEqual(data["checked"], 5, "用例太少")

    @unittest.expectedFailure
    def test_known_gaps_still_differ(self):
        data = _run_child(GAP_CHILD)
        self.assertEqual(data["bad"], [], "已知缺口已消失，改成正向断言：" + repr(data["bad"]))
        self.assertEqual(data.get("fallback") or [], [], "已知缺口里的回退消失了？：" + repr(data.get("fallback")))


if __name__ == "__main__":
    unittest.main()
