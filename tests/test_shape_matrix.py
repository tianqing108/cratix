"""形矩阵（#436 / #437）：37 种语句形态一起跑，既比结果也**兜崩溃** ✅。

来历 ✅：连着几轮在"赋值 / 循环 / 去糖"这些形态上撞到 P0（`+=` 访问违例 ✅、
`**=` C 编译失败 ✅、链式赋值访问违例 ✅、`while` 计数访问违例 ✅）——
于是把**容易互相作用的形态**一次性摆成矩阵 ✅：

- 十种复合赋值（int ✅ / str ✅ / list ✅ / dict 下标 ✅ / 属性 ✅）
- 链式赋值（int ✅ / 属性 ✅）
- 星号解包 ✅、嵌套 try/finally + return ✅、循环里的 try/finally + break ✅
- while/for 的 else ✅、海象（while 条件 ✅ / 调用参数 ✅）
- 推导式（嵌套 ✅ / 过滤 ✅）、生成器表达式（回退 ✅）
- 循环里定义类 ✅、循环里造 lambda（默认值捕获 ✅）、nonlocal 计数器 ✅、global 写入 ✅
- `del` 属性/下标 ✅、`super()` ✅、循环里拼字符串 ✅、迭代中改字典 ✅
- 大整数常量（`2 ** 200` ✅）、负整数复合 ✅、bool 当整数 ✅、浮点复合 ✅

任何一条**崩**都会让子进程退出码非 0 ✅ -> 这条测试直接红 ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_aug_int_all():\\n    value = 7\\n    value += 1\\n    value -= 2\\n    value *= 2\\n    value //= 3\\n    value %= 5\\n    value **= 2\\n    value <<= 1\\n    value >>= 1\\n    value |= 8\\n    value ^= 3\\n    value &= 7\\n    return value\\n\\n\\ndef op_aug_str():\\n    text = 'ab'\\n    text += 'cd'\\n    text *= 2\\n    return text\\n\\n\\ndef op_aug_list():\\n    items = [1]\\n    items += [2, 3]\\n    items *= 2\\n    return items\\n\\n\\ndef op_aug_dict_target():\\n    data = {'k': 1}\\n    data['k'] += 1\\n    data['k'] *= 3\\n    return data\\n\\n\\ndef op_aug_attr():\\n    class Box:\\n        def __init__(self):\\n            self.n = 2\\n\\n    box = Box()\\n    box.n += 3\\n    box.n **= 2\\n    return box.n\\n\\n\\ndef op_chain_int():\\n    left = right = 5\\n    left += right\\n    return [left, right]\\n\\n\\ndef op_chain_attr():\\n    class Box:\\n        def __init__(self):\\n            self.n = 1\\n\\n    first = Box()\\n    second = first\\n    first.n = second.n = 9\\n    return [first.n, second.n, first is second]\\n\\n\\ndef op_star_unpack():\\n    first, *rest = [1, 2, 3, 4]\\n    *head, last = (5, 6, 7)\\n    return [first, rest, head, last]\\n\\n\\ndef op_nested_try_return():\\n    try:\\n        try:\\n            return 'inner'\\n        finally:\\n            pass\\n    finally:\\n        pass\\n\\n\\ndef op_try_in_loop_break():\\n    total = 0\\n    for index in range(5):\\n        try:\\n            if index == 2:\\n                break\\n            total += index\\n        finally:\\n            total += 1\\n    return total\\n\\n\\ndef op_while_else_break():\\n    count = 0\\n    seen = []\\n    while count < 5:\\n        count += 1\\n        if count == 3:\\n            break\\n        seen.append(count)\\n    else:\\n        seen.append('else')\\n    return [count, seen]\\n\\n\\ndef op_for_else_continue():\\n    seen = []\\n    for index in range(4):\\n        if index % 2:\\n            continue\\n        seen.append(index)\\n    else:\\n        seen.append('else')\\n    return seen\\n\\n\\ndef op_walrus_while():\\n    items = [1, 2, 3]\\n    total = 0\\n    while (item := items.pop() if items else None) is not None:\\n        total += item\\n    return total\\n\\n\\ndef op_walrus_in_call():\\n    values = []\\n    values.append(num := 5)\\n    return [num, values]\\n\\n\\ndef op_comp_nested():\\n    return [[row * col for col in range(3)] for row in range(3)]\\n\\n\\ndef op_comp_filter_sum():\\n    values = [item for item in range(10) if item % 3]\\n    mapping = {item: item * item for item in values}\\n    return [values, mapping, sum(values)]\\n\\n\\ndef op_genexp_sum():\\n    return sum(item * item for item in range(5))\\n\\n\\ndef op_class_in_loop():\\n    out = []\\n    for index in range(3):\\n        class Item:\\n            marker = index\\n\\n        out.append(Item.marker)\\n    return out\\n\\n\\ndef op_lambda_in_loop():\\n    callbacks = [(lambda value=item: value) for item in range(3)]\\n    return [callback() for callback in callbacks]\\n\\n\\ndef op_closure_nonlocal():\\n    boxes = []\\n    count = 0\\n\\n    def bump():\\n        nonlocal count\\n        count += 1\\n        return count\\n\\n    boxes.append(bump())\\n    boxes.append(bump())\\n    return [boxes, count]\\n\\n\\ndef op_global_write():\\n    global CRATIX_SCAN_GLOBAL\\n    CRATIX_SCAN_GLOBAL = 'set'\\n    return CRATIX_SCAN_GLOBAL\\n\\n\\ndef op_del_attr_item():\\n    class Box:\\n        def __init__(self):\\n            self.n = 1\\n\\n    box = Box()\\n    del box.n\\n    data = {'k': 1}\\n    del data['k']\\n    return [hasattr(box, 'n'), data]\\n\\n\\ndef op_super_chain():\\n    class Base:\\n        def name(self):\\n            return 'base'\\n\\n    class Child(Base):\\n        def name(self):\\n            return 'child-' + super().name()\\n\\n    return Child().name()\\n\\n\\ndef op_str_build_loop():\\n    parts = []\\n    for index in range(4):\\n        parts.append(str(index))\\n    joined = '-'.join(parts)\\n    result = ''\\n    for part in parts:\\n        result += part\\n    return [joined, result]\\n\\n\\ndef op_dict_iter_mutate():\\n    data = {'a': 1}\\n    try:\\n        for key in data:\\n            data[key + 'x'] = 2\\n    except RuntimeError as exc:\\n        return ['exc', type(exc).__name__]\\n    return ['no-error', data]\\n\\n\\ndef op_list_pop_while():\\n    stack = [1, 2, 3, 4]\\n    out = []\\n    while stack:\\n        out.append(stack.pop(0))\\n    return out\\n\\n\\ndef op_int_overflow():\\n    value = 2 ** 200\\n    value += 1\\n    value *= 3\\n    return [value > 0, len(str(value))]\\n\\n\\ndef op_negative_int_aug():\\n    value = -5\\n    value //= 2\\n    value %= 3\\n    return value\\n\\n\\ndef op_bool_as_int():\\n    flag = True\\n    total = 0\\n    if flag:\\n        total += 1\\n    flag += 1\\n    return [total, flag]\\n\\n\\ndef op_float_aug():\\n    value = 1.5\\n    value += 2\\n    value **= 2\\n    value //= 2\\n    return value\\n\\n\\ndef op_try_finally_return_loop():\\n    out = []\\n    for index in range(3):\\n        try:\\n            if index == 1:\\n                return out + ['early']\\n            out.append(index)\\n        finally:\\n            out.append('f' + str(index))\\n    return out\\n\\n\\ndef op_conditional_chain_aug():\\n    left = right = 0\\n    if left == right:\\n        left += 1\\n        right += 2\\n    return [left, right]\\n\\n\\ndef op_nested_func_aug():\\n    total = 0\\n\\n    def add(amount):\\n        nonlocal total\\n        total += amount\\n        return total\\n\\n    add(1)\\n    add(2)\\n    return total\\n\\n\\ndef op_classmethod_style():\\n    class Counter:\\n        value = 0\\n\\n        @classmethod\\n        def bump(cls):\\n            cls.value += 1\\n            return cls.value\\n\\n    Counter.bump()\\n    return Counter.bump()\\n\\n\\ndef op_lambda_default_const():\\n    fn = lambda a, b=2: a + b\\n    return [fn(1), fn(1, 3)]\\n\\n\\ndef op_lambda_default_capture():\\n    base = 10\\n    fn = lambda a, b=base: a + b\\n    return [fn(1), fn(1, 3)]\\n\\n\\ndef op_big_int_const():\\n    small = 2 ** 62\\n    large = 2 ** 200\\n    return [small, len(str(large)), large > small]\\n\"\nFUNCS = [\"op_aug_int_all\",\"op_aug_str\",\"op_aug_list\",\"op_aug_dict_target\",\"op_aug_attr\",\"op_chain_int\",\"op_chain_attr\",\"op_star_unpack\",\"op_nested_try_return\",\"op_try_in_loop_break\",\"op_while_else_break\",\"op_for_else_continue\",\"op_walrus_while\",\"op_walrus_in_call\",\"op_comp_nested\",\"op_comp_filter_sum\",\"op_genexp_sum\",\"op_class_in_loop\",\"op_lambda_in_loop\",\"op_closure_nonlocal\",\"op_global_write\",\"op_del_attr_item\",\"op_super_chain\",\"op_str_build_loop\",\"op_dict_iter_mutate\",\"op_list_pop_while\",\"op_int_overflow\",\"op_negative_int_aug\",\"op_bool_as_int\",\"op_float_aug\",\"op_try_finally_return_loop\",\"op_conditional_chain_aug\",\"op_nested_func_aug\",\"op_classmethod_style\",\"op_lambda_default_const\",\"op_lambda_default_capture\",\"op_big_int_const\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_shapes_\"))\nsrc_path = tmp / \"shapes_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"shapes_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"shapes_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ShapeMatrixTest(unittest.TestCase):

    def test_shape_matrix_matches_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_shapesrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2500:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            self.assertGreaterEqual(data["checked"], 37, "用例太少")


if __name__ == "__main__":
    unittest.main()
