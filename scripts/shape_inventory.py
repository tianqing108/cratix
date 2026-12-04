"""**形状清单探针** —— 每种常见代码形状，生成的 C 里到底用了哪些快路径。

为什么需要它：第 28 轮想给 `list.append` 加「新」特判，A/B 只量到 1.008× —— 一查 `codegen.py`
发现快路径早就存在。**动手前先看这张表**，别再重复优化已有的东西。

用法：
    python scripts/shape_inventory.py             # 打印表格
    python scripts/shape_inventory.py --grep list # 只看含某关键字的形状

注意：这是**诊断工具**，不进质量门（要编译 30 个模块）。
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# 形状 -> 源码（每个形状单独编一个模块，避免互相干扰）
SHAPES = {
    "int_local_add": "def f(n):\n    t = 0\n    i = 0\n    while i < n:\n        t = t + i\n        i = i + 1\n    return t\n",
    "boxed_add_param": "def f(a, b):\n    return a + b\n",
    "boxed_add_attr": "def f(p, n):\n    t = 0\n    i = 0\n    while i < n:\n        t = t + p.value\n        i = i + 1\n    return t\n",
    "int_augassign": "def f(n):\n    t = 0\n    i = 0\n    while i < n:\n        t += i\n        i += 1\n    return t\n",
    "floordiv_mod": "def f(n):\n    t = 0\n    i = 0\n    while i < n:\n        t = t + i % 7 + i // 3\n        i = i + 1\n    return t\n",
    "int_param": "def f(n):\n    t = 0\n    i = 0\n    while i < n:\n        t = t + i\n        i = i + 1\n    return t\n",
    "list_read": "def f(xs, i):\n    return xs[i]\n",
    "list_write": "def f(xs, i, v):\n    xs[i] = v\n    return xs\n",
    "list_slice": "def f(xs):\n    return xs[1:3]\n",
    "str_slice": "def f(s):\n    return s[1:3]\n",
    "dict_get": "def f(d, k):\n    return d.get(k, 0)\n",
    "dict_set": "def f(d, k, v):\n    d[k] = v\n    return d\n",
    "dict_in": "def f(d, k):\n    return k in d\n",
    "list_in": "def f(xs, v):\n    return v in xs\n",
    "list_append": "def f(xs, v):\n    xs.append(v)\n    return xs\n",
    "list_sort": "def f(xs):\n    xs.sort()\n    return xs\n",
    "str0_method": "def f(s):\n    return s.lower()\n",
    "str_startswith": "def f(s):\n    return s.startswith(\"a\")\n",
    "str_split": "def f(s):\n    return s.split(\",\")\n",
    "str_replace": "def f(s):\n    return s.replace(\"a\", \"b\")\n",
    "percent_format": "def f(a, b):\n    return \"x=%d y=%s\" % (a, b)\n",
    "fstring": "def f(a):\n    return f\"{a:>5}\"\n",
    "for_range": "def f(n):\n    t = 0\n    for i in range(n):\n        t = t + i\n    return t\n",
    "for_list": "def f(xs):\n    t = 0\n    for x in xs:\n        t = t + x\n    return t\n",
    "for_enumerate": "def f(xs):\n    t = 0\n    for i, x in enumerate(xs):\n        t = t + i\n    return t\n",
    "for_dict_items": "def f(d):\n    t = 0\n    for k, v in d.items():\n        t = t + v\n    return t\n",
    "len_builtin": "def f(xs):\n    return len(xs)\n",
    "attr_slot": "class C:\n    def __init__(self, v):\n        self.v = v\n\n    def get(self):\n        return self.v\n",
    "tuple_unpack": "def f(pair):\n    a, b = pair\n    return a + b\n",
    "try_except": "def f(x):\n    try:\n        return int(x)\n    except ValueError:\n        return 0\n",
    "with_open": "def f(path):\n    with open(path) as fh:\n        return fh.read()\n",
    "listcomp": "def f(xs):\n    return [x + 1 for x in xs]\n",
}

# (C 里的记号, 标签)：**在函数体范围内**匹配（模块级序言有大量 PyDict_* 噪声）
MARKERS = [
    ("PyNumber_Add(", "num+"),
    ("PyNumber_InPlaceAdd(", "num+="),
    ("crft_floor_div(", "floordiv"),
    ("crft_floor_mod(", "mod"),
    ("PyLong_FromLongLong(", "unbox->box"),
    ("crft_iv_", "unboxed"),
    ("PyObject_RichCompareBool(", "cmp"),
    ("crft_iv_v_i < crft_iv_v_n", "cmp-c"),
    ("PyObject_GetAttr(", "getattr"),
    ("PyList_CheckExact(", "list-guard"),
    ("PyList_GET_ITEM(", "list[]"),
    ("PyList_Append(", "append"),
    ("PyList_Sort(", "sort"),
    ("PyList_GetSlice(", "list-slice"),
    ("PyTuple_GetSlice(", "tuple-slice"),
    ("PyUnicode_Find(", "find"),
    ("PyUnicode_Split(", "split"),
    ("PyUnicode_RSplit(", "rsplit"),
    ("PyUnicode_Splitlines(", "splitlines"),
    ("PyUnicode_Replace(", "replace"),
    ("PyUnicode_Join(", "join"),
    ("PyDict_CheckExact(", "dict-guard"),
    ("PyDict_GetItemWithError(", "kwargs/dictget"),
    ("PySequence_Contains(", "in"),
    ("crft_str_call0(", "str0-fast"),
    ("PyUnicode_Tailmatch(", "tailmatch"),
    ("PyUnicode_Substring(", "str-slice"),
    ("PyUnicode_Format(", "fmt%"),
    ("PyObject_Format(", "format"),
    ("crft_inst_v_", "slot"),
    ("PyIter_Next(", "iter"),
]


def _function_bodies(source: str):
    """切出每个 `crft_fn_*` 函数**定义**（到行首的 `}` 为止）。

    ⚠️ 别用 `split("static PyObject *")` 过滤 `startswith("crft_fn_")`：函数签名可能是
    `static PyObject *` + 换行 + `crft_fn_x(...)`，那样函数体会被整块漏掉（踩过）。
    """
    return re.findall(r"crft_fn_[\s\S]*?\n\}\n", source)


def scan(source: str):
    bodies = "\n".join(_function_bodies(source))
    return [label for needle, label in MARKERS if needle in bodies]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="形状 -> 生成 C 的快路径清单")
    parser.add_argument("--grep", default="", help="只看名字含该关键字的形状")
    opts = parser.parse_args(argv)

    from crft.compiler import driver

    rows = []
    for name, code in SHAPES.items():
        if opts.grep and opts.grep not in name:
            continue
        work = pathlib.Path(tempfile.mkdtemp(prefix="crft_shape_"))
        path = work / ("m_" + name + ".py")
        path.write_text(code, encoding="utf-8")
        module = driver.compile_module(path, "m_" + name)
        status = "AOT" if module.module_ok and module.supported_names else "回退"
        rows.append((name, status, scan(module.c_source or "")))

    width = max(len(row[0]) for row in rows) if rows else 10
    for name, status, labels in rows:
        print("%-*s %-4s %s" % (width, name, status, ", ".join(labels) if labels else "-"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
