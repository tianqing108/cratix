"""验证 CPython 异常上下文机制的**最小 C 扩展**（#391）。

为什么要有这个测试：AOT 要在 C 生成代码里复刻两件事 ——
① `except` 里抛新异常时自动补 `__context__`；② `raise X from None` 的 `__suppress_context__`。
这两条到底怎么才能做到，我们用一个**不经过 codegen** 的最小扩展把机制钉死，
以后再动编译器就有一份可执行的"事实基准"。

实测结论（本测试断言）：
- 进 handler 时 `PyErr_SetHandledException(inner)`，随后 `PyErr_SetObject` 会自动补 `__context__`；
- `__suppress_context__` 必须在 `PyErr_SetObject` **之后**写（SetObject 会抹回 False）。
"""
from __future__ import annotations

import importlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cratix import platforms  # noqa: E402


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


C_SOURCE = "#include <Python.h>\n\nstatic PyObject *observe(PyObject *exc)\n{\n    PyObject *ctx = PyException_GetContext(exc);\n    PyObject *sup = PyObject_GetAttrString(exc, \"__suppress_context__\");\n    if (sup == NULL && PyErr_Occurred()) PyErr_Clear();\n    PyObject *res = Py_BuildValue(\"(ssO)\",\n        Py_TYPE(exc)->tp_name,\n        ctx ? Py_TYPE(ctx)->tp_name : \"None\",\n        sup ? sup : Py_None);\n    Py_XDECREF(ctx);\n    Py_XDECREF(sup);\n    return res;\n}\n\n/* \u6a21\u62df\uff1a\u5728 except ValueError \u91cc\u629b KeyError\uff08\u666e\u901a\uff09 */\nstatic PyObject *plain(PyObject *self, PyObject *args)\n{\n    (void)self; (void)args;\n    PyObject *inner = PyObject_CallFunction(PyExc_ValueError, \"s\", \"inner\");\n    if (inner == NULL) return NULL;\n    PyErr_SetHandledException(inner);\n    Py_DECREF(inner);\n\n    PyObject *outer = PyObject_CallFunction(PyExc_KeyError, \"s\", \"outer\");\n    if (outer == NULL) return NULL;\n    PyErr_SetObject(PyExc_KeyError, outer);\n    Py_DECREF(outer);\n\n    PyObject *t = NULL, *v = NULL, *tb = NULL;\n    PyErr_Fetch(&t, &v, &tb);\n    PyErr_NormalizeException(&t, &v, &tb);\n    Py_XDECREF(t);\n    Py_XDECREF(tb);\n    if (v == NULL) Py_RETURN_NONE;\n    PyObject *res = observe(v);\n    Py_DECREF(v);\n    return res;\n}\n\n/* \u6a21\u62df\uff1ahandler \u91cc raise X from None\uff0c\u4e14\"\u5148 SetObject \u540e\u5199 suppress\" */\nstatic PyObject *fromnone(PyObject *self, PyObject *args)\n{\n    (void)self; (void)args;\n    PyObject *inner = PyObject_CallFunction(PyExc_ValueError, \"s\", \"inner\");\n    if (inner == NULL) return NULL;\n    PyErr_SetHandledException(inner);\n    Py_DECREF(inner);\n\n    PyObject *outer = PyObject_CallFunction(PyExc_RuntimeError, \"s\", \"clean\");\n    if (outer == NULL) return NULL;\n    PyErr_SetObject(PyExc_RuntimeError, outer);\n    if (PyObject_SetAttrString(outer, \"__suppress_context__\", Py_True) < 0) {\n        Py_DECREF(outer);\n        return NULL;\n    }\n    Py_DECREF(outer);\n\n    PyObject *t = NULL, *v = NULL, *tb = NULL;\n    PyErr_Fetch(&t, &v, &tb);\n    PyErr_NormalizeException(&t, &v, &tb);\n    Py_XDECREF(t);\n    Py_XDECREF(tb);\n    if (v == NULL) Py_RETURN_NONE;\n    PyObject *res = observe(v);\n    Py_DECREF(v);\n    return res;\n}\n\n\nstatic PyObject *exc_info_after_set(PyObject *self, PyObject *args)\n{\n    (void)self; (void)args;\n    PyObject *inst = PyObject_CallFunction(PyExc_ValueError, \"s\", \"inner\");\n    if (inst == NULL) return NULL;\n    PyErr_SetHandledException(inst);\n    Py_DECREF(inst);\n    PyObject *sys = PyImport_ImportModule(\"sys\");\n    if (sys == NULL) return NULL;\n    PyObject *info = PyObject_CallMethod(sys, \"exc_info\", NULL);\n    Py_DECREF(sys);\n    if (info == NULL) return NULL;\n    PyObject *kind = PyTuple_GetItem(info, 0);\n    PyObject *value = PyTuple_GetItem(info, 1);\n    PyObject *tb = PyTuple_GetItem(info, 2);\n    PyObject *res = Py_BuildValue(\"(ssO)\",\n        kind && kind != Py_None ? Py_TYPE(kind)->tp_name : \"None\",\n        value && value != Py_None ? Py_TYPE(value)->tp_name : \"None\",\n        tb && tb != Py_None ? Py_True : Py_False);\n    Py_DECREF(info);\n    return res;\n}\n\nstatic PyMethodDef methods[] = {\n    {\"plain\", plain, METH_NOARGS, \"\"},\n    {\"fromnone\", fromnone, METH_NOARGS, \"\"},\n    {\"exc_info_after_set\", exc_info_after_set, METH_NOARGS, \"\"},\n    {NULL, NULL, 0, NULL}\n};\n\nstatic struct PyModuleDef mod = {PyModuleDef_HEAD_INIT, \"ctxprobe\", NULL, -1, methods};\n\nPyMODINIT_FUNC PyInit_ctxprobe(void) { return PyModule_Create(&mod); }\n"

@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ExceptionContextMechanismTest(unittest.TestCase):

    def test_c_level_mechanics(self):
        root = Path(tempfile.mkdtemp(prefix="cratix_ctxmech_"))
        c_path = root / "ctxprobe.c"
        c_path.write_text(C_SOURCE, encoding="utf-8")
        pyd_path = root / ("ctxprobe" + platforms.current().extension_suffix)
        platforms.current().build_extension(c_path, pyd_path, Path(sys.base_prefix))
        self.assertTrue(pyd_path.is_file(), "扩展没编出来")
        sys.path.insert(0, str(root))
        try:
            module = importlib.import_module("ctxprobe")
            plain = module.plain()
            self.assertEqual(plain[0], "KeyError")
            self.assertEqual(plain[1], "ValueError", "进 handler 后 SetObject 应自动补 __context__")
            self.assertFalse(plain[2], "普通 raise 不该压制上下文")
            none_case = module.fromnone()
            self.assertEqual(none_case[0], "RuntimeError")
            self.assertEqual(none_case[1], "ValueError")
            self.assertTrue(none_case[2], "from None 必须压制上下文（SetObject 之后写才有效）")
            # **同步 handled 之后 `sys.exc_info()` 仍然可用**（#393）：
            # 这条排除了"同步 handled 天生会破坏 exc_info"这个怀疑 ✅。
            info = module.exc_info_after_set()
            self.assertEqual(info[0], "type")
            self.assertEqual(info[1], "ValueError")
            self.assertFalse(info[2], "手工 set 的 handled 没有 traceback")
        finally:
            sys.path.remove(str(root))
            sys.modules.pop("ctxprobe", None)


if __name__ == "__main__":
    unittest.main()
