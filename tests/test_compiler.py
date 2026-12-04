"""编译器前端与黄金模型的测试 ✅。

核心：**IR-VM 与源码行为一致** ✅ —— 这是 AOT 编译器语义安全网 ✅。
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from crft.compiler.golden import diff

CORPUS = ROOT / "tests" / "corpus"


# (文件, 函数名, [调用参数, ...]) ✅ 每个参数项是 (args, kwargs) 或 args ✅
CASES = [
    ("corpus_basic.py", "add", [(1, 2), (2.5, 0.5), ("a", "b")]),
    ("corpus_basic.py", "mixed", [(1,), (1, 5, 9, 9), ((1, 2, 3, 4), {"key": 10}), ((1,), {"zz": 1})]),
    ("corpus_basic.py", "control", [(0,), (7,), (12,)]),
    ("corpus_basic.py", "strings", [("bob", 3), ("a b", 12)]),
    ("corpus_basic.py", "containers", [([1, 2, 3],), ([],), ([-1, 0, 4, 5],)]),
    ("corpus_exceptions.py", "divide", [(6, 3), (1, 0)]),
    ("corpus_exceptions.py", "chained", [(2,), (0,), (-1,)]),
    ("corpus_exceptions.py", "custom_raise", [("key",), ("value",), ("none",)]),
    ("corpus_exceptions.py", "assertive", [(3,), (-1,)]),
    # with / for-else / while-else ✅
    ("corpus_with.py", "pure_with", [(True,), (False,)]),
    ("corpus_with.py", "pure_with_suppress", [()]),
    ("corpus_with.py", "pure_with_propagate", [()]),
    ("corpus_with.py", "pure_nested", [()]),
    ("corpus_with.py", "loop_else_break", [()]),
    ("corpus_with.py", "loop_else_no_break", [()]),
    ("corpus_with.py", "while_else_break", [()]),
    ("corpus_with.py", "while_else_no_break", [()]),
    # 推导式 ✅（独立作用域 ✅ / 多生成器 ✅ / 解包 ✅ / 嵌套 ✅）
    ("corpus_comprehensions.py", "single", [([3, -1, 2],), ([],)]),
    ("corpus_comprehensions.py", "multi", [([1, 2, 3],)]),
    ("corpus_comprehensions.py", "nested", [([[1, 2], [3]],)]),
    ("corpus_comprehensions.py", "unpack", [([(1, 2), (3, 4)],)]),
    ("corpus_comprehensions.py", "dict_multi", [({"a": [1, 2]},)]),
    ("corpus_comprehensions.py", "scoped", [([1, 2],)]),
    ("corpus_comprehensions.py", "self_iter", [()]),
    ("corpus_comprehensions.py", "setcomp_cond", [([1, 2, 3, 4, 5],)]),
    ("corpus_comprehensions.py", "filtered_multi", [([1, 2, 3],)]),
    ("corpus_comprehensions.py", "shadowed", [([1, 2],)]),
    ("corpus_comprehensions.py", "str_join", [(["a", "bb", "ccc"],)]),
    # 生成器表达式 ✅（惰性 ✅）
    ("corpus_genexp.py", "total", [([1, 2, 3],)]),
    ("corpus_genexp.py", "filtered", [([1, 2, 3, 4],)]),
    ("corpus_genexp.py", "nested", [([[1, 2], [3]],)]),
    ("corpus_genexp.py", "passthrough", [()]),
    ("corpus_genexp.py", "shadowed", [([1, 22],)]),
    ("corpus_genexp.py", "captured", [([1, 2], 10)]),
    # try/else + try/finally ✅
    ("corpus_finally.py", "simple", [()]),
    ("corpus_finally.py", "with_exception", [()]),
    ("corpus_finally.py", "with_break", [()]),
    ("corpus_finally.py", "with_continue", [()]),
    ("corpus_finally.py", "else_runs", [()]),
    ("corpus_finally.py", "else_skipped", [()]),
    ("corpus_finally.py", "nested", [()]),
    ("corpus_finally.py", "value_after", [()]),
]


def _split(call):
    if isinstance(call, tuple) and len(call) == 2 and isinstance(call[1], dict):
        return call[0], call[1]
    return call, {}


class GoldenModelTest(unittest.TestCase):
    def test_source_matches_irvm(self):
        failures = []
        for filename, func, calls in CASES:
            path = CORPUS / filename
            for call in calls:
                args, kwargs = _split(call)
                result = diff.compare_function(path, func, args, kwargs)
                if not result["match"]:
                    failures.append((filename, func, call, result))
        if failures:
            detail = chr(10).join(
                "  %s %s%s -> src=%s irvm=%s" % (f, fn, a, r["source"], r["irvm"])
                for f, fn, a, r in failures
            )
            self.fail("IR-VM 与源码不一致：" + chr(10) + detail)

    def test_constant_pool_is_used(self):
        """**常量池** ✅ —— 字面量只建一次 ✅，生成的 C 里应当出现池变量 ✅。"""
        from crft.compiler import driver as cdriver

        mc = cdriver.compile_module(CORPUS / "corpus_consts.py", "crft_pool_test")
        self.assertTrue(mc.module_ok, mc.module_reason)
        self.assertIsNotNone(mc.consts)
        # 三个函数各有一个字符串/bytes/整数常量 ✅ -> 池里至少 4 个 ✅
        self.assertGreaterEqual(len(mc.consts.entries), 4)
        self.assertIn("crft_c0", mc.c_source)
        self.assertIn("static PyObject *crft_c0", mc.c_source)
        # 关掉池 -> 不生成池变量 ✅（A/B 基准用 ✅）
        mc2 = cdriver.compile_module(CORPUS / "corpus_consts.py", "crft_pool_test", const_pool=False)
        self.assertNotIn("static PyObject *crft_c0", mc2.c_source)

    def test_unsupported_are_rejected(self):
        path = CORPUS / "corpus_unsupported.py"
        tree = diff.module_tree(path)
        # **closure / 生成器现在都支持了**（生成器：第 40~46 轮；第 47 轮起默认打开）
        for name in ("nested_async", "uses_global"):
            supported, reason = diff.classify(tree, name)
            # **global 已支持** ✅（作用域名从局部剔除 ✅，赋值走模块字典 ✅）
            if name in ("uses_global",):
                self.assertTrue(supported, name + " 现在应当被支持")
                continue
            self.assertFalse(supported, name + " 应当被拒绝")
            self.assertTrue(reason, name + " 应当给出拒绝原因")

    def test_supported_are_accepted(self):
        for filename in ("corpus_basic.py", "corpus_exceptions.py", "corpus_with.py"):
            tree = diff.module_tree(CORPUS / filename)
            for stmt in tree.body:
                # **只看函数** ✅ —— 类的成员不在 classify 的范围里 ✅ ✅
                if isinstance(stmt, ast.FunctionDef):
                    supported, reason = diff.classify(tree, stmt.name)
                    self.assertTrue(supported, stmt.name + " 不应被拒绝：" + reason)


if __name__ == "__main__":
    unittest.main()