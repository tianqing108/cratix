"""IR 工具与优化遍的测试。

为什么单开一份：IR 以前**没有任何单测** —— 结构错误只会在 codegen 里以 IndexError /
静默错位的形式暴露；而"某个折叠能不能生效、该不该生效"也没有口径。

覆盖三层：

    1. IR 工具本身（walk 覆盖 data 子树 / validate / dump-load / span）；
    2. 常量折叠（该折的折、**不该折的不折** —— 字符串拼接是记录的取舍，见 ROADMAP #448）；
    3. 语句级优化遍（常量分支 / 不可达剪除 / 恒真 assert）与"模块体不动"的边界。
"""

from __future__ import annotations

import ast
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from crft.compiler import builder, ir, optimize  # noqa: E402
from crft.compiler.golden import diff  # noqa: E402

CORPUS = ROOT / "tests" / "corpus"


def _module(src: str):
    return builder.build_module(ast.parse(src))


def _body(src: str):
    return builder.build_function(ast.parse(src).body[0])["body"]


def _expr(src: str):
    """取 `def f(...): return <expr>` 里那条表达式。"""
    body = _body(src)
    return body[0].kids[0]


class IrToolsTest(unittest.TestCase):

    def test_walk_covers_data_subtrees(self):
        """walk 必须看到 data 里的子树（解包目标 / with / dict 解包 / 推导式三元组）。"""
        src = (
            "def f(o, xs):\n"
            "    a, b = o\n"
            "    d = {**o, \"k\": 1}\n"
            "    return [y for y in xs if y]\n"
        )
        kinds = [n.kind for n in ir.walk(_module(src))]
        self.assertIn("assign", kinds)
        stored = sorted(
            n.get("id") for n in ir.walk(_module(src))
            if n.kind == "name" and n.get("ctx") == "store"
        )
        # a / b 只存在于 assign 的 data["targets"] 里 —— 只看 kids 会漏掉它们
        self.assertIn("a", stored)
        self.assertIn("b", stored)
        # 推导式的 (target, iter, ifs) 三元组也必须在遍历范围内
        self.assertIn("y", stored)

    def test_walk_survives_placeholder_none(self):
        """kids 里的 None 占位（with/dict/slice/raise）不能让遍历崩。"""
        src = (
            "def f(o):\n"
            "    d = {**o}\n"
            "    with o:\n"
            "        s = o[1:2]\n"
            "    raise ValueError(1)\n"
        )
        nodes = list(ir.walk(_module(src)))
        self.assertGreater(len(nodes), 5)
        self.assertEqual(ir.validate(_module(src)), [])

    def test_validate_clean_over_corpus(self):
        from crft.compiler.frontend.subset import Unsupported
        checked = 0
        for path in sorted(CORPUS.glob("*.py")):
            try:
                module = builder.build_module(ast.parse(path.read_text(encoding="utf-8")))
            except Unsupported:
                continue
            checked += 1
            self.assertEqual(ir.validate(module), [], path.name)
        self.assertGreater(checked, 20, "语料太少，这个测试没意义")

    def test_validate_catches_bad_shape(self):
        broken = ir.node("binop", ir.node("const", value=1), op="+")
        problems = ir.validate(broken)
        self.assertTrue(any("kids 元数" in item for item in problems), problems)
        bad_field = ir.Node("binop", {"nope": 1}, [ir.node("const", value=1), ir.node("const", value=2)])
        self.assertTrue(any("非法字段" in item for item in ir.validate(bad_field)))

    def test_dump_load_roundtrip(self):
        module = builder.build_module(
            ast.parse((CORPUS / "corpus_basic.py").read_text(encoding="utf-8"))
        )
        snapshot = ir.dump(module)
        restored = ir.load(json.loads(json.dumps(snapshot)))
        self.assertEqual(ir.dump(restored), snapshot)
        self.assertEqual(ir.validate(restored), [])

    def test_span_present_on_semantic_nodes(self):
        module = builder.build_module(
            ast.parse((CORPUS / "corpus_basic.py").read_text(encoding="utf-8"))
        )
        missing = [
            n.kind for n in ir.walk(module)
            if n.kind not in ("module", "params") and n.span is None
        ]
        self.assertEqual(missing, [], "这些节点没有位置信息：" + repr(sorted(set(missing))))


class ConstantFoldTest(unittest.TestCase):

    def test_unary_minus_folded(self):
        expr = _expr("def f(x):\n    return x * -1\n")
        right = expr.kids[1]
        self.assertEqual(right.kind, "const")
        self.assertEqual(right.get("value"), -1)

    def test_compare_const_folded(self):
        """`1 < 2` 折成 True，随后的常量分支再被优化遍收掉。"""
        expr = _expr("def f():\n    return 1 < 2\n")
        self.assertEqual(expr.kind, "const")
        self.assertIs(expr.get("value"), True)
        body = _body("def f():\n    if 1 < 2:\n        return 1\n    return 0\n")
        self.assertEqual([s.kind for s in body], ["return"])
        self.assertEqual(body[0].kids[0].get("value"), 1)

    def test_compare_chain_folded(self):
        expr = _expr("def f():\n    return 1 < 2 < 3\n")
        self.assertEqual(expr.kind, "const")
        self.assertIs(expr.get("value"), True)

    def test_incomparable_not_folded(self):
        """1 < \"a\" 在运行期抛 TypeError —— 不能在构建期折成 False。"""
        expr = _expr("def f():\n    return 1 < \"a\"\n")
        self.assertEqual(expr.kind, "compare")

    def test_boolop_short_circuit_folded(self):
        expr = _expr("def f(x):\n    return 0 and x\n")
        self.assertEqual(expr.kind, "const")
        self.assertEqual(expr.get("value"), 0)

    def test_boolop_prefix_stripped(self):
        """`1 and x` / `"" or x` 的前缀常量无副作用 —— 剥掉只剩 x。"""
        expr = _expr("def f(x):\n    return 1 and x\n")
        self.assertEqual(expr.kind, "name")
        self.assertEqual(expr.get("id"), "x")
        expr = _expr("def f(x):\n    return \"\" or x\n")
        self.assertEqual(expr.kind, "name")

    def test_boolop_trailing_const_not_folded(self):
        """**语义护栏**：`x and 0` / `x or 1` 里的 0 / 1 不决定结果。

        x 为假时 `x and 0` 返回 x 本身（不是 0）；x 为真时 `x or 1` 返回 x 本身。
        折了就是静默错值 —— 这条曾经真的写错过（只扫全部操作数，没有只看前缀）。
        """
        for src in ("def f(x):\n    return x and 0\n", "def f(x):\n    return x or 1\n"):
            expr = _expr(src)
            self.assertEqual(expr.kind, "boolop", src)

    def test_boolop_all_const(self):
        self.assertEqual(_expr("def f():\n    return 1 and 2\n").get("value"), 2)
        self.assertEqual(_expr("def f():\n    return 0 or 1\n").get("value"), 1)
        self.assertEqual(_expr("def f():\n    return \"\" or 0\n").get("value"), 0)

    def test_fstring_literal_folded(self):
        expr = _expr("def f():\n    return f\"abc\"\n")
        self.assertEqual(expr.kind, "const")
        self.assertEqual(expr.get("value"), "abc")

    def test_string_concat_not_folded(self):
        """字符串拼接的对象身份是已记录的取舍（ROADMAP #448）。"""
        expr = _expr("def f():\n    return \"ab\" + \"c\"\n")
        self.assertEqual(expr.kind, "binop")

    def test_container_literal_not_folded(self):
        expr = _expr("def f():\n    return (1, 2, 3)\n")
        self.assertEqual(expr.kind, "tuple")

    def test_pow_fold_is_bounded(self):
        self.assertEqual(_expr("def f():\n    return 2 ** 10\n").get("value"), 1024)
        self.assertEqual(_expr("def f():\n    return 2 ** 100000\n").kind, "binop")

    def test_div_by_zero_not_folded(self):
        """构建期不能把运行期的 ZeroDivisionError 变成构建失败。"""
        self.assertEqual(_expr("def f():\n    return 1 / 0\n").kind, "binop")

    def test_ifexp_const_folded(self):
        expr = _expr("def f(x, y):\n    return x if 1 else y\n")
        self.assertEqual(expr.kind, "name")
        self.assertEqual(expr.get("id"), "x")


class SimplifyPassTest(unittest.TestCase):

    def test_unreachable_pruned(self):
        body = _body(
            "def f(x):\n"
            "    return x\n"
            "    x = x + 1\n"
            "    print(x)\n"
        )
        self.assertEqual([s.kind for s in body], ["return"])

    def test_if_const_branch_folded(self):
        body = _body(
            "def f():\n"
            "    if 1:\n"
            "        return 1\n"
            "    return 2\n"
        )
        self.assertEqual([s.kind for s in body], ["return"])
        self.assertEqual(body[0].kids[0].get("value"), 1)

    def test_if_false_drops_body(self):
        body = _body(
            "def f(x):\n"
            "    if 0:\n"
            "        x = 1\n"
            "    return x\n"
        )
        self.assertEqual([s.kind for s in body], ["return"])

    def test_while_false_keeps_else(self):
        body = _body(
            "def f():\n"
            "    while 0:\n"
            "        x = 1\n"
            "    else:\n"
            "        y = 2\n"
            "    return 0\n"
        )
        self.assertEqual([s.kind for s in body], ["assign", "return"])

    def test_assert_true_dropped(self):
        body = _body("def f(x):\n    assert True\n    return x\n")
        self.assertEqual([s.kind for s in body], ["return"])

    def test_assert_expr_kept(self):
        body = _body("def f(x):\n    assert x\n    return x\n")
        self.assertEqual([s.kind for s in body], ["assert", "return"])

    def test_handler_and_finally_simplified(self):
        body = _body(
            "def f(x):\n"
            "    try:\n"
            "        raise ValueError(1)\n"
            "        x = 9\n"
            "    except ValueError:\n"
            "        if 1:\n"
            "            x = 1\n"
            "        return x\n"
            "        x = 2\n"
            "    finally:\n"
            "        if 0:\n"
            "            x = 3\n"
        )
        self.assertEqual([s.kind for s in body], ["try"])
        try_node = body[0]
        self.assertEqual([s.kind for s in try_node.get("body")], ["raise"])
        handler = try_node.get("handlers")[0]
        self.assertEqual([s.kind for s in handler.kids], ["assign", "return"])
        self.assertEqual(list(try_node.get("finalbody")), [])

    def test_module_body_not_simplified(self):
        """模块体不动：driver 按语句下标对齐 fallback/类插入点（stmt_marks）。"""
        module = _module("if False:\n    X = 1\nY = 2\n")
        self.assertEqual([s.kind for s in module.get("body")], ["if", "assign"])

    def test_simplify_is_idempotent(self):
        body = _body(
            "def f(x):\n"
            "    if 1:\n"
            "        return x\n"
            "    return 0\n"
        )
        again = optimize.simplify_body(list(body))
        self.assertEqual([s.kind for s in again], [s.kind for s in body])


class SliceFastPathTest(unittest.TestCase):
    """**IR 有信息、codegen 吃不到** 的一个实例：缺省切片上界。

    IR 用 `None` 表示 `s[2:]` 里"缺省的上界"，而 codegen 以前先判 None 再赋哨兵，
    于是 `s[2:]` 永远退回通用订阅（那段 clamp 是死代码）。这里钉住"快路径真的进了"。
    """

    SRC = (
        "def open_ended(s):\n"
        "    return s[2:]\n"
        "\n"
        "def upper_only(s):\n"
        "    return s[:2]\n"
        "\n"
        "def negative_open(s):\n"
        "    return s[-3:]\n"
        "\n"
        "def with_step(s):\n"
        "    return s[::2]\n"
    )

    def _c_source(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_slice.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_slice")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc.c_source

    def test_open_ended_slice_uses_substring(self):
        source = self._c_source()
        # 三个"缺省一端"的切片都该走 PyUnicode_Substring；带 step 的那个不该走。
        self.assertEqual(source.count("PyUnicode_Substring"), 3, "缺省上界的切片没进快路径")

    def test_step_slice_stays_generic(self):
        source = self._c_source()
        # 带 step 的 `s[::2]` 走通用订阅（PyObject_GetItem），不进子串快路径
        self.assertIn("PyObject_GetItem", source)


class BuiltinShadowingTest(unittest.TestCase):
    """**形状快路径必须认绑定，不能只认名字**。

    这三条都是**静默错值**（不是慢）：

        def f(len, xs): return len(xs)      -> 以前翻成 PyObject_Length，返回 2 而不是 fp(xs)
        def f(range, n): for i in range(n)  -> 以前仍走 range 快路径，根本没调那个 range
        for i in range(*t)                  -> 以前生成 range(t)，运行期 "tuple cannot be ..."

    实测（编译成 .pyd 后跑）：三条都从"错值/异常"变成与源码一致。
    """

    SRC = (
        "def plain_len(xs):\n"
        "    return len(xs)\n"
        "\n"
        "def shadow_len(len, xs):\n"
        "    return len(xs)\n"
        "\n"
        "def plain_range(n):\n"
        "    out = []\n"
        "    for i in range(n):\n"
        "        out.append(i)\n"
        "    return out\n"
        "\n"
        "def shadow_range(range, n):\n"
        "    out = []\n"
        "    for i in range(n):\n"
        "        out.append(i)\n"
        "    return out\n"
        "\n"
        "def star_range(t):\n"
        "    out = []\n"
        "    for i in range(*t):\n"
        "        out.append(i)\n"
        "    return out\n"
        "\n"
        "def plain_enum(xs):\n"
        "    out = []\n"
        "    for i, x in enumerate(xs):\n"
        "        out.append(i)\n"
        "    return out\n"
        "\n"
        "def shadow_enum(enumerate, xs):\n"
        "    out = []\n"
        "    for i, x in enumerate(xs):\n"
        "        out.append(i)\n"
        "    return out\n"
    )

    def _function_sources(self):
        from crft.compiler import driver
        import re
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_shadow.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_shadow")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        out = {}
        for name in ("plain_len", "shadow_len", "plain_range", "shadow_range",
                     "star_range", "plain_enum", "shadow_enum"):
            match = re.search(
                r"static PyObject \*crft_fn_v_" + name + r"\(.*?\n\}\n", mc.c_source, re.S
            )
            self.assertIsNotNone(match, name)
            out[name] = match.group(0)
        return out

    def test_plain_builtins_still_specialized(self):
        bodies = self._function_sources()
        self.assertIn("PyObject_Length", bodies["plain_len"])
        self.assertIn("PyLong_FromLongLong(crft_i64_", bodies["plain_range"])
        self.assertIn("PyLong_FromLongLong(crft_i64_", bodies["plain_enum"])

    def test_shadowed_len_not_inlined(self):
        self.assertNotIn("PyObject_Length", self._function_sources()["shadow_len"])

    def test_shadowed_range_not_specialized(self):
        self.assertNotIn("PyLong_FromLongLong(crft_i64_", self._function_sources()["shadow_range"])

    def test_shadowed_enumerate_not_specialized(self):
        body = self._function_sources()["shadow_enum"]
        self.assertNotIn("PyLong_FromLongLong(crft_i64_", body)

    def test_starred_range_not_specialized(self):
        body = self._function_sources()["star_range"]
        self.assertNotIn("PyLong_FromLongLong(crft_i64_", body)

    def test_module_level_shadow_not_inlined(self):
        """模块级 `len = ...` 也算遮蔽（driver 把 module_bindings 传进 codegen）。"""
        from crft.compiler import driver
        import re

        def compiled(src, name):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / (name + ".py")
                path.write_text(src, encoding="utf-8")
                mc = driver.compile_module(path, name)
            self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
            match = re.search(r"static PyObject \*crft_fn_v_f\(.*?\n\}\n", mc.c_source, re.S)
            self.assertIsNotNone(match)
            return match.group(0)

        shadowed = compiled("len = lambda xs: 99\n\ndef f(xs):\n    return len(xs)\n", "m_mod_shadow")
        clean = compiled("def f(xs):\n    return len(xs)\n", "m_mod_clean")
        self.assertNotIn("PyObject_Length", shadowed)
        self.assertIn("PyObject_Length", clean)


class CodegenLoweringTest(unittest.TestCase):
    """IR 已经折出来的常量，后端要**吃到**（而不是每轮重新求值/白判）。"""

    SRC = (
        "class Base:\n"
        "    def m(self, super):\n"
        "        return super()\n"
        "\n"
        "    def n(self):\n"
        "        return super()\n"
        "\n"
        "def once(n):\n"
        "    while True:\n"
        "        n = n + 1\n"
        "        break\n"
        "    return n\n"
        "\n"
        "def cond(n):\n"
        "    while n > 0:\n"
        "        n = n - 1\n"
        "    return n\n"
    )

    def _bodies(self):
        from crft.compiler import driver
        import re
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_lower.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_lower")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        out = {}
        for cname in ("crft_fn_v_once", "crft_fn_v_cond", "crft_fn_v_Base_m", "crft_fn_v_Base_n"):
            match = re.search(r"static PyObject \*" + cname + r"\(.*?\n\}\n", mc.c_source, re.S)
            out[cname.replace("crft_fn_v_", "")] = match.group(0) if match else ""
        return out

    def test_while_true_does_not_test_each_round(self):
        bodies = self._bodies()
        self.assertEqual(bodies["once"].count("crft_truth"), 0)
        # `while n > 0:` 走条件上下文 -> 直接 RichCompareBool，不再建 bool 对象
        self.assertIn("PyObject_RichCompareBool", bodies["cond"])
        self.assertEqual(bodies["cond"].count("crft_truth"), 0)
        self.assertNotIn("Py_NewRef(Py_True)", bodies["cond"])
        self.assertNotIn("Py_NewRef(Py_False)", bodies["cond"])


    SRC_COND = (
        "def cmp_if(a, b):\n"
        "    if a < b:\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def plain_if(x):\n"
        "    if x:\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def value_ctx(a, b):\n"
        "    return a < b\n"
        "\n"
        "def and_cond(a, b, c):\n"
        "    if a < b and b < c:\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def mem_cond(key, d):\n"
        "    if key in d:\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def chain_cond(a, b, c):\n"
        "    if a < b < c:\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def chain_value(a, b, c):\n"
        "    return a < b < c\n"
    )

    def _cond_bodies(self):
        from crft.compiler import driver
        import re
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_cond.py"
            path.write_text(self.SRC_COND, encoding="utf-8")
            mc = driver.compile_module(path, "mod_cond")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        out = {}
        for name in ("cmp_if", "plain_if", "value_ctx", "and_cond", "mem_cond", "chain_cond", "chain_value"):
            match = re.search(
                r"static PyObject \*crft_fn_v_" + name + r"\(.*?\n\}\n", mc.c_source, re.S
            )
            self.assertIsNotNone(match, name)
            out[name] = match.group(0)
        return out

    def test_comparison_condition_does_not_build_bool(self):
        """条件上下文：比较结果直接当 0/1 用，不建 True/False 对象。"""
        body = self._cond_bodies()["cmp_if"]
        self.assertIn("PyObject_RichCompareBool", body)
        self.assertNotIn("Py_NewRef(Py_True)", body)
        self.assertEqual(body.count("crft_truth"), 0)

    def test_value_context_still_builds_bool(self):
        """值上下文必须照旧产出 bool 对象（`return a < b` 要返回 True/False）。"""
        body = self._cond_bodies()["value_ctx"]
        self.assertIn("Py_NewRef(Py_True)", body)


    def test_membership_condition_does_not_build_bool(self):
        """`if key in d:` 走 `PySequence_Contains` 的 int，不建 bool 对象。"""
        body = self._cond_bodies()["mem_cond"]
        self.assertIn("PySequence_Contains", body)
        self.assertNotIn("Py_NewRef(Py_True)", body)
        self.assertEqual(body.count("crft_truth"), 0)

    def test_chained_condition_does_not_build_bool(self):
        """`if a < b < c:` 逐对 RichCompareBool 短路，中间不物化 bool。"""
        body = self._cond_bodies()["chain_cond"]
        self.assertGreaterEqual(body.count("PyObject_RichCompareBool"), 2)
        self.assertNotIn("Py_NewRef(Py_True)", body)

    def test_chained_value_still_builds_bool(self):
        """`return a < b < c` 是值上下文 -> 仍然产出 bool 对象。"""
        body = self._cond_bodies()["chain_value"]
        self.assertIn("Py_NewRef(Py_True)", body)
    def test_plain_name_condition_uses_truth(self):
        body = self._cond_bodies()["plain_if"]
        self.assertGreaterEqual(body.count("crft_truth"), 1)

    def test_and_condition_short_circuits_without_bool(self):
        body = self._cond_bodies()["and_cond"]
        self.assertEqual(body.count("crft_truth"), 0)
        self.assertNotIn("Py_NewRef(Py_True)", body)
        self.assertGreaterEqual(body.count("PyObject_RichCompareBool"), 2)

    def test_zero_arg_super_respects_shadowing(self):
        bodies = self._bodies()
        self.assertNotIn("PySuper_Type", bodies["Base_m"])
        self.assertIn("PySuper_Type", bodies["Base_n"])


class BindingAnnotationTest(unittest.TestCase):
    """**IR 的静态事实**：每个 `name` 节点带 `binding`（local/cell/global/builtin/comp）。

    为什么单列一类：这是 codegen 第一次不再"每次现查 scope"。标注错了会静默改变内建快路径的
    判定（`len` / `range` / `super`），所以必须钉住取值口径。
    """

    SRC = (
        "LIMIT = 10\n"
        "\n"
        "def outer(xs):\n"
        "    total = 0\n"
        "    for x in xs:\n"
        "        total = total + x\n"
        "    doubled = [y * 2 for y in xs if y]\n"
        "    def nested(z):\n"
        "        return z + total + LIMIT\n"
        "    return total, doubled, nested(len(xs))\n"
        "\n"
        "def plain(items):\n"
        "    return [v for v in items]\n"
    )

    def _bindings(self):
        from crft.compiler import driver, ir
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_bind.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_bind")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        out = {}
        for gen in mc.functions:
            table = {}
            for node in ir.walk(ir.Node("module", {"body": list(gen.body)})):
                if node.kind == "name":
                    table.setdefault(node.get("id"), set()).add(node.get("binding"))
            out[gen.func_name] = table
        return out

    def test_all_names_are_annotated(self):
        for func, table in self._bindings().items():
            for name, values in table.items():
                self.assertNotIn(None, values, func + " 里的 " + name + " 没有 binding")

    def test_local_and_global(self):
        outer = self._bindings()["outer"]
        self.assertEqual(outer["xs"], {"local"})
        self.assertEqual(outer["total"], {"local"})
        self.assertEqual(outer["LIMIT"], {"global"})
        self.assertEqual(outer["len"], {"builtin"})

    def test_comprehension_target_is_comp(self):
        outer = self._bindings()["outer"]
        self.assertEqual(outer["y"], {"comp"})
        # 最外层 iterable 在外层作用域求值 -> 它是 local，不是 comp
        plain = self._bindings()["plain"]
        self.assertEqual(plain["items"], {"local"})
        self.assertEqual(plain["v"], {"comp"})

    def test_captured_name_is_cell_in_inner(self):
        tables = self._bindings()
        inner = [t for f, t in tables.items() if f.startswith("_crft_inner")][0]
        self.assertEqual(inner["total"], {"cell"})
        self.assertEqual(inner["LIMIT"], {"global"})
        self.assertEqual(inner["z"], {"local"})


_PROP_SRC = (
    "LIMIT = 10\n"
    "\n"
    "def folded_branch():\n"
    "    x = 10\n"
    "    if x > 5:\n"
    "        return 1\n"
    "    return 0\n"
    "\n"
    "def operand(y):\n"
    "    s = \"prefix\"\n"
    "    return s + y\n"
    "\n"
    "def overwritten(y):\n"
    "    x = 1\n"
    "    x = y\n"
    "    return x\n"
    "\n"
    "def in_loop():\n"
    "    x = 1\n"
    "    total = 0\n"
    "    for i in range(3):\n"
    "        total = total + x\n"
    "    return total\n"
    "\n"
    "def uses_global():\n"
    "    return LIMIT\n"
    "\n"
    "def uses_deleted():\n"
    "    x = 1\n"
    "    del x\n"
    "    return 0\n"
    "\n"
    "def nested_scope():\n"
    "    x = 1\n"
    "    def inner():\n"
    "        return x\n"
    "    return inner()\n"
)

_PROP_CACHE: dict = {}


def _prop_bodies():
    if _PROP_CACHE.get("bodies"):
        return _PROP_CACHE["bodies"]
    from crft.compiler import driver
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "mod_prop.py"
        path.write_text(_PROP_SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_prop")
    assert mc.module_ok, mc.module_reason
    _PROP_CACHE["bodies"] = {gen.func_name: list(gen.body) for gen in mc.functions}
    return _PROP_CACHE["bodies"]


class ConstPropagationTest(unittest.TestCase):
    """**局部常量传播**：`x = 10` 之后同一段直线范围里的读直接换成常量。

    安全前提写在 `optimize.propagate_constants` 的 docstring 里：只传播"普通局部"、
    不进嵌套作用域、只替换 load；身份由同一个常量池条目保证。
    """

    def test_branch_on_local_const_is_folded(self):
        body = _prop_bodies()["folded_branch"]
        self.assertEqual([s.kind for s in body], ["assign", "return"])
        self.assertEqual(body[1].kids[0].get("value"), 1)

    def test_const_is_substituted_into_operand(self):
        body = _prop_bodies()["operand"]
        expr = body[1].kids[0]
        self.assertEqual(expr.kind, "binop")
        self.assertEqual(expr.kids[0].kind, "const")
        self.assertEqual(expr.kids[0].get("value"), "prefix")

    def test_overwritten_local_is_not_propagated(self):
        body = _prop_bodies()["overwritten"]
        self.assertEqual(body[2].kids[0].kind, "name")
        self.assertEqual(body[2].kids[0].get("id"), "x")

    def test_propagation_into_loop_body(self):
        body = _prop_bodies()["in_loop"]
        loop = [s for s in body if s.kind == "for"][0]
        assign = [s for s in loop.get("body") if s.kind == "assign"][0]
        self.assertEqual(assign.kids[0].kids[1].kind, "const")
        self.assertEqual(assign.kids[0].kids[1].get("value"), 1)

    def test_module_global_is_not_propagated(self):
        body = _prop_bodies()["uses_global"]
        self.assertEqual(body[0].kids[0].kind, "name")

    def test_deleted_local_is_not_propagated(self):
        body = _prop_bodies()["uses_deleted"]
        self.assertEqual(body[0].kind, "assign")
        self.assertEqual(body[1].kind, "delete")

    def test_no_propagation_into_nested_scope(self):
        from crft.compiler import ir
        body = _prop_bodies()["nested_scope"]
        inner = [s for s in body if s.kind == "funcdef"][0]
        names = [n for n in ir.walk(inner) if n.kind == "name" and n.get("id") == "x"]
        self.assertTrue(names, "内层 def 里应当仍有 name x")
        self.assertTrue(all(n.kind == "name" for n in names))


class DeadScaffoldingTest(unittest.TestCase):
    """静态就能回答的事，别发成运行期代码：空 `else` / 用不上的退栈段。"""

    SRC = (
        "def plain_if(x):\n"
        "    if x:\n"
        "        return 1\n"
        "    return 0\n"
        "\n"
        "def plain_loop(n):\n"
        "    total = 0\n"
        "    for i in range(n):\n"
        "        if i == 2:\n"
        "            continue\n"
        "        total = total + i\n"
        "    return total\n"
        "\n"
        "def with_loop(log):\n"
        "    for i in range(2):\n"
        "        with log:\n"
        "            break\n"
        "    return 0\n"
    )

    def _bodies(self):
        from crft.compiler import driver
        import re
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_scaffold.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_scaffold")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        out = {}
        for name in ("plain_if", "plain_loop", "with_loop"):
            match = re.search(
                r"static PyObject \*crft_fn_v_" + name + r"\(.*?\n\}\n", mc.c_source, re.S
            )
            self.assertIsNotNone(match, name)
            out[name] = match.group(0)
        return out

    def test_if_without_else_emits_no_empty_block(self):
        """没有 `else` 的 `if` 不该发一个空块（`} else {` + `}` 两行）。

        注意别断言整个函数里没有 `} else {` —— 参数绑定序言里本来就有。
        """
        body = self._bodies()["plain_if"]
        self.assertIn("if (crft_truth(crft_t0)) {", body)
        self.assertNotIn("} else {\n    }", body)

    def test_function_without_frames_has_no_unwind_loop(self):
        body = self._bodies()["plain_loop"]
        self.assertNotIn("while (crft_try_n > 0)", body)

    def test_plain_loop_break_has_no_unwinder(self):
        body = self._bodies()["plain_loop"]
        self.assertNotIn("while (crft_try_n > ", body)

    def test_function_with_with_keeps_unwind_loop(self):
        body = self._bodies()["with_loop"]
        self.assertIn("while (crft_try_n > 0)", body)

    def test_loop_with_with_keeps_unwinder(self):
        body = self._bodies()["with_loop"]
        self.assertIn("while (crft_try_n > ", body)


class TempReuseTest(unittest.TestCase):
    """**临时量复用**：同一个 C 块里，刚被置 NULL 的槽位可以再拿去用。

    安全性靠 epoch：任何 `{` / `}` 都让"槽位为空"的证明作废（另一支可能没走到释放点）。
    这里只钉"确实复用到了"和"每个用到的槽位都有声明"——泄漏/崩溃由编译级测试
    （`test_no_leak` / 差分 fuzz / 覆盖率扫描）兜住。
    """

    SRC = (
        "def straight(x):\n"
        "    a = x + 1\n"
        "    b = a * 2\n"
        "    c = b - 3\n"
        "    return a + b + c\n"
    )

    def _source(self):
        from crft.compiler import driver
        import re
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_temps.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_temps")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        match = re.search(r"static PyObject \*crft_fn_v_straight\(.*?\n\}\n", mc.c_source, re.S)
        self.assertIsNotNone(match)
        return match.group(0)

    BOXED_SRC = (
        "def straight_float(x):\n"
        "    a = x + 1.5\n"
        "    b = a * 2.5\n"
        "    c = b - 3.5\n"
        "    return a + b + c\n"
    )

    def test_temp_slots_are_reused(self):
        """三段直线赋值不该各自占一套新槽位（以前是 9~12 个，现在应当明显更少）。

        ⚠️ 这里用**浮点常量**的版本量：`straight(x)` 现在会进整数流（形参带守卫），
        每条赋值多出一条装箱回退路径，槽位数自然更多 —— 那条路径的复用由下一条测试盯。
        """
        import re
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_temps_float.py"
            path.write_text(self.BOXED_SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_temps_float")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        match = re.search(r"static PyObject \*crft_fn_v_straight_float\(.*?\n\}\n", mc.c_source, re.S)
        self.assertIsNotNone(match)
        temps = set(re.findall(r"\bcrft_t(\d+)\b", match.group(0)))
        self.assertLessEqual(len(temps), 6, "临时量没复用起来：" + repr(sorted(temps)))

    def test_temp_slots_are_reused_with_int_fast_path(self):
        """整数快路径 + 装箱回退共存时也要复用（goto 写法：13 -> 10）。"""
        import re
        body = self._source()
        temps = set(re.findall(r"\bcrft_t(\d+)\b", body))
        self.assertLessEqual(len(temps), 10, "快路径版本没复用起来：" + repr(sorted(temps)))

    def test_every_used_temp_is_declared(self):
        """复用的名字必须是**已声明过**的那一个（否则 C 里会冒出未声明变量）。"""
        import re
        body = self._source()
        used = set(re.findall(r"\bcrft_t\d+\b", body))
        declared = set(re.findall(r"PyObject \*(crft_t\d+) = NULL;", body))
        self.assertTrue(declared <= used)
        self.assertEqual(used - declared, set(), "这些临时量没有声明：" + repr(sorted(used - declared)))


class OptimizePipelineTest(unittest.TestCase):
    """优化遍的唯一入口 optimize.optimize_body + 结构自检闸（CRFT_IR_VALIDATE=1）。"""

    SRC = (
        "def mixed(x):\n"
        "    n = 10\n"
        "    if n > 5:\n"
        "        return x + n\n"
        "    return 0\n"
    )

    def _compile(self, env_value=None):
        import os
        from crft.compiler import driver
        previous = os.environ.get("CRFT_IR_VALIDATE")
        if env_value is None:
            os.environ.pop("CRFT_IR_VALIDATE", None)
        else:
            os.environ["CRFT_IR_VALIDATE"] = env_value
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "mod_pipeline.py"
                path.write_text(self.SRC, encoding="utf-8")
                return driver.compile_module(path, "mod_pipeline")
        finally:
            if previous is None:
                os.environ.pop("CRFT_IR_VALIDATE", None)
            else:
                os.environ["CRFT_IR_VALIDATE"] = previous

    def test_stats_are_recorded(self):
        mc = self._compile()
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        gen = [g for g in mc.functions if g.func_name == "mixed"][0]
        self.assertGreater(gen.ir_stats.get("annotated", 0), 0)
        self.assertEqual(gen.ir_stats.get("validated", 0), 0, "默认不跑校验（零开销）")

    def test_validation_gate_runs_when_enabled(self):
        mc = self._compile("1")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        gen = [g for g in mc.functions if g.func_name == "mixed"][0]
        self.assertEqual(gen.ir_stats.get("validated"), 1)

    def test_validation_gate_falls_back_on_broken_ir(self):
        """校验闸真的会拦住坏 IR（不是摆设）：把 validate 换成「永远报错」再编译。"""
        import os
        from crft.compiler import driver, optimize
        real = optimize.ir.validate
        optimize.ir.validate = lambda node: ["人为注入的坏形状"]
        os.environ["CRFT_IR_VALIDATE"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "mod_broken.py"
                path.write_text(self.SRC, encoding="utf-8")
                mc = driver.compile_module(path, "mod_broken")
        finally:
            optimize.ir.validate = real
            os.environ.pop("CRFT_IR_VALIDATE", None)
        reasons = [plan.reason for plan in mc.plans if not plan.supported]
        self.assertTrue(any("IR 校验失败" in r for r in reasons), reasons)


class IntFactTest(unittest.TestCase):
    # 整数事实落到 IR 上（类型化 IR 第一刀）+ len(局部名字) 进整数流。

    SRC = (
        "def acc(items, text):\n"
        "    total = 0\n"
        "    total = total + len(items)\n"
        "    total = total + len(text)\n"
        "    return total\n"
        "\n"
        "def acc_attr(obj):\n"
        "    total = 0\n"
        "    total = total + len(obj.items)\n"
        "    return total\n"
        "\n"
        "def shadow_len(items):\n"
        "    len = 7\n"
        "    total = 0\n"
        "    total = total + len(items)\n"
        "    return total\n"
    )

    def _compile(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_intfact.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_intfact")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc

    def test_intflow_accepts_len_of_name(self):
        from crft.compiler import intflow
        func = ast.parse("def f(items):\n    total = 0\n    total = total + len(items)\n    return total\n").body[0]
        names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        self.assertEqual(intflow.analyze_int_locals(func, names)["safe"], ["total"])

    def test_intflow_rejects_len_of_impure_argument(self):
        # len(f()) / len(obj.items) 不进整数流：C 值路径失败时会重算装箱版本
        from crft.compiler import intflow
        for source in (
            "def f(items):\n    total = 0\n    total = total + len(g(items))\n    return total\n",
            "def f(obj):\n    total = 0\n    total = total + len(obj.items)\n    return total\n",
        ):
            func = ast.parse(source).body[0]
            names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            self.assertEqual(intflow.analyze_int_locals(func, names)["safe"], [], source)

    def test_name_loads_carry_int_fact(self):
        mc = self._compile()
        gen = [g for g in mc.functions if g.func_name == "acc"][0]
        annotated = [
            node for node in ir.walk(ir.node("module", body=list(gen.body)))
            if node.kind == "name" and node.get("int_safe")
        ]
        self.assertTrue(annotated, "整数累加器的读节点应该带 int_safe 标注")
        self.assertEqual({node.get("id") for node in annotated}, {"total"})
        for node in annotated:
            self.assertEqual(node.get("ctx"), "load")

    def test_ir_stays_valid_with_int_facts(self):
        mc = self._compile()
        gen = [g for g in mc.functions if g.func_name == "acc"][0]
        self.assertEqual(ir.validate(ir.node("module", body=list(gen.body))), [])

    def test_codegen_uses_len_helper(self):
        import re
        mc = self._compile()
        self.assertIn("crft_len_ll", mc.c_source)
        match = re.search(r"static PyObject \*crft_fn_v_shadow_len\(.*?\n\}\n", mc.c_source, re.S)
        self.assertIsNotNone(match)
        self.assertNotIn("crft_len_ll", match.group(0), "遮蔽了 len 就不许走快路径")

    def test_explain_ir_reports_int_loads(self):
        from crft.cli import _ir_function_stats
        mc = self._compile()
        rows = _ir_function_stats(mc, "mod_intfact")
        acc = next(row for row in rows if row["function"] == "acc")
        self.assertGreater(acc["int_loads"], 0)
        attr = next(row for row in rows if row["function"] == "acc_attr")
        self.assertEqual(attr["int_loads"], 0, "len(属性) 不该进整数流")

class IntCompareConditionTest(unittest.TestCase):
    # 条件上下文里的整数比较：tag 为真时直接比 C 的 long long（不建 PyLong）

    SRC = (
        "def fast_case(items):\n"
        "    n = len(items)\n"
        "    i = 0\n"
        "    total = 0\n"
        "    while i < n:\n"
        "        total = total + i\n"
        "        i = i + 1\n"
        "    return total\n"
        "\n"
        "def slow_case(n):\n"
        "    i = 0\n"
        "    total = 0\n"
        "    while i < n:\n"
        "        total = total + i\n"
        "        i = i + 1\n"
        "    return total\n"
        "\n"
        "def bare_flag(items):\n"
        "    x = len(items)\n"
        "    y = 0\n"
        "    while y < x:\n"
        "        y = y + 1\n"
        "    if x:\n"
        "        return x\n"
        "    return 0\n"
    )

    def _bodies(self):
        import re
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_intcmp.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_intcmp")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        out = {}
        for name in ("fast_case", "slow_case", "bare_flag"):
            match = re.search(r"static PyObject \*crft_fn_v_" + name + r"\(.*?\n\}\n", mc.c_source, re.S)
            self.assertIsNotNone(match, name)
            out[name] = match.group(0)
        return out

    def test_int_compare_compares_c_values(self):
        body = self._bodies()["fast_case"]
        self.assertIn("(crft_iv_v_i < crft_iv_v_n)", body, "两个整数局部比较应该直接比 C 值")

    def test_param_bound_uses_guarded_compare(self):
        # 第 25 轮起形参会**带守卫地**进整数流：比较仍是"两个 tag 都在才比 C 值"，
        # 但通用比较必须留在 else 分支里（不是删掉）。
        body = self._bodies()["slow_case"]
        self.assertIn("(crft_iv_v_i < crft_iv_v_n)", body)
        self.assertIn("PyObject_RichCompareBool", body, "回退路径不能省")

    def test_bare_int_condition_uses_tag(self):
        body = self._bodies()["bare_flag"]
        self.assertIn("!= 0); } else {", body, "整数局部当条件时应该先看 tag")

class IntSourceTest(unittest.TestCase):
    # 整数来源扩展：ord() / abs() / min() / max()（都只收纯实参）

    SRC = (
        "def sum_ord(text):\n"
        "    t = 0\n"
        "    for ch in text:\n"
        "        t = t + ord(ch)\n"
        "    return t\n"
        "\n"
        "def abs_and_max(items):\n"
        "    n = len(items)\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        i = i + 1\n"
        "    m = abs(n)\n"
        "    k = max(n, 3)\n"
        "    return m + k + i\n"
        "\n"
        "def shadowed_ord(s):\n"
        "    def ord(x):\n"
        "        return 7\n"
        "    t = 0\n"
        "    t = t + ord(s)\n"
        "    return t\n"
    )

    def _bodies(self):
        import re
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_intsrc.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_intsrc")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        out = {"__source__": mc.c_source}
        for name in ("sum_ord", "abs_and_max", "shadowed_ord"):
            match = re.search(r"static PyObject \*crft_fn_v_" + name + r"\(.*?\n\}\n", mc.c_source, re.S)
            self.assertIsNotNone(match, name)
            out[name] = match.group(0)
        return out

    def test_ord_is_an_int_source(self):
        from crft.compiler import intflow
        func = ast.parse("def f(s):\n    t = 0\n    t = t + ord(s)\n    return t\n").body[0]
        names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        self.assertEqual(intflow.analyze_int_locals(func, names)["safe"], ["t"])

    def test_abs_and_minmax_need_int_arguments(self):
        from crft.compiler import intflow
        # 形参不是整数事实 -> abs(形参) 可能是 float，不许当整数
        func = ast.parse("def f(a):\n    t = 0\n    t = t + abs(a)\n    return t\n").body[0]
        names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        self.assertEqual(intflow.analyze_int_locals(func, names)["safe"], [])
        # 整数实参 + 字面量 -> 可以
        source = "def f(items):\n    n = len(items)\n    i = 0\n    while i < n:\n        i = i + 1\n    m = max(n, 3)\n    return m + i\n"
        func = ast.parse(source).body[0]
        names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        self.assertIn("m", intflow.analyze_int_locals(func, names)["safe"])

    def test_codegen_emits_ord_helper(self):
        bodies = self._bodies()
        self.assertIn("crft_ord_ll(", bodies["sum_ord"])

    def test_codegen_emits_abs_and_max(self):
        body = self._bodies()["abs_and_max"]
        self.assertIn("9223372036854775807LL - 1", body, "abs 要挡 LLONG_MIN")
        self.assertIn("?", body)

    def test_shadowed_ord_not_specialized(self):
        body = self._bodies()["shadowed_ord"]
        self.assertNotIn("crft_ord_ll(", body)

def _nested_site_isolation_source():
    return (
        "def plain(items):\n"
        "    n = len(items)\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        i = i + 1\n"
        "    return i\n"
        "\n"
        "def outer(items):\n"
        "    n = len(items)\n"
        "    def helper(x):\n"
        "        return x + 1\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        i = i + 1\n"
        "    return helper(i)\n"
    )


class NestedSiteIsolationTest(unittest.TestCase):
    # 模块里**别的函数**有内嵌 def，不该关掉本函数的整数优化（曾经整表传进去，全模块一起关）

    def test_other_functions_inner_def_does_not_disable_int_opt(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_sites.py"
            path.write_text(_nested_site_isolation_source(), encoding="utf-8")
            mc = driver.compile_module(path, "mod_sites")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        by_name = {gen.func_name: gen for gen in mc.functions}
        self.assertIn("i", by_name["plain"].int_safe, "没有内嵌 def 的函数应该保留整数优化")
        self.assertEqual(set(by_name["outer"].int_safe), set(), "自己体内有内嵌 def 就仍然不做整数优化")

class TypeFactTest(unittest.TestCase):
    # 类型事实（类型化 IR 的第一步：只产事实、不改发射路径）

    SRC = (
        "class Box:\n"
        "    def __init__(self, v):\n"
        "        self.v = v\n"
        "\n"
        "def facts(items, param):\n"
        "    count = 3\n"
        "    count = count + 1\n"
        "    text = \"a\"\n"
        "    text = text + \"b\"\n"
        "    box = Box(count)\n"
        "    alias = box\n"
        "    mixed = 1\n"
        "    mixed = \"text\"\n"
        "    for item in items:\n"
        "        loop_local = item\n"
        "    return count, text, box, alias, mixed, param, loop_local\n"
    )

    def _gen(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_tyfacts.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_tyfacts")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return [g for g in mc.functions if g.func_name == "facts"][0]

    def _facts(self):
        gen = self._gen()
        loads: dict = {}
        for node in ir.walk(ir.node("module", body=list(gen.body))):
            if node.kind == "name" and node.get("ty"):
                loads.setdefault(node.get("id"), set()).add(node.get("ty"))
        return gen, {name: next(iter(kinds)) for name, kinds in loads.items()}

    def test_int_and_str_accumulators_get_facts(self):
        gen, facts = self._facts()
        self.assertEqual(facts.get("count"), "int")
        self.assertEqual(facts.get("text"), "str")
        self.assertEqual(gen.type_stats.get("types"), len(facts))

    def test_known_class_and_alias_get_facts(self):
        _, facts = self._facts()
        self.assertEqual(facts.get("box"), "cls:Box")
        self.assertEqual(facts.get("alias"), "cls:Box", "`q = p` 要沿用类型")

    def test_conflicting_types_get_no_fact(self):
        _, facts = self._facts()
        self.assertNotIn("mixed", facts, "int 与 str 混用 -> 不确定")

    def test_dynamic_shapes_get_no_fact(self):
        _, facts = self._facts()
        for name in ("param", "loop_local", "items"):
            self.assertNotIn(name, facts, name + " 的类型不该被推断")

    def test_type_facts_survive_round_trip(self):
        gen = self._gen()
        root = ir.node("module", body=list(gen.body))
        text = ir.dump(root)
        again = ir.load(text)
        before = [node.get("ty") for node in ir.walk(root) if node.kind == "name"]
        after = [node.get("ty") for node in ir.walk(again) if node.kind == "name"]
        self.assertEqual(before, after)
        self.assertTrue(any(before), "探针模块应当有类型事实")

    def test_explain_ir_reports_types(self):
        from crft.cli import _ir_function_stats
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_tyfacts2.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_tyfacts2")
        rows = _ir_function_stats(mc, "mod_tyfacts2")
        row = next(item for item in rows if item["function"] == "facts")
        self.assertTrue(row["types"], "explain --ir 要能看见类型事实")

class TypeFactAssignShapesTest(unittest.TestCase):
    # 类型事实只认「单个名字的简单赋值」；其它写入形状必须被挡住，且**永不炸编译**

    SRC = (
        "def shapes(items, flag):\n"
        "    plain = 1\n"
        "    plain = plain + 1\n"
        "    annotated: int = 5\n"
        "    aug = 1\n"
        "    aug += 2\n"
        "    left, right = 1, 2\n"
        "    if (walrus := 3):\n"
        "        plain = plain + walrus\n"
        "    for item in items:\n"
        "        loop = item\n"
        "    with open(\"x\") as handle:\n"
        "        pass\n"
        "    del annotated\n"
        "    return plain, aug, left, right, loop, handle\n"
    )

    def test_dynamic_assign_shapes_compile_and_get_no_fact(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_shapes.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_shapes")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        gen = [g for g in mc.functions if g.func_name == "shapes"][0]
        facts = set()
        for node in ir.walk(ir.node("module", body=list(gen.body))):
            if node.kind == "name" and node.get("ty"):
                facts.add(node.get("id"))
        for name in ("annotated", "left", "right", "loop", "handle"):
            self.assertNotIn(name, facts, name + " 用了非常规写入形状，不该有类型事实")
        # `aug += 2` 是**被支持**的形状（`+` 的约束交给不动点），所以它照样有事实
        self.assertEqual(next(node.get("ty") for node in ir.walk(ir.node("module", body=list(gen.body)))
                             if node.kind == "name" and node.get("id") == "aug" and node.get("ty")), "int")


class StrFactAppendTest(unittest.TestCase):
    # 类型事实的**第一个消费者**：`s = s + t` / `s += t` 原地追加（旧 str_safe 规则覆盖 0%）

    SRC = (
        "def build(n, extra):\n"
        "    s = \"\"\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        s = s + \"-\"\n"
        "        i = i + 1\n"
        "    s += extra\n"
        "    return s\n"
        "\n"
        "def unbound_aug(flag, t):\n"
        "    if flag:\n"
        "        s = \"a\"\n"
        "    s += t\n"
        "    return s\n"
        "\n"
        "def unbound_assign(flag, t):\n"
        "    if flag:\n"
        "        s = \"a\"\n"
        "    s = s + t\n"
        "    return s\n"
    )

    def _module(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_strapp.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_strapp")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc

    def test_type_fact_enables_in_place_append(self):
        mc = self._module()
        # `s = s + "-"`（assign）与 `s += extra`（augassign）都该走原地追加
        self.assertGreaterEqual(mc.c_source.count("PyUnicode_Append("), 2)

    def test_unbound_self_concat_raises(self):
        # 类型事实只说「赋值产出 str」，**不**代表一定赋过值 —— 未绑定必须抛异常
        # （旧实现会在槽位为 NULL 时悄悄把右值当成结果，值错了）
        import re
        mc = self._module()
        for name in ("unbound_aug", "unbound_assign"):
            match = re.search(r"static PyObject \*crft_fn_v_" + name + r"\(.*?\n\}\n", mc.c_source, re.S)
            self.assertIsNotNone(match, name)
            self.assertIn("UnboundLocalError", match.group(0), name + " 未绑定时要报 UnboundLocalError")


class AttrTypeFactTest(unittest.TestCase):
    # 类属性类型事实：`self.child = Child()` -> `self.child.x` 走槽位快路径（带 Py_TYPE 守卫）

    SRC = (
        "class Leaf:\n"
        "    def __init__(self, v):\n"
        "        self.v = v\n"
        "\n"
        "class Holder:\n"
        "    def __init__(self):\n"
        "        self.child = Leaf(3)\n"
        "\n"
        "    def read(self, n):\n"
        "        total = 0\n"
        "        i = 0\n"
        "        while i < n:\n"
        "            total = total + self.child.v\n"
        "            i = i + 1\n"
        "        return total\n"
        "\n"
        "class Mixed:\n"
        "    def __init__(self, payload):\n"
        "        self.item = payload\n"
        "\n"
        "    def read(self, n):\n"
        "        return self.item.v\n"
    )

    def _module(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_attrty.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_attrty")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc

    def _function_body(self, source, name):
        import re
        match = re.search(r"static PyObject \*crft_fn_v_" + name + r"\(.*?\n\}\n", source, re.S)
        self.assertIsNotNone(match, name)
        return match.group(0)

    def test_chain_read_uses_slot_fast_path(self):
        mc = self._module()
        # `Holder.read` 里 `self.child` 的类已知 -> `self.child.v` 带 `crft_type_v_Leaf` 守卫
        body = self._function_body(mc.c_source, "Holder_read")
        self.assertIn("crft_type_v_Leaf", body, "self.child.v 应该走槽位快路径")

    def test_conflicting_classes_get_no_fact(self):
        # 同一属性在类内被赋成**两个不同的类** -> 不给事实 -> 读的时候没有类型守卫
        from crft.compiler import driver
        source = (
            "class A:\n"
            "    def __init__(self):\n"
            "        self.v = 1\n"
            "\n"
            "class B:\n"
            "    def __init__(self):\n"
            "        self.v = 2\n"
            "\n"
            "class Holder:\n"
            "    def __init__(self, flag):\n"
            "        if flag:\n"
            "            self.c = A()\n"
            "        else:\n"
            "            self.c = B()\n"
            "\n"
            "    def read(self):\n"
            "        return self.c.v\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_attrty2.py"
            path.write_text(source, encoding="utf-8")
            mc = driver.compile_module(path, "mod_attrty2")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        body = self._function_body(mc.c_source, "Holder_read")
        self.assertNotIn("crft_type_v_A", body, "两个类冲突时不该有类型守卫")
        self.assertNotIn("crft_type_v_B", body)


class IrContractTest(unittest.TestCase):
    # IR 契约的第三层（取值域 / 单节点字段）+ 优化管线的两条不变量

    def test_non_node_in_targets_is_reported(self):
        bad = ir.node("assign", ir.node("const", value=1), targets=[(1, 2)])
        problems = ir.validate(ir.node("module", body=[bad]))
        self.assertTrue(any("targets" in item for item in problems), problems)

    def test_illegal_vocabulary_is_reported(self):
        cases = [
            ir.node("name", id="x", ctx="weird"),
            ir.node("name", id="x", binding="nope"),
            ir.node("name", id="x", ty="float"),
            ir.node("name", id="x", int_safe="yes"),
            ir.node("boolop", ir.node("name", id="a"), ir.node("name", id="b"), op="xor"),
            ir.node("compare", ir.node("name", id="a"), ir.node("name", id="b"), ops=[1]),
        ]
        for node in cases:
            problems = ir.validate(ir.node("module", body=[ir.node("expr_stmt", node)]))
            self.assertEqual(len(problems), 1, (node.kind, problems))

    def test_call_keywords_must_hold_nodes(self):
        bad = ir.node("call", ir.node("name", id="f"), keywords=[("k", "not-a-node")])
        problems = ir.validate(ir.node("module", body=[ir.node("expr_stmt", bad)]))
        self.assertTrue(any("keywords" in item for item in problems), problems)

    def test_optimize_pipeline_is_idempotent(self):
        # 管线跑第二遍不该再改 IR（否则说明某遍没到不动点 / 顺序有问题）
        import json as _json
        from crft.compiler import driver, optimize
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_idem.py"
            path.write_text(Path("tests/corpus/corpus_statements.py").read_text(encoding="utf-8"), encoding="utf-8")
            mc = driver.compile_module(path, "mod_idem")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        checked = 0
        for gen in mc.functions:
            body = list(getattr(gen, "body", ()) or ())
            if not body:
                continue
            first = ir.dump(ir.node("module", body=body), span=False)
            copy = ir.load(_json.loads(_json.dumps(first)))
            again = optimize.optimize_body(list(copy.data["body"]), gen)
            second = ir.dump(ir.node("module", body=list(again)), span=False)
            self.assertEqual(second, first, gen.func_name + " 的优化管线不是幂等的")
            checked += 1
        self.assertGreater(checked, 5, "语料里应该有足够多的函数")


class IntDivModTest(unittest.TestCase):
    # `//` 与 `%` 进整数流（旧的负结果 #161 已被推翻：现在实测 2.3~3.1×）

    SRC = (
        "def mod_acc(n):\n"
        "    total = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        total = total + i % 10\n"
        "        i = i + 1\n"
        "    return total\n"
        "\n"
        "def div_acc(n):\n"
        "    total = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        total = total + (i - 7) // 3\n"
        "        i = i + 1\n"
        "    return total\n"
        "\n"
        "def float_div(n):\n"
        "    total = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        total = total + i / 2\n"
        "        i = i + 1\n"
        "    return total\n"
    )

    def _module(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_div.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_div")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc

    def test_intflow_accepts_floordiv_and_mod(self):
        from crft.compiler import intflow
        for op in ("//", "%"):
            source = "def f(n):\n    total = 0\n    total = total " + op + " 3\n    return total\n"
            func = ast.parse(source).body[0]
            names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            self.assertEqual(intflow.analyze_int_locals(func, names)["safe"], ["total"], op)

    def test_intflow_rejects_true_division(self):
        # `/` 结果可能是 float -> 绝不能进整数流
        from crft.compiler import intflow
        func = ast.parse("def f(n):\n    total = 1\n    total = total / 2\n    return total\n").body[0]
        names = {n.id for n in ast.walk(func) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        self.assertEqual(intflow.analyze_int_locals(func, names)["safe"], [])

    def test_codegen_uses_floor_helpers(self):
        mc = self._module()
        has_mod = "crft_floor_mod(" in mc.c_source
        has_div = "crft_floor_div(" in mc.c_source
        self.assertTrue(has_mod, "`%` 应走 crft_floor_mod")
        self.assertTrue(has_div, "`//` 应走 crft_floor_div")
        # `/` 的函数不该进整数流（结果可能是 float）
        self.assertTrue("PyNumber_TrueDivide" in mc.c_source, "`/` 必须走真正的除法")


class AugAssignIntPathTest(unittest.TestCase):
    # 复合赋值的 C 值路径（`+=` / `-=` / `*=` / `//=` / `%=`）：不再"物化 + InPlace"

    SRC = (
        "def aug_loop(n):\n"
        "    total = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        total += i\n"
        "        total -= 1\n"
        "        i += 1\n"
        "    return total\n"
        "\n"
        "def aug_shift(n):\n"
        "    x = 4\n"
        "    x <<= n\n"
        "    return x\n"
    )

    def _module(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_aug.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_aug")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc

    def test_augassign_uses_c_value_path(self):
        mc = self._module()
        import re
        match = re.search(r"static PyObject \*crft_fn_v_aug_loop\(.*?\n\}\n", mc.c_source, re.S)
        self.assertIsNotNone(match)
        body = match.group(0)
        # C 值路径：`iv` 直接更新 + 清掉对象槽（不再先建 PyLong 再 InPlace）
        self.assertIn("Py_CLEAR(v_total)", body)
        self.assertIn("crft_iv_v_total", body)

    def test_augassign_falls_back_for_unchecked_ops(self):
        # `<<=` 不在支持集里 -> 仍然走原来的物化路径（不许静默算错）
        mc = self._module()
        self.assertIn("PyNumber_InPlaceLshift", mc.c_source)


class IntParamGuardTest(unittest.TestCase):
    # 整型参数（入口守卫）：只有"精确 int 且装得进 int64"才置 tag，否则退回装箱

    def _compile(self, source, name):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (name + ".py")
            path.write_text(source, encoding="utf-8")
            mc = driver.compile_module(path, name)
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc

    def test_param_gets_entry_guard(self):
        mc = self._compile(
            "def loop(n):\n"
            "    total = 0\n"
            "    i = 0\n"
            "    while i < n:\n"
            "        total += i\n"
            "        i += 1\n"
            "    return total\n",
            "mod_pguard")
        self.assertIn("（整数参数）", mc.c_source)
        self.assertIn("PyLong_CheckExact(v_n)", mc.c_source)
        # 溢出/非精确 int -> 清错误 + tag 保持 0（退回装箱，值仍然正确）
        self.assertIn("PyErr_Clear(); }", mc.c_source)

    def test_pure_param_arithmetic_gets_no_guard(self):
        # **锚点规则**：`def add(a, b): return a + b` 里两个参数互相证明 -> 不许发守卫
        # （否则调用方传 float/str 时每个读多一个 tag 分支，第 23 轮实测 1.60x -> 1.29x）
        mc = self._compile("def add(a, b):\n    return a + b\n", "mod_pguard2")
        self.assertNotIn("（整数参数）", mc.c_source)


class MethodFastPathTest(unittest.TestCase):
    # 方法调用的"守卫特判"：哪些真的有收益（第 22 / 28 轮 A/B 的结论）

    def test_dict_get_keeps_guarded_fast_path(self):
        # `d.get(k, 默认)` 有 `PyDict_GetItemWithError` 快路径（命中时不建绑定方法）
        from crft.compiler import driver
        source = (
            "def wf(text):\n"
            "    counts = {}\n"
            "    total = 0\n"
            "    for word in text.split():\n"
            "        total = total + counts.get(word, 0)\n"
            "    return total\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_dget.py"
            path.write_text(source, encoding="utf-8")
            mc = driver.compile_module(path, "mod_dget")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        self.assertIn("PyDict_GetItemWithError(", mc.c_source, "dict.get 的快路径不许退化")

    def test_list_append_keeps_guarded_fast_path(self):
        # `list.append(x)` 有 `PyList_CheckExact` + `PyList_Append` 快路径（命中时不建绑定方法）。
        # 第 28 轮本想"新加"它，实测只有 1.008× —— 一查才发现**早就有了**，
        # 那次 A/B 实际是在快路径的 else 分支里又套了一层。这条钉住它别被删掉。
        from crft.compiler import driver
        source = (
            "def build(n):\n"
            "    out = []\n"
            "    i = 0\n"
            "    while i < n:\n"
            "        out.append(i)\n"
            "        i = i + 1\n"
            "    return len(out)\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_apnd.py"
            path.write_text(source, encoding="utf-8")
            mc = driver.compile_module(path, "mod_apnd")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        self.assertIn("PyList_Append(", mc.c_source, "list.append 的快路径不许退化")


class ListStoreFastPathTest(unittest.TestCase):
    # `xs[i] = v`（精确 list + 精确 int）：第 29 轮 A/B 实测 1.079×

    def _compile(self, source):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_lstore.py"
            path.write_text(source, encoding="utf-8")
            return driver.compile_module(path, "mod_lstore")

    def test_list_store_has_guarded_fast_path(self):
        mc = self._compile("def f(xs, i, v):\n    xs[i] = v\n    return xs\n")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        self.assertIn("PyList_CheckExact(", mc.c_source)
        self.assertIn("PyList_SET_ITEM(", mc.c_source)
        # 越界必须自己抛 IndexError（不许静默写坏内存）
        self.assertIn("list assignment index out of range", mc.c_source)
        # 通用路径必须留着（子类 / 非 int 下标）
        self.assertIn("PyObject_SetItem(", mc.c_source)

    def test_list_store_keeps_slice_and_subclass_on_generic_path(self):
        mc = self._compile("def f(xs, v):\n    xs[0:1] = v\n    return xs\n")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        self.assertIn("PyObject_SetItem(", mc.c_source, "切片写入必须走通用路径")


class ListSliceFastPathTest(unittest.TestCase):
    # 常量切片 `xs[a:b]`：精确 list 走 `PyList_GetSlice`（第 30 轮 A/B 实测 2.17×）

    def _compile(self, source):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_slice.py"
            path.write_text(source, encoding="utf-8")
            return driver.compile_module(path, "mod_slice")

    def test_list_slice_uses_get_slice(self):
        mc = self._compile("def f(xs):\n    return xs[1:4]\n")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        self.assertIn("PyList_GetSlice(", mc.c_source)
        # 通用路径必须留着（子类 / 元组 / 带 step 的切片）
        self.assertIn("PyObject_GetItem(", mc.c_source)

    def test_negative_bounds_are_normalised(self):
        # `PyList_GetSlice` 不折算负数（会把 -3 钳成 0）—— 必须自己 `+= n` 再钳一次
        mc = self._compile("def f(xs):\n    return xs[-3:-1]\n")
        self.assertIn("crft_a += PyList_GET_SIZE(", mc.c_source)
        self.assertIn("crft_b += PyList_GET_SIZE(", mc.c_source)

    def test_step_slice_stays_generic(self):
        mc = self._compile("def f(xs):\n    return xs[::2]\n")
        self.assertNotIn("PyList_GetSlice(", mc.c_source, "带 step 的切片不许进快路径")
        self.assertIn("PyObject_GetItem(", mc.c_source)


class TupleSliceFastPathTest(unittest.TestCase):
    # 常量切片 `t[a:b]`：精确 tuple 走 `PyTuple_GetSlice`（第 31 轮 A/B 实测 4.78×）

    def _compile(self, source):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_tslice.py"
            path.write_text(source, encoding="utf-8")
            return driver.compile_module(path, "mod_tslice")

    def test_tuple_slice_uses_get_slice(self):
        mc = self._compile("def f(t):\n    return t[1:3]\n")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        self.assertIn("PyTuple_GetSlice(", mc.c_source)
        self.assertIn("PyObject_GetItem(", mc.c_source, "通用路径必须留着")

    def test_tuple_negative_bounds_normalised(self):
        mc = self._compile("def f(t):\n    return t[-2:]\n")
        self.assertIn("crft_a += PyTuple_GET_SIZE(", mc.c_source)


class PercentFormatFastPathTest(unittest.TestCase):
    # 字面量格式串的 `%`：编译期就换成 `PyUnicode_Format`（A/B 1.03×，运行时零分支）

    def _compile(self, source):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_pfmt.py"
            path.write_text(source, encoding="utf-8")
            return driver.compile_module(path, "mod_pfmt")

    def test_literal_format_uses_pyunicode_format(self):
        mc = self._compile("def f(a):\n    return \"x=%d\" % a\n")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        self.assertIn("PyUnicode_Format(", mc.c_source)
        self.assertNotIn("PyNumber_Remainder(", mc.c_source, "字面量格式串不该再走泛型取模")

    def test_dynamic_format_keeps_generic_path(self):
        # 格式串是变量时类型未知 —— 必须走 `PyNumber_Remainder`（不许假设是 str）
        mc = self._compile("def f(fmt, a):\n    return fmt % a\n")
        self.assertIn("PyNumber_Remainder(", mc.c_source)
        self.assertNotIn("PyUnicode_Format(", mc.c_source)

    def test_int_modulo_unaffected(self):
        mc = self._compile("def f(a, b):\n    return a % b\n")
        self.assertIn("PyNumber_Remainder(", mc.c_source)


class NoSpeculationRegressionTest(unittest.TestCase):
    """**别再给装箱算术加"守卫特判"** —— 这一类实测全是负收益（见负结果表）。

    第 22 轮：`PyNumber_Add` 套精确 int 特判 0.93×；第 34 轮：槽位属性取 C 值 0.94×。
    这两条的共同点是"给本来已经很快的装箱路径再加一层检查"。这里把它钉成测试，
    防止以后有人（或某个模型）重犯。
    """

    def _compile(self, source, name="mod_nospec"):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (name + ".py")
            path.write_text(source, encoding="utf-8")
            return driver.compile_module(path, name)

    def test_no_int_speculation_around_generic_add(self):
        # `def add(a, b): return a + b`：锚点规则保证参数不进整数流 -> 不许出现任何 int 特判
        mc = self._compile("def add(a, b):\n    return a + b\n", "mod_nospec1")
        self.assertIn("PyNumber_Add(", mc.c_source)
        self.assertNotIn("PyLong_CheckExact(", mc.c_source, "装箱加法不许包精确 int 特判（实测 0.93x）")

    def test_no_slot_attr_int_speculation(self):
        # `total = total + p.value`：p.value 不许做"取 C 值"的推测（实测 0.94x）
        source = (
            "class Point:\n"
            "    def __init__(self, value):\n"
            "        self.value = value\n"
            "\n"
            "\n"
            "def sum_values(p):\n"
            "    total = 0\n"
            "    i = 0\n"
            "    while i < 8:\n"
            "        total = total + p.value\n"
            "        i = i + 1\n"
            "    return total\n"
        )
        mc = self._compile(source, "mod_nospec2")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        # 上界是常量 -> 没有整数参数守卫；此时出现 `PyLong_AsLongLong` 就说明又加了属性推测
        self.assertNotIn("PyLong_AsLongLong(", mc.c_source, "槽位属性的整数推测是负收益（0.94x）")
        self.assertIn("PyNumber_Add(", mc.c_source)


class BitOpIntFlowTest(unittest.TestCase):
    # 位运算进整数流（第 37 轮，A/B 16.5×）：`& | ^ << >>` 对整数一定返回整数

    SRC = (
        "def bit_mix(n):\n"
        "    acc = 0\n"
        "    x = 1\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        x = (x << 1) & 65535\n"
        "        acc = acc + (x ^ i)\n"
        "        acc = acc + (x >> 2)\n"
        "        i = i + 1\n"
        "    return acc\n"
    )

    def _module(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_bit.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_bit")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc

    def test_bitops_stay_unboxed(self):
        mc = self._module()
        self.assertIn("crft_iv_v_acc", mc.c_source, "位运算累加器应该留在 C 值里")
        # 装箱回退路径必须**还在**（每个运算符恰好一处：就是 else 分支里的那一次）
        for op in ("Lshift", "And", "Xor", "Rshift"):
            self.assertEqual(mc.c_source.count("PyNumber_" + op + "("), 1, op + " 的装箱回退不该消失")

    def test_shift_overflow_falls_back(self):
        # `1 << 100` 必须能退回装箱路径（int64 装不下）—— 生成的 C 里要有溢出校验
        mc = self._module()
        self.assertIn("(unsigned long long)", mc.c_source, "左移要有无符号计算 + 反推校验")

    def test_intflow_rejects_shift_augassign(self):
        # `x <<= 1` 仍走物化路径（codegen 没给它 C 值路径）-> 不许进复合赋值白名单
        from crft.compiler import intflow
        self.assertNotIn(ast.BitAnd, intflow._INT_AUG_OPS)
        self.assertNotIn(ast.LShift, intflow._INT_AUG_OPS)


class ValueLevelIntFactTest(unittest.TestCase):
    # 值级整数事实（第 38 轮）：`a if c else b` / `int(x)` 恒等 / `~x`

    SRC = (
        "def ifexp_loop(n):\n"
        "    acc = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        acc = acc + (i if i & 1 else -i)\n"
        "        i = i + 1\n"
        "    return acc\n"
        "\n"
        "def int_identity(n):\n"
        "    acc = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        acc = acc + int(i) * 2\n"
        "        i = i + 1\n"
        "    return acc\n"
        "\n"
        "def invert_loop(n):\n"
        "    acc = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        acc = acc + (~i)\n"
        "        i = i + 1\n"
        "    return acc\n"
        "\n"
        "def float_branch(n, flag):\n"
        "    acc = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        acc = acc + (i if flag else 0.5)\n"
        "        i = i + 1\n"
        "    return acc\n"
    )

    def _module(self):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_vl.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_vl")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        return mc

    def _body(self, source, name):
        import re
        match = re.search(r"static PyObject \*crft_fn_v_" + name + r"\(.*?\n\}\n", source, re.S)
        self.assertIsNotNone(match, name)
        return match.group(0)

    def test_ifexp_and_invert_and_int_identity_stay_unboxed(self):
        mc = self._module()
        for name in ("ifexp_loop", "int_identity", "invert_loop"):
            body = self._body(mc.c_source, name)
            self.assertIn("crft_iv_v_acc", body, name + " 应该留在 C 值里")

    def test_float_branch_stays_boxed(self):
        # 一个分支是 float -> 整体不是整数表达式 -> 不许把 acc 当整数（会错值）
        mc = self._module()
        body = self._body(mc.c_source, "float_branch")
        self.assertNotIn("crft_iv_v_acc", body)

    def test_int_call_with_non_int_argument_is_rejected(self):
        from crft.compiler import intflow
        func = ast.parse("def f(s):\n    x = int(s)\n    return x\n").body[0]
        self.assertEqual(intflow.analyze_int_locals(func, {"s", "x"}, allow_params=False)["safe"], [])


class ListElementIntSpecTest(unittest.TestCase):
    # `xs[j]` 的整数推测（第 39 轮，A/B 1.16×；matrix_ops 1.22× -> 1.54×）

    def _compile(self, source, name="mod_elem"):
        from crft.compiler import driver
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (name + ".py")
            path.write_text(source, encoding="utf-8")
            return driver.compile_module(path, name)

    SRC = (
        "def total_of(n):\n"
        "    xs = []\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        xs.append(i * 2)\n"
        "        i = i + 1\n"
        "    total = 0\n"
        "    j = 0\n"
        "    while j < n:\n"
        "        total = total + xs[j]\n"
        "        j = j + 1\n"
        "    return total\n"
    )

    def test_element_read_is_speculated(self):
        mc = self._compile(self.SRC)
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        # 双守卫 + 取 C 值：说明 `xs[j]` 走了推测路径
        self.assertIn("PyList_GET_SIZE(", mc.c_source)
        self.assertIn("PyLong_CheckExact(crft_ev)", mc.c_source)
        self.assertIn("crft_iv_v_total", mc.c_source)

    def test_non_pure_receiver_is_not_speculated(self):
        # 接收者/下标不是纯名字时**不许**推测：否则退回装箱会重读一遍表达式（可能带副作用）
        source = (
            "def f(items, n):\n"
            "    total = 0\n"
            "    i = 0\n"
            "    while i < n:\n"
            "        total = total + items[0][i]\n"
            "        i = i + 1\n"
            "    return total\n"
        )
        mc = self._compile(source, "mod_elem2")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        self.assertNotIn("crft_ev", mc.c_source, "嵌套下标不该触发元素整数推测")


class GeneratorGateTest(unittest.TestCase):
    """生成器开关（第 40 轮）：默认行为不变；开关打开后也只是**诚实回退**，不产出半个生成器。"""

    SRC = (
        "def gen(n):\n"
        "    for i in range(n):\n"
        "        yield i * 2\n"
        "\n",
        "def use(n):\n"
        "    total = 0\n"
        "    for v in gen(n):\n"
        "        total = total + v\n"
        "    return total\n"
    ) if False else (
        "def gen(n):\n"
        "    for i in range(n):\n"
        "        yield i * 2\n"
        "\n"
        "def use(n):\n"
        "    total = 0\n"
        "    for v in gen(n):\n"
        "        total = total + v\n"
        "    return total\n"
    )

    def _compile(self, env_value):
        import os
        from crft.compiler import driver
        previous = os.environ.get("CRFT_GENERATORS")
        if env_value is None:
            os.environ.pop("CRFT_GENERATORS", None)
        else:
            os.environ["CRFT_GENERATORS"] = env_value
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "mod_gen.py"
                path.write_text(self.SRC, encoding="utf-8")
                return driver.compile_module(path, "mod_gen")
        finally:
            if previous is None:
                os.environ.pop("CRFT_GENERATORS", None)
            else:
                os.environ["CRFT_GENERATORS"] = previous

    def test_default_compiles_and_off_switch_falls_back(self):
        # 第 47 轮起**默认编译**生成器；`CRFT_GENERATORS=0` 是逃生门（行为回到旧版）
        mc_default = self._compile(None)
        self.assertIn("gen", mc_default.supported_names, "默认应当编译生成器")
        self.assertIn("use", mc_default.supported_names, "调用生成器的函数仍然可以 AOT")
        mc_off = self._compile("0")
        reasons = {plan.name: plan.reason for plan in mc_off.plans if not plan.supported}
        self.assertEqual(reasons.get("gen"), "生成器（yield）")

    def test_gate_on_compiles_loop_generator(self):
        # `for ... yield` 第 43 轮起能编译了（此前是诚实回退）
        mc = self._compile("1")
        self.assertIn("gen", mc.supported_names)

    def test_nested_def_in_generator_falls_back_honestly(self):
        # 嵌套 def 仍不支持 -> 必须诚实回退，绝不许产出半个生成器
        import os
        from crft.compiler import driver
        source = (
            "def gen(n):\n"
            "    def inner():\n"
            "        return n\n"
            "    yield inner()\n"
        )
        previous = os.environ.get("CRFT_GENERATORS")
        os.environ["CRFT_GENERATORS"] = "1"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "mod_gentry.py"
                path.write_text(source, encoding="utf-8")
                mc = driver.compile_module(path, "mod_gentry")
        finally:
            if previous is None:
                os.environ.pop("CRFT_GENERATORS", None)
            else:
                os.environ["CRFT_GENERATORS"] = previous
        reasons = {plan.name: plan.reason for plan in mc.plans if not plan.supported}
        self.assertIn("生成器（", reasons.get("gen", ""), reasons)


class GeneratorSmokeTest(unittest.TestCase):
    """生成器（第 41 轮）：`CRFT_GENERATORS=1` 下能编译并**与解释器逐项一致**。

    当前只支持最窄形状：无参数、无局部变量、函数体只有 `yield` / `pass`。
    """

    SRC = "def g():\n    yield 1\n    yield 2\n    yield\n"

    def _build(self):
        import os
        from crft.compiler import driver, loader
        previous = os.environ.get("CRFT_GENERATORS")
        os.environ["CRFT_GENERATORS"] = "1"
        try:
            work = Path(tempfile.mkdtemp())
            path = work / "mod_genx.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_genx")
            self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
            self.assertIn("g", mc.supported_names, "生成器应该被 AOT 化")
            pyd = driver.build_pyd(mc, work, fingerprint="genx")
            module = loader.load_compiled_module(pyd, mc.init_symbol)
        finally:
            if previous is None:
                os.environ.pop("CRFT_GENERATORS", None)
            else:
                os.environ["CRFT_GENERATORS"] = previous
        namespace = {}
        exec(compile(self.SRC, "<genx>", "exec"), namespace)
        return module, namespace

    def test_matches_interpreter(self):
        module, namespace = self._build()
        self.assertEqual(list(module.g()), list(namespace["g"]()))
        compiled = module.g()
        self.assertIs(iter(compiled), compiled, "生成器必须自己就是迭代器")
        self.assertEqual(next(compiled), 1)
        self.assertEqual(next(compiled), 2)
        self.assertIsNone(next(compiled))
        with self.assertRaises(StopIteration):
            next(compiled)
        with self.assertRaises(StopIteration):
            next(compiled)

    def test_repeated_use_does_not_grow_objects(self):
        import gc
        module, _ = self._build()
        for _ in range(200):
            list(module.g())
        gc.collect()
        before = len(gc.get_objects())
        for _ in range(5000):
            list(module.g())
        gc.collect()
        after = len(gc.get_objects())
        self.assertLessEqual(after - before, 50, "生成器对象疑似泄漏：%d -> %d" % (before, after))


class GeneratorShapesTest(unittest.TestCase):
    """生成器形状（第 42 轮）：参数 / 局部变量 / `while` 已支持；`for` 仍诚实回退。"""

    SRC = (
        "def gen_while(n):\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        yield i * 2\n"
        "        i = i + 1\n"
        "\n"
        "def gen_for(n):\n"
        "    for i in range(n):\n"
        "        yield i\n"
    )

    def _load(self):
        import os
        from crft.compiler import driver, loader
        previous = os.environ.get("CRFT_GENERATORS")
        os.environ["CRFT_GENERATORS"] = "1"
        try:
            work = Path(tempfile.mkdtemp())
            path = work / "mod_genshape.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_genshape")
            self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
            pyd = driver.build_pyd(mc, work, fingerprint="genshape")
            module = loader.load_compiled_module(pyd, mc.init_symbol)
        finally:
            if previous is None:
                os.environ.pop("CRFT_GENERATORS", None)
            else:
                os.environ["CRFT_GENERATORS"] = previous
        namespace = {}
        exec(compile(self.SRC, "<genshape>", "exec"), namespace)
        return mc, module, namespace

    def test_while_generator_matches_interpreter(self):
        mc, module, namespace = self._load()
        self.assertIn("gen_while", mc.supported_names, "带参数的 while 生成器应该 AOT 化")
        for n in (0, 1, 5):
            self.assertEqual(list(module.gen_while(n)), list(namespace["gen_while"](n)))

    def test_for_generator_compiles_and_matches(self):
        # 第 43 轮起 `for ... yield` 也能编译（生成器里禁用循环快路径 -> 通用迭代器循环）
        mc, module, namespace = self._load()
        self.assertIn("gen_for", mc.supported_names)
        for n in (0, 1, 4):
            self.assertEqual(list(module.gen_for(n)), list(namespace["gen_for"](n)))


class GeneratorLoopShapesTest(unittest.TestCase):
    """生成器 + 循环（第 43 轮）：`for` / `while` / `break` / 嵌套循环里的 `yield` 全部与解释器一致。

    修法是：**生成器里禁用循环快路径**（`range`/`enumerate`/`dict.items` 会复制循环体或用 C 的 `for`），
    统一走 `while (1)` + `PyIter_Next` 的通用迭代器路径 —— resume 落在体内后自然回到循环头。
    """

    SRC = (
        "def g_loop(n):\n"
        "    for i in range(n):\n"
        "        if i % 2:\n"
        "            yield i\n"
        "        yield i * 10\n"
        "\n"
        "def g_list(xs):\n"
        "    for x in xs:\n"
        "        yield x + 1\n"
        "\n"
        "def g_break(n):\n"
        "    i = 0\n"
        "    while True:\n"
        "        if i >= n:\n"
        "            break\n"
        "        yield i\n"
        "        i += 1\n"
        "\n"
        "def g_nested(n):\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        j = 0\n"
        "        while j < 2:\n"
        "            yield i * 10 + j\n"
        "            j += 1\n"
        "        i += 1\n"
    )

    def _load(self):
        import os
        from crft.compiler import driver, loader
        previous = os.environ.get("CRFT_GENERATORS")
        os.environ["CRFT_GENERATORS"] = "1"
        try:
            work = Path(tempfile.mkdtemp())
            path = work / "mod_genloop.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_genloop")
            self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
            pyd = driver.build_pyd(mc, work, fingerprint="genloop")
            module = loader.load_compiled_module(pyd, mc.init_symbol)
        finally:
            if previous is None:
                os.environ.pop("CRFT_GENERATORS", None)
            else:
                os.environ["CRFT_GENERATORS"] = previous
        namespace = {}
        exec(compile(self.SRC, "<genloop>", "exec"), namespace)
        return mc, module, namespace

    def test_loop_shapes_match_interpreter(self):
        mc, module, namespace = self._load()
        cases = [
            ("g_loop", (5,)), ("g_loop", (0,)), ("g_loop", (1,)),
            ("g_list", ([1, 2, 3],)), ("g_list", ((),)),
            ("g_break", (3,)), ("g_break", (0,)),
            ("g_nested", (3,)), ("g_nested", (0,)),
        ]
        for name, args in cases:
            self.assertIn(name, mc.supported_names, name + " 应该 AOT 化")
            self.assertEqual(list(getattr(module, name)(*args)), list(namespace[name](*args)), (name, args))


class GeneratorTryWithTest(unittest.TestCase):
    """生成器 + `try`/`with`（第 44 轮）：**不跨 `yield`** 的 try/with 现在能编译。

    关键修法：`crft_error:` 之后必须接 `emit_try_handlers()` 的 handler 分派 ——
    否则 `goto crft_error` 直接返回，异常会绕过 `except`（实测过）。
    跨 `yield` 的 try/with 仍然诚实回退。
    """

    SRC = (
        "class Ctx:\n"
        "    def __enter__(self):\n"
        "        return self\n"
        "    def __exit__(self, *exc):\n"
        "        return False\n"
        "\n"
        "def g_try(n):\n"
        "    for i in range(n):\n"
        "        try:\n"
        "            x = 10 // i\n"
        "        except ZeroDivisionError:\n"
        "            x = -1\n"
        "        yield x\n"
        "\n"
        "def g_with(n):\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        with Ctx():\n"
        "            pass\n"
        "        yield i\n"
        "        i += 1\n"
        "\n"
        "def g_yield_in_try():\n"
        "    try:\n"
        "        yield 1\n"
        "    except ValueError:\n"
        "        pass\n"
    )

    def _load(self):
        import os
        from crft.compiler import driver, loader
        previous = os.environ.get("CRFT_GENERATORS")
        os.environ["CRFT_GENERATORS"] = "1"
        try:
            work = Path(tempfile.mkdtemp())
            path = work / "mod_gentrywith.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_gentrywith")
            self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
            pyd = driver.build_pyd(mc, work, fingerprint="gentrywith")
            module = loader.load_compiled_module(pyd, mc.init_symbol)
        finally:
            if previous is None:
                os.environ.pop("CRFT_GENERATORS", None)
            else:
                os.environ["CRFT_GENERATORS"] = previous
        namespace = {}
        exec(compile(self.SRC, "<gentrywith>", "exec"), namespace)
        return mc, module, namespace

    def test_try_inside_generator_matches_interpreter(self):
        mc, module, namespace = self._load()
        self.assertIn("g_try", mc.supported_names)
        for n in (0, 1, 3, 5):
            self.assertEqual(list(module.g_try(n)), list(namespace["g_try"](n)))
        self.assertEqual(list(module.g_try(3)), [-1, 10, 5])

    def test_with_inside_generator_matches_interpreter(self):
        mc, module, namespace = self._load()
        self.assertIn("g_with", mc.supported_names)
        for n in (0, 2):
            self.assertEqual(list(module.g_with(n)), list(namespace["g_with"](n)))

    def test_yield_inside_try_now_compiles(self):
        # 第 46 轮起跨 `yield` 的 try 也能编译（try 帧栈搬进结构体 + 挂起点注入异常）
        mc, module, namespace = self._load()
        self.assertIn("g_yield_in_try", mc.supported_names)
        self.assertEqual(list(module.g_yield_in_try()), list(namespace["g_yield_in_try"]()))


class GeneratorMethodsTest(unittest.TestCase):
    """生成器协议方法（第 45 轮）：`close()` / `throw()` / `send()`。

    我们支持的子集里**没有代码能捕获挂起点抛进的异常**（跨 yield 的 try/with 一律回退），
    所以这三个方法的语义都退化成"结束生成器 + 清理槽位"，与 CPython 一致。
    """

    SRC = (
        "def gen(n):\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        yield i\n"
        "        i += 1\n"
    )

    def _load(self):
        import os
        from crft.compiler import driver, loader
        previous = os.environ.get("CRFT_GENERATORS")
        os.environ["CRFT_GENERATORS"] = "1"
        try:
            work = Path(tempfile.mkdtemp())
            path = work / "mod_genmeth.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_genmeth")
            self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
            pyd = driver.build_pyd(mc, work, fingerprint="genmeth")
            module = loader.load_compiled_module(pyd, mc.init_symbol)
        finally:
            if previous is None:
                os.environ.pop("CRFT_GENERATORS", None)
            else:
                os.environ["CRFT_GENERATORS"] = previous
        return module

    def test_close_semantics(self):
        module = self._load()
        gen = module.gen(5)
        self.assertEqual(next(gen), 0)
        self.assertIsNone(gen.close())
        self.assertIsNone(gen.close(), "close 必须幂等")
        with self.assertRaises(StopIteration):
            next(gen)

    def test_throw_forms(self):
        module = self._load()
        gen = module.gen(5)
        next(gen)
        with self.assertRaises(ValueError):
            gen.throw(ValueError("boom"))      # 实例形式
        with self.assertRaises(StopIteration):
            next(gen)
        gen2 = module.gen(3)
        with self.assertRaises(KeyError):
            gen2.throw(KeyError, "k")          # 类 + 值形式
        gen3 = module.gen(3)
        with self.assertRaises(ValueError):
            gen3.throw(ValueError)             # 只有类

    def test_send_semantics(self):
        module = self._load()
        gen = module.gen(3)
        self.assertEqual(gen.send(None), 0)
        self.assertEqual(gen.send(99), 1, "yield 只作语句 -> 送进来的值丢弃，但会继续")
        fresh = module.gen(3)
        with self.assertRaises(TypeError):
            fresh.send(5)


class GeneratorTryAcrossYieldTest(unittest.TestCase):
    """跨 `yield` 的 `try`（第 46 轮）：`finally` / `except` 都能正常工作。

    做法：挂起时把 try 帧栈（`crft_try_idx` / `try_types` / `try_nh`）搬进生成器结构体，恢复时搬回来；
    `close()` / `throw()` 在**挂起点注入异常**（`goto crft_error`）-> `finally` / `except` 按正常异常路径执行。
    `with` 跨 `yield` 目前仍诚实回退（`__exit__` 的注入路径有 use-after-free）。
    """

    SRC = (
        "LOG = []\n"
        "\n"
        "def g_finally(n):\n"
        "    try:\n"
        "        i = 0\n"
        "        while i < n:\n"
        "            yield i\n"
        "            i += 1\n"
        "    finally:\n"
        "        LOG.append(\"fin\")\n"
        "\n"
        "def g_exc(n):\n"
        "    for i in range(n):\n"
        "        try:\n"
        "            yield i\n"
        "        except ValueError:\n"
        "            yield -1\n"
        "\n"
        "class CM:\n"
        "    def __enter__(self):\n"
        "        return self\n"
        "    def __exit__(self, *exc):\n"
        "        return False\n"
        "\n"
        "def g_with(n):\n"
        "    while n > 0:\n"
        "        with CM():\n"
        "            yield n\n"
        "        n -= 1\n"
    )

    def _load(self):
        import os
        from crft.compiler import driver, loader
        previous = os.environ.get("CRFT_GENERATORS")
        os.environ["CRFT_GENERATORS"] = "1"
        try:
            work = Path(tempfile.mkdtemp())
            path = work / "mod_gentryx.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_gentryx")
            self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
            pyd = driver.build_pyd(mc, work, fingerprint="gentryx")
            module = loader.load_compiled_module(pyd, mc.init_symbol)
        finally:
            if previous is None:
                os.environ.pop("CRFT_GENERATORS", None)
            else:
                os.environ["CRFT_GENERATORS"] = previous
        namespace = {}
        exec(compile(self.SRC, "<gentryx>", "exec"), namespace)
        return mc, module, namespace

    def test_finally_runs_on_completion(self):
        mc, module, namespace = self._load()
        self.assertIn("g_finally", mc.supported_names)
        self.assertEqual(list(module.g_finally(3)), list(namespace["g_finally"](3)))
        self.assertEqual(module.LOG, ["fin"])

    def test_finally_runs_on_close(self):
        _, module, _ = self._load()
        module.LOG.clear()
        gen = module.g_finally(5)
        self.assertEqual(next(gen), 0)
        gen.close()
        self.assertEqual(module.LOG, ["fin"], "close() 必须执行 finally")
        self.assertIsNone(gen.close())

    def test_except_catches_injected_exception(self):
        mc, module, namespace = self._load()
        self.assertIn("g_exc", mc.supported_names)
        # 注入 ValueError -> 被 except 接住 -> 产出 -1
        gen = module.g_exc(3)
        self.assertEqual(next(gen), 0)
        self.assertEqual(gen.throw(ValueError("x")), -1, "except 应该接住注入的异常")
        src = namespace["g_exc"](3)
        next(src)
        self.assertEqual(src.throw(ValueError("x")), -1)

    def test_with_across_yield_compiles_and_closes(self):
        # 第 46 轮修好了：with 帧也跟着进结构体（此前恢复点会跳过 `int crft_ti = crft_try_n++`）
        mc, module, namespace = self._load()
        self.assertIn("g_with", mc.supported_names)
        self.assertEqual(list(module.g_with(2)), list(namespace["g_with"](2)))
        gen = module.g_with(3)
        next(gen)
        self.assertIsNone(gen.close(), "close 时 with 的 __exit__ 要跑（不炸）")


class GeneratorYieldFromTest(unittest.TestCase):
    """`yield from`（第 48 轮）：委托迭代 + `close()` 时关掉被委托对象。

    结构与 `for` 循环同源：迭代器放结构体槽位，挂起点落在 `while (1)` 体内，
    恢复后自然回到循环头接着取下一项。
    """

    SRC = (
        "LOG = []\n"
        "\n"
        "def inner(n):\n"
        "    try:\n"
        "        i = 0\n"
        "        while i < n:\n"
        "            yield i * 10\n"
        "            i += 1\n"
        "    finally:\n"
        "        LOG.append(\"inner-finally\")\n"
        "\n"
        "def outer(n):\n"
        "    yield \"start\"\n"
        "    yield from inner(n)\n"
        "    yield from [100, 200]\n"
        "    yield \"end\"\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_yf.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_yf")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_yf")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        namespace = {}
        exec(compile(self.SRC, "<mod_yf>", "exec"), namespace)
        return mc, module, namespace

    def test_yield_from_matches_interpreter(self):
        mc, module, namespace = self._load()
        self.assertIn("outer", mc.supported_names, "`yield from` 应该能编译")
        for n in (0, 1, 3):
            self.assertEqual(list(module.outer(n)), list(namespace["outer"](n)))
        self.assertEqual(list(module.outer(1)), ["start", 0, 100, 200, "end"])

    def test_close_closes_delegated_iterator(self):
        _, module, _ = self._load()
        module.LOG.clear()
        gen = module.outer(5)
        self.assertEqual(next(gen), "start")
        self.assertEqual(next(gen), 0, "现在挂起在 `yield from` 内部")
        gen.close()
        self.assertEqual(module.LOG, ["inner-finally"], "close 必须把被委托的生成器也关掉")


class GeneratorReturnTest(unittest.TestCase):
    """生成器里的 `return x`（第 49 轮）：等价于 `raise StopIteration(x)`。

    实现：值存 `gen->retval`，抛内部哨兵异常走正常分派（`finally`/`with` 照常执行），
    出口把哨兵翻译成"正常结束"，再由 `_next` 翻成 `StopIteration(value)`。
    """

    SRC = (
        "LOG = []\n"
        "\n"
        "def g(n):\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        yield i\n"
        "        i += 1\n"
        "    return i * 100\n"
        "\n"
        "def g_finally(n):\n"
        "    try:\n"
        "        yield n\n"
        "        return \"done\"\n"
        "    finally:\n"
        "        LOG.append((\"fin\", n))\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_genret.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_genret")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_genret")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        namespace = {}
        exec(compile(self.SRC, "<mod_genret>", "exec"), namespace)
        return mc, module, namespace

    @staticmethod
    def _drive(fn, n):
        gen = fn(n)
        out = []
        while True:
            try:
                out.append(next(gen))
            except StopIteration as exc:
                return out, exc.value

    def test_return_value_becomes_stopiteration_value(self):
        mc, module, namespace = self._load()
        self.assertIn("g", mc.supported_names)
        for n in (0, 2, 4):
            self.assertEqual(self._drive(module.g, n), self._drive(namespace["g"], n))
        self.assertEqual(self._drive(module.g, 3), ([0, 1, 2], 300))

    def test_return_runs_finally_first(self):
        _, module, _ = self._load()
        module.LOG.clear()
        self.assertEqual(self._drive(module.g_finally, 7), ([7], "done"))
        self.assertEqual(module.LOG, [("fin", 7)], "return 之前必须跑 finally")


class AsyncCoroutineTest(unittest.TestCase):
    """`async def`（无 `await`）编成协程对象（第 50 轮，`CRFT_ASYNC=1`）。

    协程协议就是"一次性生成器"：`send(None)` 跑到底再 `StopIteration(result)`；
    `await x` 查的是 `tp_as_async->am_await`（不是 `tp_methods` 里的 `__await__`），
    所以 C 类型必须显式给 `Py_am_await` 槽位。
    """

    SRC = (
        "def helper(x):\n"
        "    return x * 2\n"
        "\n"
        "async def main(n):\n"
        "    total = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        total += helper(i)\n"
        "        i += 1\n"
        "    return total\n"
        "\n"
        "async def await_in_expr():\n"
        "    return 1 + await sleep(0)\n"
    )

    def _load(self):
        import os
        from crft.compiler import driver, loader
        previous = os.environ.get("CRFT_ASYNC")
        os.environ["CRFT_ASYNC"] = "1"
        try:
            work = Path(tempfile.mkdtemp())
            path = work / "mod_asyncx.py"
            path.write_text(self.SRC, encoding="utf-8")
            mc = driver.compile_module(path, "mod_asyncx")
            self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
            pyd = driver.build_pyd(mc, work, fingerprint="mod_asyncx")
            module = loader.load_compiled_module(pyd, mc.init_symbol)
        finally:
            if previous is None:
                os.environ.pop("CRFT_ASYNC", None)
            else:
                os.environ["CRFT_ASYNC"] = previous
        return mc, module

    def test_asyncio_run_and_send(self):
        import asyncio
        mc, module = self._load()
        self.assertIn("main", mc.supported_names, "无 await 的 async def 应该能编译")
        self.assertEqual(asyncio.run(module.main(5)), 2 * sum(range(5)))
        # 直接按协程协议驱动
        coro = module.main(3)
        with self.assertRaises(StopIteration) as caught:
            coro.send(None)
        self.assertEqual(caught.exception.value, 2 * sum(range(3)))

    def test_await_inside_host_coroutine(self):
        import asyncio
        _, module = self._load()

        async def host():
            return await module.main(4)

        self.assertEqual(asyncio.run(host()), 2 * sum(range(4)))

    def test_await_inside_expression_falls_back(self):
        # `await` 在"整句"位置（`await f()` / `x = await f()` / `return await f()`）已支持（第 52 轮）；
        # 嵌在表达式里（`1 + await f()`）需要"表达式内部挂起"，仍诚实回退。
        mc, _ = self._load()
        reasons = {plan.name: plan.reason for plan in mc.plans if not plan.supported}
        self.assertIn("await_in_expr", reasons, reasons)


class AsyncMethodTest(unittest.TestCase):
    """协程**方法**（第 51 轮）：`class` 里没有 `await` 的 `async def` 也能编译。

    方法工厂就是普通 `METH_VARARGS` 方法 —— `self` 是第一个位置参数（本来就是 AST 里的普通参数），
    调用时返回协程对象；`asyncio.run` / `await` / `gather` / `ensure_future` 全部正常。
    """

    SRC = (
        "class Box:\n"
        "    def __init__(self, v):\n"
        "        self.v = v\n"
        "\n"
        "    async def get(self):\n"
        "        return self.v\n"
        "\n"
        "    async def add(self, x):\n"
        "        self.v += x\n"
        "        return self.v\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_acorom.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_acorom")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_acorom")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        return mc, module

    def test_coroutine_method_runs(self):
        import asyncio
        mc, module = self._load()
        self.assertIn("add", mc.supported_names)
        box = module.Box(10)
        self.assertEqual(asyncio.run(box.get()), 10)
        self.assertEqual(asyncio.run(box.add(5)), 15)
        self.assertEqual(box.v, 15)

    def test_asyncio_interop(self):
        import asyncio
        import inspect
        _, module = self._load()
        box = module.Box(1)
        coro = box.get()
        self.assertTrue(asyncio.iscoroutine(coro), "asyncio 要认它是协程")
        self.assertTrue(inspect.isawaitable(coro))

        async def main():
            values = await asyncio.gather(box.get(), box.add(2))
            fut = asyncio.ensure_future(box.get())
            return values, await fut

        values, last = asyncio.run(main())
        self.assertEqual(values, [1, 3])
        self.assertEqual(last, 3)


class AsyncAwaitTest(unittest.TestCase):
    """`await`（第 52 轮）：支持"整句 await"的三种形态。

    - `await f(...)`（结果丢弃）；
    - `x = await f(...)`；
    - `return await f(...)`。

    实现：`await x` == 驱动 `x.__await__()` 的迭代器；用 `PyIter_Send` 而不是 `PyIter_Next`，
    这样能拿到 `StopIteration.value`（= await 的值），也能把驱动方 `send(v)` 的值喂回去。
    """

    SRC = (
        "async def leaf(x):\n"
        "    return x + 1\n"
        "\n"
        "async def mid(n):\n"
        "    total = 0\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        v = await leaf(i)\n"
        "        total += v\n"
        "        i += 1\n"
        "    return total\n"
        "\n"
        "async def tail(x):\n"
        "    return await leaf(x)\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_await.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_await")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_await")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        namespace = {}
        exec(compile(self.SRC, "<mod_await>", "exec"), namespace)
        return mc, module, namespace

    def test_await_loop_matches_interpreter(self):
        import asyncio
        mc, module, namespace = self._load()
        self.assertIn("mid", mc.supported_names, "整句 await 应该能编译")
        for n in (0, 1, 4):
            self.assertEqual(asyncio.run(module.mid(n)), asyncio.run(namespace["mid"](n)))
        self.assertEqual(asyncio.run(module.mid(4)), 1 + 2 + 3 + 4)

    def test_return_await(self):
        import asyncio
        mc, module, namespace = self._load()
        self.assertIn("tail", mc.supported_names)
        self.assertEqual(asyncio.run(module.tail(7)), 8)
        self.assertEqual(asyncio.run(module.tail(7)), asyncio.run(namespace["tail"](7)))


class AsyncForTest(unittest.TestCase):
    """`async for`（第 53 轮）：`aiter.__aiter__()` + 循环里 `await __anext__()`。

    结构是两层循环：外层取下一项并跑循环体，内层是 `await` 的驱动循环（`emit_await_c`）。
    `StopAsyncIteration` 结束外层循环；其它异常照常往外抛。`else` 分支暂不支持（诚实回退）。
    """

    SRC = (
        "class ARange:\n"
        "    def __init__(self, n):\n"
        "        self.n = n\n"
        "    def __aiter__(self):\n"
        "        return ARangeIter(self.n)\n"
        "\n"
        "class ARangeIter:\n"
        "    def __init__(self, n):\n"
        "        self.i = 0\n"
        "        self.n = n\n"
        "    def __aiter__(self):\n"
        "        return self\n"
        "    async def __anext__(self):\n"
        "        if self.i >= self.n:\n"
        "            raise StopAsyncIteration\n"
        "        v = self.i\n"
        "        self.i += 1\n"
        "        return v\n"
        "\n"
        "async def collect(aiter):\n"
        "    total = 0\n"
        "    async for v in aiter:\n"
        "        total += v\n"
        "    return total\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_afor.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_afor")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_afor")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        namespace = {}
        exec(compile(self.SRC, "<mod_afor>", "exec"), namespace)
        return mc, module, namespace

    def test_async_for_matches_interpreter(self):
        import asyncio
        mc, module, namespace = self._load()
        self.assertIn("collect", mc.supported_names, "async for 应该能编译")
        for n in (0, 1, 5):
            self.assertEqual(asyncio.run(module.collect(module.ARange(n))), n * (n - 1) // 2)
            self.assertEqual(asyncio.run(module.collect(module.ARange(n))),
                             asyncio.run(namespace["collect"](namespace["ARange"](n))))


class AsyncAwaitExpressionTest(unittest.TestCase):
    """表达式里的 `await`（第 55 轮）：AST 上**提升**成"整句 await"。

    ```python
    1 + await f()   ->   _crft_aw0 = await f();  1 + _crft_aw0
    ```

    求值顺序被保住；短路/条件表达式（`a and await f()`）与 `while` 条件里的 `await` 会**拒绝**
    （提升会改变求值时机）-> 诚实回退。
    """

    SRC = (
        "async def leaf(x):\n"
        "    return x + 1\n"
        "\n"
        "async def add_two(a, b):\n"
        "    return await leaf(a) + await leaf(b)\n"
        "\n"
        "async def with_const(n):\n"
        "    return 1 + await leaf(n)\n"
        "\n"
        "async def in_call(n):\n"
        "    return max(await leaf(n), 100)\n"
        "\n"
        "async def short_circuit(n):\n"
        "    return n and await leaf(n)\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_awhoist.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_awhoist")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_awhoist")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        namespace = {}
        exec(compile(self.SRC, "<mod_awhoist>", "exec"), namespace)
        return mc, module, namespace

    def test_expression_await_matches_interpreter(self):
        import asyncio
        mc, module, namespace = self._load()
        cases = [("add_two", (1, 2)), ("with_const", (5,)), ("in_call", (3,)), ("in_call", (200,))]
        for name, args in cases:
            self.assertIn(name, mc.supported_names, name + " 应该能编译（await 提升）")
            self.assertEqual(asyncio.run(getattr(module, name)(*args)),
                             asyncio.run(namespace[name](*args)), (name, args))
        self.assertEqual(asyncio.run(module.with_const(5)), 7)

    def test_short_circuit_await_falls_back(self):
        mc, _, _ = self._load()
        reasons = {plan.name: plan.reason for plan in mc.plans if not plan.supported}
        self.assertIn("short_circuit", reasons, reasons)


class AsyncWhileAwaitTest(unittest.TestCase):
    """`while <含 await 的条件>`（第 56 轮）：改写成 `while True:` + 每轮重新求值。

    ```python
    while await f() < n:      ->   while True:
                                       _crft_wc0 = await f() < n
                                       if not _crft_wc0: break
                                       <body>
    ```
    """

    SRC = (
        "async def nxt(i):\n"
        "    return i\n"
        "\n"
        "async def drain(n):\n"
        "    total = 0\n"
        "    i = 0\n"
        "    while await nxt(i) < n:\n"
        "        total += i\n"
        "        i += 1\n"
        "    return total\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_whileaw.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_whileaw")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_whileaw")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        namespace = {}
        exec(compile(self.SRC, "<mod_whileaw>", "exec"), namespace)
        return mc, module, namespace

    def test_while_condition_await_matches_interpreter(self):
        import asyncio
        mc, module, namespace = self._load()
        self.assertIn("drain", mc.supported_names, "while 条件里的 await 应该能编译")
        for n in (0, 1, 5):
            self.assertEqual(asyncio.run(module.drain(n)), asyncio.run(namespace["drain"](n)))
        self.assertEqual(asyncio.run(module.drain(5)), 0 + 1 + 2 + 3 + 4)


class AsyncWithTest(unittest.TestCase):
    """`async with`（第 57 轮）：**降级**成等价的 try/except + 正常路径 await。

    为什么要降级：`__aexit__` 要 `await`，而异常路径走的是错误分派（`crft_error:` 里的 switch）——
    在分派块里挂起会 `goto` 进 switch 内部（`crft_ti` 等未初始化）。所以改成
    "**异常先只记下来，退出在正常路径上 await**"。
    """

    SRC = (
        "class CM:\n"
        "    def __init__(self, log, tag, suppress=False):\n"
        "        self.log = log\n"
        "        self.tag = tag\n"
        "        self.suppress = suppress\n"
        "    async def __aenter__(self):\n"
        "        self.log.append(\"enter:\" + self.tag)\n"
        "        return self.tag\n"
        "    async def __aexit__(self, et, ev, tb):\n"
        "        self.log.append(\"exit:\" + self.tag)\n"
        "        return self.suppress\n"
        "\n"
        "async def use(log, tag):\n"
        "    async with CM(log, tag) as v:\n"
        "        log.append(\"body:\" + v)\n"
        "    return v\n"
        "\n"
        "async def with_error(log):\n"
        "    try:\n"
        "        async with CM(log, \"x\") as v:\n"
        "            raise ValueError(\"boom\")\n"
        "    except ValueError:\n"
        "        log.append(\"caught\")\n"
        "    return \"ok\"\n"
        "\n"
        "async def suppressed(log, tag):\n"
        "    async with CM(log, tag, True):\n"
        "        raise ValueError(\"boom\")\n"
        "    log.append(\"after\")\n"
        "    return \"suppressed\"\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_awith.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_awith")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_awith")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        namespace = {}
        exec(compile(self.SRC, "<mod_awith>", "exec"), namespace)
        return mc, module, namespace

    def test_async_with_matches_interpreter(self):
        import asyncio
        mc, module, namespace = self._load()
        cases = [("use", ("t1",)), ("with_error", ()), ("suppressed", ("s",))]
        for name, args in cases:
            self.assertIn(name, mc.supported_names, name + " 应该能编译")
            got_log, want_log = [], []
            got = asyncio.run(getattr(module, name)(got_log, *args))
            want = asyncio.run(namespace[name](want_log, *args))
            self.assertEqual((got, got_log), (want, want_log), name)

    def test_enter_body_exit_ordering(self):
        import asyncio
        _, module, _ = self._load()
        log = []
        asyncio.run(module.use(log, "t"))
        self.assertEqual(log, ["enter:t", "body:t", "exit:t"])
        log2 = []
        asyncio.run(module.suppressed(log2, "s"))
        self.assertEqual(log2, ["enter:s", "exit:s", "after"], "__aexit__ 返回真 -> 异常被抑制")


class AsyncGeneratorTest(unittest.TestCase):
    """async 生成器（第 58 轮）：`async def` + `yield`。

    协议：`__aiter__` 返回自己；`__anext__` 返回**可 await 的"下一项"**
    （我们直接返回自己 —— 它是迭代器且有 `am_await`，靠 `anext` 标志在结束时抛 `StopAsyncIteration`）；
    `athrow` / `aclose` 复用生成器的 `throw` / `close`。
    """

    SRC = (
        "async def counter(n):\n"
        "    i = 0\n"
        "    while i < n:\n"
        "        yield i\n"
        "        i += 1\n"
        "\n"
        "async def collect(n):\n"
        "    total = 0\n"
        "    async for v in counter(n):\n"
        "        total += v\n"
        "    return total\n"
    )

    def _load(self):
        from crft.compiler import driver, loader
        work = Path(tempfile.mkdtemp())
        path = work / "mod_agen.py"
        path.write_text(self.SRC, encoding="utf-8")
        mc = driver.compile_module(path, "mod_agen")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        pyd = driver.build_pyd(mc, work, fingerprint="mod_agen")
        module = loader.load_compiled_module(pyd, mc.init_symbol)
        namespace = {}
        exec(compile(self.SRC, "<mod_agen>", "exec"), namespace)
        return mc, module, namespace

    def test_async_generator_matches_interpreter(self):
        import asyncio
        mc, module, namespace = self._load()
        self.assertIn("counter", mc.supported_names, "async 生成器应该能编译")
        self.assertIn("collect", mc.supported_names)
        for n in (0, 1, 4):
            self.assertEqual(asyncio.run(module.collect(n)), asyncio.run(namespace["collect"](n)))
        self.assertEqual(asyncio.run(module.collect(4)), 0 + 1 + 2 + 3)

    def test_manual_anext_and_stop_async(self):
        import asyncio
        _, module, _ = self._load()

        async def manual():
            agen = module.counter(3)
            out = []
            try:
                while True:
                    out.append(await agen.__anext__())
            except StopAsyncIteration:
                pass
            return out

        self.assertEqual(asyncio.run(manual()), [0, 1, 2])

class SemanticsPreservedTest(unittest.TestCase):

    SRC = (
        "def short_circuit():\n"
        "    log = []\n"
        "    def boom():\n"
        "        log.append(1)\n"
        "        raise AssertionError('should not run')\n"
        "    v = 0 and boom()\n"
        "    w = 1 or boom()\n"
        "    return (v, w, log)\n"
        "\n"
        "def while_false(x):\n"
        "    seen = []\n"
        "    while 0:\n"
        "        seen.append('body')\n"
        "    else:\n"
        "        seen.append('else')\n"
        "    return seen\n"
        "\n"
        "def asserts(x):\n"
        "    assert True\n"
        "    return x\n"
    )

    def _compare(self, name, args=()):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_fold.py"
            path.write_text(self.SRC, encoding="utf-8")
            result = diff.compare_function(path, name, args)
        self.assertTrue(result["match"], result)
        return result

    def test_short_circuit_semantics(self):
        result = self._compare("short_circuit")
        self.assertIn("(0, 1, [])", result["irvm"]["value"])

    def test_while_false_semantics(self):
        result = self._compare("while_false", (0,))
        self.assertIn("else", result["irvm"]["value"])

    def test_assert_true_semantics(self):
        self._compare("asserts", (7,))


class FoldDifferentialTest(unittest.TestCase):
    """**折叠的差分护栏**：源码 vs IR-VM，跨运算符矩阵。

    为什么需要：折叠是"构建期替运行期算"——一旦算错，产物静默给出别的值。
    golden 差分（源码 vs IR 解释执行）正好是不依赖 MSVC 的那道网。
    """

    EXPRS = (
        "x and 0", "x or 1", "0 and x", "1 or x", "1 and x", "\"\" or x",
        "x and \"\"", "x or 0", "not x", "not 0", "not 1",
        "1 < 2", "1 < x", "x < 2 < 3", "x == 0",
        "x * -1", "-x", "~x", "2 ** 3", "1 << 2", "7 // 2", "7 % 3", "-7 // 2",
        "x if 1 else 0", "x if 0 else 9",
        "1.5 + 2", "0.1 + 0.2", "1 / 3", "x * 0.5",
        "True and x", "False or x", "x if x else 0",
    )

    def test_fold_matrix_matches_source(self):
        lines = []
        names = []
        for index, expr in enumerate(self.EXPRS):
            name = "f" + str(index)
            names.append((name, expr))
            lines.append("def " + name + "(x):")
            lines.append("    return " + expr)
        source = chr(10).join(lines) + chr(10)
        values = (0, 1, "", [0], 2, -3)
        failures = []
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_fold_matrix.py"
            path.write_text(source, encoding="utf-8")
            for name, expr in names:
                for value in values:
                    result = diff.compare_function(path, name, (value,))
                    if not result["match"]:
                        failures.append((expr, value, result))
        self.assertEqual(failures, [], chr(10).join(repr(f) for f in failures[:5]))

if __name__ == "__main__":
    unittest.main()
