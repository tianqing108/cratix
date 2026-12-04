"""AOT 测试 ✅ —— 在**独立子进程**里跑 ✅。

理由 ✅：同一进程里连续加载多个 AOT 模块会破坏解释器状态 ✅
（3.14 的自适应字节码缓存 ✅ —— "Executing a cache" ✅）。
产品路径不受影响 ✅（一个应用只加载自己的模块 ✅）。
"""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "tests" / "aot_worker.py"


def run_worker(op: str) -> dict:
    """在独立子进程里跑一个 AOT 操作 ✅ —— 返回结果 JSON ✅。"""
    out_dir = ROOT / "build" / ("aot_" + op)
    proc = subprocess.run(
        [sys.executable, str(WORKER), op, str(out_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    if proc.returncode != 0 and not proc.stdout.strip():
        raise AssertionError("AOT 子进程失败：" + proc.stderr[-1500:])
    try:
        data = json.loads(proc.stdout.strip().splitlines()[-1])
    except Exception as exc:  # noqa: BLE001
        raise AssertionError("AOT 子进程输出异常：" + proc.stdout[-800:] + proc.stderr[-800:]) from exc
    if not data.get("ok"):
        raise AssertionError("AOT 子进程报错：" + str(data.get("error")))
    return data

class FunctionFallbackTest(unittest.TestCase):
    def test_01_unsupported_functions_are_embedded(self):
        data = run_worker("fallback")
        # **第 59 轮更新**：闭包 / `global` / **生成器**现在都能 AOT 了，语料里只剩
        # `nested_async`（函数里嵌套 `async def`）仍然回退 ✅ —— 而这正是这条用例要守的东西：
        # "不支持的东西必须显式回退，而不是静默编错"。
        self.assertEqual(data["fallback"], ["nested_async"])
        # **顶层回退 def 现在在源码位置执行** ✅（IR `fallback_def` ✅）——
        # 不再进“模块体之后统一 exec”的表 ✅（那是模块体里调用回退函数 NameError 的根因 ✅）。
        self.assertEqual(data["embedded"], [])

    def test_02_try_except_is_supported(self):
        data = run_worker("try")
        self.assertIn("safe_div", data["supported"])
        self.assertEqual(data["div"], 2.0)
        self.assertIsNone(data["div_zero"])
        self.assertIsNone(data["div2_zero"])
        self.assertEqual(data["div2_type"], "type")
        self.assertEqual(data["nested"], "inner")

    def test_04_with_statement_is_supported(self):
        data = run_worker("with")
        self.assertEqual(data["fallback"], [], "with 语料不应回退")
        for name in (
            "simple", "nested_exit_order", "suppress_exc", "propagate_exc",
            "return_inside", "break_inside_with", "continue_inside_with",
            "with_in_try", "try_in_with", "loop_else_break",
            "loop_else_no_break", "while_else_break", "while_else_no_break",
            "pure_with_suppress", "pure_with_propagate", "pure_with", "pure_nested",
        ):
            self.assertIn(name, data["supported"], name + " 应当被 AOT 化")

    def test_05_with_semantics_match_cpython(self):
        data = run_worker("with")
        # 进入 / 退出顺序 ✅
        self.assertEqual(data["simple"], "enter:a|body:a|exit:a")
        self.assertEqual(data["nested"], "enter:a|enter:b|body:ab|exit:b|exit:a")
        # 异常被抑制 ✅ -> 继续执行 ✅
        self.assertEqual(data["suppress"], "enter:a|before|exit:a:ValueError|after")
        # 异常不被抑制 ✅ -> 向外传播 ✅
        self.assertEqual(data["propagate"], "enter:a|exit:a:KeyError|caught")
        # return / break / continue 都要先跑 __exit__ ✅
        self.assertEqual(data["return_inside"], "ret:a")
        self.assertEqual(data["break_inside"], 1)
        self.assertEqual(data["continue_inside"], 5)
        self.assertEqual(data["with_in_try"], "enter:a|exit:a:ZeroDivisionError|handled")
        self.assertEqual(data["try_in_with"], "enter:a|inner|exit:a")
        # for/while 的 else ✅ —— 只有**没 break** 才跑 ✅
        self.assertEqual(data["loop_else_break"], [0])
        self.assertEqual(data["loop_else_no_break"], [0, 1, 2, "else"])
        self.assertEqual(data["while_else_break"], [0, 1])
        self.assertEqual(data["while_else_no_break"], [0, 1, "else"])
        # 纯函数 ✅
        self.assertEqual(data["pure_suppress"], "suppressed")
        self.assertEqual(data["pure_propagate"], "caught")
        self.assertEqual(data["pure_with"], 11)
        self.assertEqual(data["pure_nested"], 3)

    def test_06_decorators_and_property(self):
        data = run_worker("decorators")
        # 装饰器函数本身回退 ✅（体内有嵌套 def ✅）；被装饰的函数也回退 ✅（PyCFunction 没有 __dict__ ✅）
        # **模块级装饰器也支持了** ✅（跳板 + 套装饰器 + 换回公开名 ✅）-> 全部 AOT ✅
        self.assertEqual(data["fallback"], [])
        # 类方法全部 AOT 化 ✅（含 @property / @staticmethod / @classmethod / 自定义装饰器 ✅）
        for name in ("doubled", "label", "helper", "build", "scaled", "plain"):
            self.assertIn(name, data["supported"], name + " 应当被 AOT 化")
        # 与源码逐字一致 ✅
        self.assertEqual(data["module_level"], "(6, 'tag(6)')")
        self.assertEqual(data["box_ops"], "(10, 'box:5', 2, 7, 10, 5)")
        self.assertEqual(data["marked_ops"], "(True, 1)")

    def test_07_comprehensions(self):
        data = run_worker("comprehensions")
        # **多生成器 / 解包 / 嵌套都能 AOT** ✅（原来是"整函数回退" ✅）
        for name in (
            "single", "multi", "nested", "unpack", "dict_multi", "scoped",
            "self_iter", "setcomp_cond", "filtered_multi", "shadowed", "str_join",
        ):
            self.assertIn(name, data["supported"], name + " 应当被 AOT 化")
        # 与源码逐字一致 ✅
        self.assertEqual(data["single"], "[9, 4]")
        self.assertEqual(data["multi"], "[(1, 2), (1, 3), (2, 3)]")
        self.assertEqual(data["nested"], "[[2, 4], [6]]")
        self.assertEqual(data["unpack"], "[3, 7]")
        self.assertEqual(data["dict_multi"], "{'a': ['a1', 'a2']}")
        # **独立作用域** ✅：外层的 x 不被推导式改写 ✅
        self.assertEqual(data["scoped"], "([1, 2], 100)")
        # 最外层可迭代对象用外层作用域求值 ✅
        self.assertEqual(data["self_iter"], "[1, 2, 3]")
        self.assertEqual(data["setcomp_cond"], "{1, 2}")
        self.assertEqual(data["filtered_multi"], "[2, 4, 6, 3, 6, 9]")
        self.assertEqual(data["shadowed"], "([[1, 2], [1, 2]], 'outer')")
        self.assertEqual(data["str_join"], "'BB-CCC'")

    def test_08_loop_temporaries_do_not_leak(self):
        """**每轮都要释放临时变量** ✅ —— 否则长循环里引用线性增长 ✅（实测过 ✅）。"""
        data = run_worker("leaks")
        for name in (
            "loop_refs", "comp_refs", "with_continue", "with_break", "try_refs",
            "call_refs", "call_fn_refs",
        ):
            self.assertEqual(
                data[name + "_delta"], 0,
                name + " 泄漏了引用：delta=" + str(data[name + "_delta"]),
            )
        # 行为不变 ✅
        self.assertEqual(data["loop_refs_value"], 200)
        self.assertEqual(data["comp_refs_value"], 50)
        self.assertEqual(data["with_continue_value"], 50)
        self.assertEqual(data["with_break_value"], 1)
        self.assertEqual(data["try_refs_value"], 50)  # 100 轮里偶数 50 个
        # **调用参数** ✅：计数都是 0 ✅（obj 不在 [1,2,3] 里 ✅）
        self.assertEqual(data["call_refs_value"], 0)
        self.assertEqual(data["call_fn_refs_value"], 100)  # take_two 每次都返回 1

    def test_09_metadata_is_faithful(self):
        """**元数据保真** ✅：docstring / 签名 / qualname / module 与源码逐字段一致 ✅。"""
        data = run_worker("metadata")
        if data["mismatches"]:
            detail = chr(10).join(
                str(item["key"]) + ": src=" + str(item["src"]) + " aot=" + str(item["aot"])
                for item in data["mismatches"]
            )
            self.fail("元数据与源码不一致：" + chr(10) + detail)
        self.assertGreaterEqual(data["fields"], 8)

    def test_10_generator_expressions(self):
        """生成器表达式 ✅ —— **真惰性** ✅，且引用外层局部变量时整函数回退 ✅。"""
        data = run_worker("genexp")
        # 只有"引用外层局部变量"的那个回退 ✅
        # **生成器表达式捕获也支持了** ✅ -> 全部 AOT ✅（晚绑定 ✅）
        self.assertEqual(data["fallback"], [])
        for name in ("total", "filtered", "nested", "lazy", "passthrough", "shadowed", "result"):
            self.assertIn(name, data["supported"], name + " 应当被 AOT 化")
        self.assertTrue(data["helpers"], "应当合成生成器辅助函数")
        # 值与源码一致 ✅
        self.assertEqual(data["total"], 9)
        self.assertEqual(data["filtered"], 7)
        self.assertEqual(data["nested"], 6)
        # **惰性证据** ✅：range(10000000) 只取前 3 个 ✅（先算完会跑很久 ✅）
        self.assertEqual(data["lazy"], [0, 1, 4])
        self.assertEqual(data["passthrough"], [0, 1, 2, 3])
        self.assertEqual(data["shadowed"], [3, "outer"])
        self.assertEqual(data["captured"], 23)
        self.assertEqual(data["holder"], 6)

    def test_11_self_method_calls(self):
        """**self 方法直调** ✅：安全前提不满足时必须退回属性查找 ✅。"""
        data = run_worker("methods")
        self.assertEqual(data["fallback"], [])
        # 值必须与源码一致 ✅
        self.assertEqual(data["self_calls"], sum(1 + i for i in range(10)))
        self.assertEqual(data["shadow_calls"], sum(10 - i for i in range(10)))
        self.assertEqual(data["attribute_reads"], sum(2 + 4 for _ in range(10)))
        # **直调生效** ✅（`run` 里 `self.step(...)` 被编成直接调用 ✅）
        self.assertTrue(data["direct_used"], "self.step 应当走直调")
        # **被实例属性覆盖过的方法不许直调** ✅（否则会绕过覆盖 ✅）
        self.assertFalse(data["shadow_direct"], "被覆盖的 self.step 不应直调")

    def test_12_try_else_finally(self):
        """try/else + try/finally ✅ —— 正常 / 异常 / return / break / continue 五条路都要跑 finally ✅。"""
        data = run_worker("finally")
        values = data["values"]
        self.assertEqual(values["simple"], "body|finally")
        self.assertEqual(values["with_exception"], "body|finally|caught")
        self.assertEqual(values["with_return"], ["ret", "body|finally"])
        self.assertEqual(values["with_break"], "iter0|fin0|iter1|fin1")
        self.assertEqual(values["with_continue"], "iter0|fin0|fin1|iter2|fin2")
        self.assertEqual(values["else_runs"], "body|else")
        self.assertEqual(values["else_skipped"], "body|caught")
        self.assertEqual(values["nested"], "inner|fin-inner|caught|fin-outer")
        self.assertEqual(values["value_after"], 44)
        # 只有"带嵌套 def"的那个回退 ✅（闭包不支持 ✅）
        # 嵌套 def 不再需要回退 ✅（没有捕获 ✅）
        self.assertEqual(data["fallback"], [])

    def test_13_imports_globals_augassign(self):
        """`from ... import` ✅ / `global` ✅ / 非局部复合赋值 ✅ —— 真实代码最常见的三件事 ✅。"""
        data = run_worker("extras")
        self.assertTrue(data["module_ok"], "有 from-import 的模块必须能编译")
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["counter"], 5)
        self.assertEqual(data["accumulate"], 17)
        self.assertEqual(data["local_import"], "y.txt:2")
        self.assertEqual(data["imported"], "a|1")
        self.assertEqual(data["reset"], 0)
        self.assertEqual(data["after_reset"], 0)

    def test_14_lambda(self):
        """lambda ✅ —— 编译成模块级原生函数；**捕获外层局部**的回退 ✅。"""
        data = run_worker("lambda")
        # **lambda 捕获也支持了** ✅（与嵌套 def 同一套 cell 机制 ✅）-> 全部 AOT ✅
        self.assertEqual(data["fallback"], [])
        for name in ("doubled", "by_second", "immediate", "with_global", "nested_lambda"):
            self.assertIn(name, data["supported"], name + " 应当被 AOT 化")
        self.assertEqual(data["doubled"], [2, 4])
        # **关键字调用** ✅：`sorted(pairs, key=lambda ...)` —— 顺带守住 vectorcall 的 nargsf ✅
        self.assertEqual(data["by_second"], [[2, 3], [1, 9]])
        self.assertEqual(data["immediate"], 12)
        self.assertEqual(data["with_global"], 11)
        self.assertEqual(data["captures"], [11, 12])
        self.assertEqual(data["nested"], [3, 6])

    def test_15_closures(self):
        """闭包 ✅ —— cell 字典 + functools.partial ✅；**晚绑定**必须正确 ✅。"""
        data = run_worker("closures")
        for name in ("make_adder", "counter_factory", "uses_before_after", "with_loop", "no_capture"):
            self.assertIn(name, data["supported"], name + " 应当被 AOT 化")
        self.assertEqual(data["adder"], 15)
        self.assertEqual(data["counter"], 107)
        # **晚绑定** ✅：limit 从 10 改成 3 之后，同一个闭包看到的是新值 ✅
        self.assertEqual(data["late"], [3, 2])
        self.assertEqual(data["loop"], 4)
        self.assertEqual(data["plain"], [2, 4])

    def test_16_module_decorators(self):
        """模块级装饰器 ✅（`@lru_cache` 真的在缓存 ✅ / 自定义装饰器 ✅ / 叠两层 ✅）。"""
        data = run_worker("module_decorators")
        self.assertEqual(data["fallback"], [])
        self.assertEqual(sorted(data["decorated"]), ["fib", "plus_one", "stacked"])
        self.assertEqual(data["calls"], [10, "[12]", 55])
        self.assertTrue(data["cached"], "lru_cache 必须真的在缓存")
        self.assertEqual(data["fib"], 610)

    def test_17_genexp_captures(self):
        """生成器表达式**捕获外层局部** ✅（cells + AST 重写 ✅，晚绑定 ✅）。"""
        data = run_worker("genexp_capture")
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["scaled"], 12)
        self.assertEqual(data["filtered"], [5, 9])
        # **晚绑定** ✅：创建后把 offset 改成 10，生成器看到的是新值 ✅
        self.assertEqual(data["late"], [11, 12])
        self.assertEqual(data["nested"], 36)
        self.assertEqual(data["global_scale"], 9)
        self.assertEqual(data["plain"], 5)

    def test_18_starred_unpack(self):
        """**星号解包** ✅（`a, *b, c = seq` ✅）与普通解包 ✅（list 输入也要对 ✅）。"""
        data = run_worker("unpack")
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["head_rest"], [1, [2, 3]])
        self.assertEqual(data["split_middle"], [1, [2, 3], 4])
        self.assertEqual(data["no_suffix"], [9, [8]])
        self.assertEqual(data["starred_only"], [1, 2, 3])
        self.assertEqual(data["swap"], [2, 1])
        self.assertEqual(data["nested"], 6)
        # 元素不够 -> ValueError ✅（与 CPython 一致 ✅）
        self.assertEqual(data["short"], "ValueError")

    def test_19_module_level_statements(self):
        """**模块级语句** ✅（if/try/expr/del ✅）+ **类级回退** ✅（继承的类走源码 ✅）。"""
        data = run_worker("module_level")
        self.assertTrue(data["module_ok"])
        # **继承的类现在直接 AOT 了** ✅（单基类 ✅ + 非槽位布局 ✅）
        self.assertEqual(data["fallback_classes"], [], "单基类继承不该再走类级回退")
        for name in ("limit_value", "registry_size", "raise_and_catch", "basename_of", "drop_temp"):
            self.assertIn(name, data["supported"], name + " 应当被 AOT 化")
        self.assertEqual(data["limit"], 10)
        self.assertEqual(data["registry"], 1)
        # 异常类来自**源码 exec** ✅ -> 捕获照常工作 ✅
        self.assertEqual(data["caught"], 7)
        self.assertEqual(data["base_ok"], "b.txt")
        self.assertEqual(data["dropped"], "dropped")
        self.assertTrue(data["temp_gone"], "del 之后全局应当真的没了")

    def test_20_inheritance(self):
        """**继承** ✅：内置基类 / 自定义基类 ✅，零参 `super()` 也要对 ✅。"""
        data = run_worker("inherit")
        self.assertEqual(data["fallback"], [], "继承的类与 super() 都应能 AOT")
        self.assertEqual(data["raised"], "E5")
        self.assertEqual(data["total"], 7)
        self.assertEqual(data["label"], "base-child")
        self.assertTrue(data["is_exc"], "AppError 必须真的是 Exception 的子类")
        # **基类的 __init__ 真的跑过** ✅（args 由 Exception.__init__ 设 ✅）
        self.assertEqual(data["exc_args"], ["bad 9"])

    def test_21_modern_syntax(self):
        """海象 ✅ / del 属性与下标 ✅ / 多基类 ✅ / hasattr 真值 ✅。"""
        data = run_worker("modern")
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["walrus"], 6)
        self.assertEqual(data["walrus_if"], 30)
        # **del 真的删掉了** ✅（槽位与字典都算 ✅）
        self.assertEqual(data["delete"], [False, True, 0])
        # MRO 是先 Tagged ✅ -> `super().tag()` 得到 "tagged" ✅（与 CPython 一致 ✅）
        self.assertEqual(data["multi"], ["tagged", "extra", "tagged"])
        # **hasattr 必须返回真布尔对象** ✅（以前把 int 当指针存 ✅）
        self.assertEqual(data["truth"], [True, False])

    def test_22_reraise_and_nested_class(self):
        """**裸 raise** ✅（重抛当前异常 ✅）+ **类体里的类** ✅。"""
        data = run_worker("reraise")
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["ok_branch"], "ok")
        # **重抛要能穿出外层 handler** ✅（异常类型与消息都保留 ✅）
        self.assertEqual(data["rereased"], "caught:negative")
        self.assertEqual(data["nested"], "k:7")
        self.assertEqual(data["inner"], "inner")

    def test_23_compile_robustness(self):
        """**编译期健壮性** ✅：不支持的定义只降级自己 ✅，模块其余照常 AOT ✅。"""
        data = run_worker("robust")
        self.assertTrue(data["module_ok"], "单个定义不支持不该让整个模块编译失败")
        # 模块里其它函数必须还在 AOT ✅
        self.assertIn("plain", data["supported"])
        self.assertIn("use_broken_body", data["supported"])
        self.assertEqual(data["plain"], 12)
        self.assertEqual(data["broken_body"], 7)
        self.assertEqual(data["gen_inside"], 3)

    def test_24_module_forms(self):
        """**`from m import *`** ✅ 与 **模块体控制流里的类** ✅。"""
        data = run_worker("module_forms")
        self.assertTrue(data["module_ok"])
        self.assertEqual(data["fallback"], [])
        # star 导入的名字在**编译期**就认识了 ✅（不然 sqrt 会被当闭包 ✅）
        self.assertEqual(data["root"], 5.0)
        self.assertEqual(data["builtins"], 11.0)
        # if 里的类按源码顺序就地创建 ✅
        self.assertEqual(data["impl"], "fast")

    def test_25_match_statement(self):
        """**match** ✅（字面量/单例/捕获/通配/或 + guard ✅，guard 不成立要继续试 ✅）。"""
        data = run_worker("match")
        # **非 const 类属性（如字典）现在按源码在建类时求值** ✅：
        # 以前会被静默写成 None ✅（那才是 bug ✅）。
        # **方法级回退**（生成器 dunder，如 `__iter__`）允许 ✅；类/函数级回退必须为空 ✅。
        self.assertEqual([n for n in data["fallback"] if not n.startswith("__")], [])
        self.assertIn("class_pattern", data["supported"])
        self.assertEqual(data["classify"], ["zero", "small", "small", "none", "other:7"])
        # **guard 失败必须落到下一个 case** ✅（以前直接结束 ✅ -> 返回 None ✅）
        self.assertEqual(data["guards"], ["zero", "small", "big"])
        self.assertEqual(data["block"], [0, 6, 99])
        self.assertEqual(data["nested"], ["zero-true", "zero-false", "other"])
        # **`*rest`** ✅：绑定列表（元组/字符串/非序列的语义要与 CPython 一致）
        self.assertEqual(data["star_rest"], [[1, 2, 3], [4], None, None])
        self.assertEqual(data["star_split"], ["empty", "one:9", "first:1 rest:[2, 3]", "first:5 rest:[6]"])
        # **`pattern as name`** ✅
        self.assertEqual(data["as_binding"], ["small:1", "other:x"])
        # **类模式** ✅：`__match_args__` 位置属性 + 关键字属性 + guard
        self.assertEqual(
            data["class_pattern"],
            ["pos01", "origin", "diag:2", "x-zero:5", "other", "other"],
        )
        # **位置子模式过多 -> TypeError** ✅；**属性不存在 -> AttributeError** ✅（与 CPython 一致）
        self.assertEqual(data["class_errors"], ["TypeError", "AttributeError"])
        # **类属性常量** ✅：元组/列表/集合要原样进去 ✅（以前会被静默写成 None ✅）；
        # 字典类属性不支持 -> 整类源码回退 ✅（值仍然正确 ✅）
        self.assertEqual(
            data["const_attrs"],
            ["(1, 2)", "[3, 4]", "[5, 6]", "{'a': 1}"],
        )
        # **类属性引用前面定义的方法** ✅：按类体命名空间求值 ✅
        self.assertEqual(data["class_method_attr"], ["property", 42])
        # **同名类属性** ✅：右边取模块全局 ✅
        self.assertEqual(data["class_self_attr"], "global-42")
        # **两层嵌套 def** ✅：内层能看见外层捕获 ✅
        self.assertEqual(data["deep_nested"], [16, 19])
        # **跨层捕获** ✅：内层读祖父变量 ✅
        self.assertEqual(data["deep_capture"], [9, 18])
        # **类体解包赋值** ✅（`a, b = f()`）
        self.assertEqual(data["class_unpack"], [10, 20, 30])
        # **映射模式 `**rest`** ✅：剩余键进字典 ✅
        self.assertEqual(
            data["mapping_rest"],
            [["k", ["a", "b"], [["a", 1], ["b", 2]]], ["all", ["z"]], None],
        )
        # **类体下标赋值** ✅（`store["v"] = _value`）
        self.assertEqual(data["class_stmt_assign"], [7])
        # **类体独立表达式** ✅（`items.append(2)`）
        self.assertEqual(data["class_expr"], [1, 2])
        # **槽位类 dunder 单独回退** ✅（`__iter__` 生成器 ✅）
        self.assertEqual(data["class_dunder_fallback"], [[0, 1, 2]])
        # **类体 `del`** ✅
        self.assertEqual(data["class_del"], [False, True, 2])
        # **元类本身** ✅（`class Meta(type)` + `__new__`）
        self.assertEqual(data["class_metaclass"], [7, "MetaC:7"])
        # **重名方法** ✅：只有最后一个生效 ✅
        self.assertEqual(data["class_dup_method"], [2, "x"])
        # **矩阵乘 `@` / `@=`** ✅
        self.assertEqual(data["class_matmul"], [12, 304])
        # **类体 `del` 删方法** ✅
        self.assertEqual(data["class_del_method"], [False, "keep"])
        # **嵌套类模式** ✅
        self.assertEqual(data["match_class_value"], ["typed", "kind-only", "other"])
        # **模块级控制流 def 的嵌套 def** ✅
        self.assertEqual(data["mdef_nested"], 6)
        # **property 链** ✅
        self.assertEqual(data["property_chain"], [6, True])
        # **property 链 + 额外装饰器** ✅
        self.assertEqual(data["property_chain_extra"], [13, True])
        # **内置序列类模式** ✅（`list(x)` 绑整个 list ✅）
        self.assertEqual(data["match_builtin_seq"], [[[1, 2], "t"], "empty", "other"])
        # **sorted 直译**：新列表 + 不改入参
        self.assertEqual(data["sorted_fast"], [[1, 2, 3, 0], [3, 1, 2]])
        # **无参 str 方法**：isalnum/lower/upper/strip/islower
        self.assertEqual(data["str0"], ["a1b2", "  A1 B2  ", False])
        # **跨类直调**：machine.value + machine.twice() 各 3 次 = (3 + 6) * 3 = 27
        self.assertEqual(data["class_cross_calls"], 27)
        # **enumerate 直译循环**：start=5 -> "5:a", "6:b"
        self.assertEqual(data["enumerate_loop"], ["5:a", "6:b"])
        # **split 家族 + startswith/endswith**
        self.assertEqual(data["str_split"], [["a", "b", "cz"], ["a", "b", "cz"], ["a b", "cz"], True, True])
        # **replace/find/count/index + list.sort/reverse**
        self.assertEqual(data["str_list_methods"], ["xbxb", 1, 3, 2, 1, [3, 2, 1]])
        # **title/capitalize/casefold/swapcase**
        self.assertEqual(data["str_case"], ["Hello World", "Hello world", "hello world", "HeLLO World"])
        # **dict.items() 直译循环**（含 break ✅）
        self.assertEqual(data["dict_items"], [["a=1", "b=2", "c=3"], 3])
        self.assertEqual(data["dict_items_mutation"], "dictionary changed size during iteration")
        self.assertEqual(data["dict_items_mapping"], ["x1", "y2"])
        # **str 常量切片 + list 索引**
        self.assertEqual(data["slice_index"], ["ab", "ef", "bc", "", "ab", 10, 30])
        # **映射模式** ✅：键存在 + 子模式 + 非 Mapping 不匹配
        self.assertEqual(
            data["mapping_pattern"],
            ["add:3", "kind:sub", "empty-map", "empty-map", "other"],
        )

    def test_26_local_classes(self):
        """**函数体里的类** ✅：不捕获外层局部的能 AOT ✅，捕获的整函数回退 ✅（语义正确 ✅）。"""
        data = run_worker("local_class")
        self.assertTrue(data["module_ok"], "编译器不该因为函数里的类崩掉")
        self.assertIn("local_class_only", data["supported"])
        self.assertIn("class_from_module_globals", data["supported"])
        # **捕获外层局部的类现在也能 AOT 了** ✅（工厂函数 -> 方法拿到真闭包 ✅）
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["local_only"], 3)
        self.assertEqual(data["from_globals"], 20)
        self.assertEqual(data["capturing"], 3)

    def test_27_membership(self):
        """**`in` / `not in`** ✅ —— 极性以前写反了（`x in Y` 恒为 False ✅）。"""
        data = run_worker("membership")
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["has"], [True, False])
        self.assertEqual(data["lacks"], [False, True])
        self.assertEqual(data["branch"], ["ok", "missing"])
        self.assertEqual(data["number"], [True, False])
        self.assertEqual(data["substring"], [True, False])
        self.assertEqual(data["chained"], [True, False])

    def test_28_attr_names_in_branches(self):
        """**同一个属性名出现在多条分支** ✅ —— 以前只有首次使用的那条会初始化 ✅ -> 段错误 ✅。"""
        data = run_worker("attr_branches")
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["second_branch"], ["box", "7"])
        # 两个 handler 都读 exc.code ✅（第二个 handler 才真的执行 ✅）
        self.assertEqual(data["handlers"], ["1:pos", "2:neg/负数"])
        self.assertEqual(data["two_branches"], ["box7", "7"])

    def test_29_operators_differential(self):
        """**运算符差分测试** ✅ —— 拿**源码版**的结果当基准 ✅（不写死期望值 ✅）。

        `in` / `not in` 曾经整个写反 ✅ 而没人发现 ✅ —— 因为语料里没人用过它 ✅。
        """
        data = run_worker("operators")
        self.assertTrue(data["module_ok"])
        self.assertEqual(data["fallback"], [], "运算符语料不该有回退")
        self.assertEqual(data["mismatches"], [], "AOT 与源码版的运算符结果不一致")
        self.assertGreater(data["compared"], 60, "差分用例太少")

    def test_30_forms_differential(self):
        """**常见形态差分** ✅ —— 内建 ✅ / 容器与字符串方法 ✅ / 切片 ✅ / 推导式 ✅ /
        解包 ✅ / f-string ✅ / 异常 ✅ / with ✅（源码版当基准 ✅）。"""
        data = run_worker("forms")
        self.assertTrue(data["module_ok"])
        self.assertEqual(data["fallback"], [], "常见形态都该能 AOT")
        self.assertEqual(data["mismatches"], [])
        self.assertGreaterEqual(data["compared"], 15)

    def test_31_statements_differential(self):
        """**语句组合 + 类特性差分** ✅：for/else、while/else、嵌套 try、finally、
        链式调用、assert、global、继承 + super + classmethod（源码版当基准）。"""
        data = run_worker("statements")
        self.assertTrue(data["module_ok"])
        # **都能 AOT 了** ✅ —— with 多管理器（#137 晚绑定 ✅）、
        # try/finally 的 handler 里 continue（#141 改成 goto 跳转 ✅）
        self.assertEqual(data["fallback"], [])
        self.assertEqual(data["mismatches"], [])
        self.assertGreaterEqual(data["compared"], 17)

    def test_32_namespace_clean(self):
        """**AOT 模块不该泄漏 `crft_*` / `_crft_*` 内部名字** ✅（#129 ✅）。"""
        data = run_worker("namespace")
        self.assertEqual(data["leaked"], {}, "AOT 模块的命名空间里还有编译器内部名字")

    def test_03_fallback_functions_work_at_runtime(self):
        data = run_worker("fallback")
        self.assertEqual(data["gen"], [0, 1, 2])
        self.assertEqual(data["uses_global"], 1)
        self.assertEqual(data["closure"], 2)