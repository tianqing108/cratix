"""**A/B 探针：装箱特判到底值不值**（第 22 轮的方法固化）。

思路：拿**同一份生成的 C**，只替换热点那一条语句，各编一次再测时 —— 差异完全归因于那一行，
不受其它优化干扰。这样不用在编译器里加开关，也不会污染主流程。

用法：
    python scripts/probe_int_ab.py            # 跑加号与比较两组
    python scripts/probe_int_ab.py --repeat 15

注意：这是**测量工具**，不进质量门（要编原生代码、耗时以分钟计）。
"""
from __future__ import annotations

import argparse
import pathlib
import re
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


ADD_SRC = """
def loop_sum(a, b, n):
    total = a
    i = 0
    while i < n:
        total = total + b
        i = i + 1
    return total
"""

CMP_SRC = """
def loop_cmp(a, b, n):
    best = a
    i = 0
    while i < n:
        if b > best:
            best = b
        i = i + 1
    return best
"""

ADD_GUARDED = (
    "if (PyLong_CheckExact(@@A@@) && PyLong_CheckExact(@@B@@)) {"
    " long long crft_la = PyLong_AsLongLong(@@A@@);"
    " long long crft_lb = PyLong_AsLongLong(@@B@@);"
    " if (!(crft_la == -1 && PyErr_Occurred()) && !(crft_lb == -1 && PyErr_Occurred())"
    "  && !((crft_lb > 0 && crft_la > 0 && crft_la + crft_lb < 0)"
    "     || (crft_lb < 0 && crft_la < 0 && crft_la + crft_lb >= 0))) {"
    "  @@T@@ = PyLong_FromLongLong(crft_la + crft_lb);"
    " } else { PyErr_Clear(); @@T@@ = PyNumber_Add(@@A@@, @@B@@); }"
    "} else { @@T@@ = PyNumber_Add(@@A@@, @@B@@); }"
)

CMP_GUARDED = (
    "if (PyLong_CheckExact(@@A@@) && PyLong_CheckExact(@@B@@)) {"
    " long long crft_la = PyLong_AsLongLong(@@A@@);"
    " long long crft_lb = PyLong_AsLongLong(@@B@@);"
    " if (!(crft_la == -1 && PyErr_Occurred()) && !(crft_lb == -1 && PyErr_Occurred())) {"
    "  @@T@@ = (crft_la > crft_lb);"
    " } else { PyErr_Clear(); @@T@@ = PyObject_RichCompareBool(@@A@@, @@B@@, Py_GT); }"
    "} else { @@T@@ = PyObject_RichCompareBool(@@A@@, @@B@@, Py_GT); }"
)


def _build(source: str, patch_add: bool, patch_cmp: bool):
    from crft.compiler import driver, loader

    work = pathlib.Path(tempfile.mkdtemp(prefix="crft_ab_"))
    path = work / "m_ab.py"
    path.write_text(source, encoding="utf-8")
    module = driver.compile_module(path, "m_ab")
    changed = 0
    if patch_add:
        pattern = re.compile(r"(crft_t\d+) = PyNumber_Add\((crft_t\d+), (crft_t\d+)\);")

        def repl_add(match):
            body = ADD_GUARDED.replace("@@T@@", match.group(1)).replace("@@A@@", match.group(2)).replace("@@B@@", match.group(3))
            return body

        module.c_source, changed = pattern.subn(repl_add, module.c_source, count=1)
    if patch_cmp:
        pattern = re.compile(r"(crft_i\d+) = PyObject_RichCompareBool\((crft_t\d+), (crft_t\d+), Py_GT\);")

        def repl_cmp(match):
            body = CMP_GUARDED.replace("@@T@@", match.group(1)).replace("@@A@@", match.group(2)).replace("@@B@@", match.group(3))
            return body

        module.c_source, changed = pattern.subn(repl_cmp, module.c_source, count=1)
    if (patch_add or patch_cmp) and changed != 1:
        raise SystemExit("没找到要替换的热点语句（生成代码形状变了？）")
    lib = driver.build_pyd(module, work, fingerprint="ab_patch" if (patch_add or patch_cmp) else "ab_plain")
    return loader.load_compiled_module(lib, module.init_symbol)


def _timed(fn, *args, repeat: int = 9):
    best = float("inf")
    for _ in range(repeat):
        start = time.perf_counter()
        fn(*args)
        best = min(best, time.perf_counter() - start)
    return best


def _compare(label, plain, guarded, cases, fn_name, repeat):
    print("== " + label + " ==")
    for case in cases:
        a = _timed(getattr(plain, fn_name), *case, repeat=repeat)
        b = _timed(getattr(guarded, fn_name), *case, repeat=repeat)
        print("  %-14s generic %8.1f us | guarded %8.1f us -> %.3fx" % (str(case), a * 1e6, b * 1e6, a / b))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="装箱特判 A/B 探针")
    parser.add_argument("--repeat", type=int, default=9, help="每组重复次数（默认 9）")
    parser.add_argument("--iters", type=int, default=300000, help="循环次数（默认 30 万）")
    opts = parser.parse_args(argv)

    plain_add = _build(ADD_SRC, False, False)
    guarded_add = _build(ADD_SRC, True, False)
    _compare("PyNumber_Add（特判应更慢 -> <1.0x 说明 #91 成立）", plain_add, guarded_add,
             [(0, 3, opts.iters), (7, 3, opts.iters)], "loop_sum", opts.repeat)

    plain_cmp = _build(CMP_SRC, False, False)
    guarded_cmp = _build(CMP_SRC, False, True)
    _compare("PyObject_RichCompareBool（>1.0x 说明比较特判有收益）", plain_cmp, guarded_cmp,
             [(0, 1, opts.iters), (5, 3, opts.iters)], "loop_cmp", opts.repeat)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())