"""AOT 生成的 C 运行时头 ✅（作为字符串随 .c 一起写出 ✅）。

只依赖 CPython 公开 C-API ✅ —— 不碰内部头 ✅（跨版本更稳 ✅）。
"""

from __future__ import annotations

HEADER_NAME = "crft_runtime.h"

RUNTIME_H = r"""
/* crft AOT 运行时头 ✅ —— 由 crft 生成，请勿手改 ✅ */
#ifndef CRFT_RUNTIME_H
#define CRFT_RUNTIME_H

#include <Python.h>

/* **生成器 return 的哨兵异常**（第 49 轮）。
 * `return x` 在生成器里 == `raise StopIteration(x)`；我们用一个内部异常走正常的
 * 异常分派，好让 `finally` / `with` 真的被执行，最后在函数出口把它翻译回"正常结束"。
 * 单例，懒创建。 */
static PyObject *crft_gen_exit(void) {
    static PyObject *exc = NULL;
    if (exc == NULL) {
        exc = PyErr_NewException("crft._GeneratorReturn", NULL, NULL);
        if (exc == NULL) return NULL;
    }
    return exc;
}

/* 名字查找：模块全局 -> 内建 ✅
 * 返回**新引用** ✅；失败返回 NULL 且异常已设置 ✅。
 * 局部变量在生成的 C 里是 C 局部 ✅ —— 不走这里 ✅。 */
static PyObject *crft_load_name(PyObject *globals, PyObject *builtins, const char *key) {
    PyObject *k;
    PyObject *v;
    if (globals != NULL) {
        k = PyUnicode_InternFromString(key);
        if (k == NULL) return NULL;
        v = PyDict_GetItemWithError(globals, k);
        Py_DECREF(k);
        if (v != NULL) {
            Py_INCREF(v);
            return v;
        }
        if (PyErr_Occurred()) return NULL;
    }
    if (builtins != NULL) {
        k = PyUnicode_InternFromString(key);
        if (k == NULL) return NULL;
        v = PyDict_GetItemWithError(builtins, k);
        Py_DECREF(k);
        if (v != NULL) {
            Py_INCREF(v);
            return v;
        }
        if (PyErr_Occurred()) return NULL;
    }
    PyErr_Format(PyExc_NameError, "name '%s' is not defined", key);
    return NULL;
}

/* 名字查找（**静态键版** ✅）：模块全局 -> 内建 ✅
 * 返回**新引用** ✅；失败返回 NULL 且异常已设置 ✅。
 * 与 `crft_load_name` 的区别 ✅：键是模块 init 里 intern 好的 ✅（不再每次 InternFromString ✅）。 */
static PyObject *crft_load_key(PyObject *globals, PyObject *builtins, PyObject *key, const char *name) {
    PyObject *v;
    if (globals != NULL) {
        v = PyDict_GetItemWithError(globals, key);
        if (v != NULL) {
            Py_INCREF(v);
            return v;
        }
        if (PyErr_Occurred()) return NULL;
    }
    if (builtins != NULL) {
        v = PyDict_GetItemWithError(builtins, key);
        if (v != NULL) {
            Py_INCREF(v);
            return v;
        }
        if (PyErr_Occurred()) return NULL;
    }
    PyErr_Format(PyExc_NameError, "name '%s' is not defined", name);
    return NULL;
}

/* 真值语义 ✅（与 CPython 一致 ✅） */
/* **`from m import *`** ✅ —— 按 CPython 的规则把名字搬进 globals ✅：
   有 `__all__` 就用它 ✅；否则跳过下划线开头的名字 ✅。 */
static int crft_import_star(PyObject *module, PyObject *globals) {
    PyObject *all = PyObject_GetAttrString(module, "__all__");
    PyObject *source = NULL;
    PyObject *names = NULL;
    int result = -1;
    if (all != NULL && PySequence_Check(all)) {
        names = PySequence_List(all);
        if (names == NULL) { Py_DECREF(all); return -1; }
        Py_DECREF(all);
    } else {
        PyErr_Clear();
        Py_XDECREF(all);
        source = PyModule_GetDict(module);
        if (source == NULL) return -1;
        names = PyDict_Keys(source);
        if (names == NULL) return -1;
    }
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(names); i++) {
        PyObject *key = PyList_GET_ITEM(names, i);
        const char *text = PyUnicode_AsUTF8(key);
        if (text == NULL) goto done;
        if (source != NULL && text[0] == '_') continue;
        PyObject *value = PyObject_GetAttr(module, key);
        if (value == NULL) goto done;
        if (PyDict_SetItem(globals, key, value) < 0) { Py_DECREF(value); goto done; }
        Py_DECREF(value);
    }
    result = 0;
done:
    Py_XDECREF(names);
    return result;
}

/* **无参 str 方法的缓存** ✅ —— `s.lower()` / `ch.isalnum()` 这类 ✅：
   每次走"属性查找 + 绑定方法对象"要分配 ✅；这里缓存 `str.lower` 的**方法描述符** ✅，
   直接 `PyObject_CallOneArg(descr, obj)` ✅ -> 省掉绑定方法分配 ✅（逐字符扫描里很值钱 ✅）。 */
static PyObject *crft_str_desc(int index) {
    static const char *names[] = {
        "isalnum", "isalpha", "isdigit", "isspace", "islower", "isupper",
        "lower", "upper", "strip", "lstrip", "rstrip", "isidentifier",
        "title", "capitalize", "casefold", "swapcase",
    };
    static PyObject *cache[16];
    if (index < 0 || index >= 16) return NULL;
    if (cache[index] == NULL) {
        cache[index] = PyObject_GetAttrString((PyObject *)&PyUnicode_Type, names[index]);
        if (cache[index] == NULL) return NULL;
    }
    return cache[index];  /* 借用引用 ✅ */
}

static PyObject *crft_str_call0(PyObject *obj, int index) {
    PyObject *descr = crft_str_desc(index);
    if (descr == NULL) return NULL;
    return PyObject_CallOneArg(descr, obj);
}

/* **零参直调共享的空参数元组** ✅ —— 目标一定是 AOT 函数 ✅，绑定不保存 args ✅，
   所以可以一直复用同一个空元组 ✅（借用引用 ✅，不交出去 ✅）。 */
static PyObject *crft_empty_args(void) {
    static PyObject *cached = NULL;
    if (cached == NULL) cached = PyTuple_New(0);
    return cached;  /* 借用引用 ✅ */
}

/* **共享的空元组** ✅ —— `*rest` 没收到东西时不必每次分配 ✅（不可变 ✅ 可安全共享 ✅）。 */
static PyObject *crft_empty_tuple(void) {
    static PyObject *cached = NULL;
    if (cached == NULL) {
        cached = PyTuple_New(0);
        if (cached == NULL) return NULL;
    }
    return Py_NewRef(cached);
}

/* **闭包 cell 链** ✅：跨层捕获（`f` -> `g` -> `h` 读 `f` 的变量）——
   每个函数的 cell 字典用 `"\001parent"` 指向父字典 ✅，读的时候沿链找 ✅。 */
static PyObject *crft_cells_get(PyObject *d, const char *name) {
    PyObject *cur = d;
    while (cur != NULL && PyDict_Check(cur)) {
        PyObject *v = PyDict_GetItemString(cur, name);
        if (v != NULL) {
            return v;
        }
        cur = PyDict_GetItemString(cur, "\001parent");
    }
    return NULL;
}

/* **给异常加一条 AOT 位置提示** ✅ —— 只在**未捕获**路径调用 ✅（不增加正常路径开销 ✅）。
 * AOT 函数是 PyCFunction ✅，Python traceback 里没有它的帧 ✅（#205 ✅）；
 * 用 `BaseException.add_note` 补一条 `crft AOT: 模块:函数` ✅ —— traceback 里能看到调用链 ✅。
 */
static void crft_annotate_exc(const char *where) {
    PyObject *exc = PyErr_GetRaisedException();
    PyObject *note;
    PyObject *res;
    if (exc == NULL) {
        return;
    }
    note = PyUnicode_FromFormat("crft AOT: %s", where);
    if (note == NULL) {
        PyErr_Clear();
        PyErr_SetRaisedException(exc);
        return;
    }
    res = PyObject_CallMethod(exc, "add_note", "O", note);
    Py_DECREF(note);
    if (res == NULL) {
        PyErr_Clear();
    } else {
        Py_DECREF(res);
    }
    PyErr_SetRaisedException(exc);
}

/* **精确长度 -> long long** ✅（整数流分析里的 `len(局部名字)` ✅）。
 * 只认**内置精确类型**：子类可能重写 `__len__` ✅，走这里就会绕过它 ✅。
 * 命中返回 1 并写 `*out` ✅；不命中返回 0（**不设异常** ✅）-> 调用方走装箱回退 ✅。 */
static int crft_len_ll(PyObject *o, long long *out) {
    Py_ssize_t n;
    if (o == NULL) {
        return 0;
    }
    if (PyUnicode_CheckExact(o)) {
        n = PyUnicode_GET_LENGTH(o);
    } else if (PyList_CheckExact(o)) {
        n = PyList_GET_SIZE(o);
    } else if (PyTuple_CheckExact(o)) {
        n = PyTuple_GET_SIZE(o);
    } else if (PyDict_CheckExact(o)) {
        n = PyDict_GET_SIZE(o);
    } else if (PySet_CheckExact(o)) {
        n = PySet_Size(o);
    } else if (PyFrozenSet_CheckExact(o)) {
        n = PySet_Size(o);
    } else if (PyBytes_CheckExact(o)) {
        n = PyBytes_GET_SIZE(o);
    } else {
        return 0;
    }
    *out = (long long)n;
    return 1;
}

/* **ord(单个字符)** ✅ -> long long。只认**内置精确 str** 且长度为 1：
 * 其它情况返回 0（**不设异常** ✅）-> 调用方走装箱回退（真的内置 ord 会按语义报错）✅。 */
static int crft_ord_ll(PyObject *o, long long *out) {
    Py_UCS4 ch;
    if (o == NULL || !PyUnicode_CheckExact(o)) {
        return 0;
    }
    if (PyUnicode_GET_LENGTH(o) != 1) {
        return 0;
    }
    ch = PyUnicode_ReadChar(o, 0);
    if (ch == (Py_UCS4)-1 && PyErr_Occurred()) {
        PyErr_Clear();
        return 0;
    }
    *out = (long long)ch;
    return 1;
}

/* **C 的整除/取模要按 Python 的地板语义** ✅（C 是截断除法 ✅）。
 * 只在 `b != 0` 且不溢出时调用（调用方先判过）✅。
 * `LLONG_MIN / -1` 在 C 里是 UB ✅ —— 调用方必须提前排除 ✅。 */
static long long crft_floor_div(long long a, long long b) {
    long long q = a / b;
    long long r = a % b;
    if (r != 0 && ((r < 0) != (b < 0))) {
        q -= 1;
    }
    return q;
}

static long long crft_floor_mod(long long a, long long b) {
    long long r = a % b;
    if (r != 0 && ((r < 0) != (b < 0))) {
        r += b;
    }
    return r;
}

static int crft_truth(PyObject *o) {
    int r = PyObject_IsTrue(o);
    if (r < 0) {
        PyErr_Clear();
        return 0;
    }
    return r;
}

/* 格式说明符字符串 ✅（f-string 的 format_spec ✅） */
static PyObject *crft_format(PyObject *value, PyObject *spec) {
    PyObject *out;
    if (spec == NULL) {
        out = PyObject_Str(value);
    } else {
        out = PyObject_Format(value, spec);
    }
    return out;
}

/* 空字符串 ✅（f-string 的分隔符 ✅ —— 返回**新引用** ✅） */
static PyObject *crft_empty_str(void) {
    return PyUnicode_FromStringAndSize("", 0);
}

/* 异常对象构造 ✅（raise 的值可能是类 ✅ 也可能是实例 ✅） */
static int crft_raise(PyObject *value) {
    PyObject *inst;
    if (value == NULL) {
        PyErr_SetString(PyExc_RuntimeError, "No active exception to reraise");
        return -1;
    }
    if (PyType_Check(value) && PyType_IsSubtype((PyTypeObject *)value, (PyTypeObject *)PyExc_BaseException)) {
        inst = PyObject_CallNoArgs(value);
        if (inst == NULL) return -1;
        PyErr_SetObject((PyObject *)Py_TYPE(inst), inst);
        Py_DECREF(inst);
        return -1;
    }
    if (!PyExceptionInstance_Check(value)) {
        PyErr_SetString(PyExc_TypeError, "exceptions must derive from BaseException");
        return -1;
    }
    PyErr_SetObject((PyObject *)Py_TYPE(value), value);
    return -1;
}

/* **`raise X from Y`** ✅（#146 ✅）：`__cause__` 必须被设置 ✅、且 `__suppress_context__ = True` ✅。
 * 旧实现只把 X 抛出去 ✅ —— `e.__cause__` 永远是 None ✅（CPython 是 Y ✅），
 * 依赖异常链的日志/追踪（`traceback`、错误上报 ✅）就断了 ✅。 */
static int crft_raise_from(PyObject *value, PyObject *cause) {
    PyObject *inst;
    PyObject *cause_inst = NULL;
    if (value == NULL || cause == NULL) {
        Py_XDECREF(cause);
        return crft_raise(value);
    }
    /* **`raise X from None`** ✅：合法写法 ✅ —— `__cause__` 保持 None ✅、只压掉上下文 ✅。 */
    if (cause == Py_None) {
        if (PyExceptionInstance_Check(value)) {
            inst = Py_NewRef(value);
        } else if (PyType_Check(value)
                   && PyType_IsSubtype((PyTypeObject *)value, (PyTypeObject *)PyExc_BaseException)) {
            inst = PyObject_CallNoArgs(value);
            if (inst == NULL) { Py_DECREF(cause); return -1; }
        } else {
            Py_DECREF(cause);
            PyErr_SetString(PyExc_TypeError, "exceptions must derive from BaseException");
            return -1;
        }
        if (PyObject_SetAttrString(inst, "__suppress_context__", Py_True) < 0) {
            Py_DECREF(inst);
            Py_DECREF(cause);
            PyErr_Clear();
            PyErr_SetString(PyExc_RuntimeError, "failed to suppress exception context");
            return -1;
        }
        PyErr_SetObject((PyObject *)Py_TYPE(inst), inst);
        Py_DECREF(inst);
        Py_DECREF(cause);
        return -1;
    }
    /* cause：类 -> 实例化；实例 -> 直接用 ✅（与 CPython 的 normalize 一致 ✅）。 */
    if (PyExceptionInstance_Check(cause)) {
        cause_inst = Py_NewRef(cause);
    } else if (PyExceptionClass_Check(cause)) {
        cause_inst = PyObject_CallNoArgs(cause);
        if (cause_inst == NULL) { Py_DECREF(cause); return -1; }
    } else {
        Py_DECREF(cause);
        PyErr_SetString(PyExc_TypeError, "exception causes must derive from BaseException");
        return -1;
    }
    /* value：与 crft_raise 同样的规则 ✅ —— 类就实例化 ✅，实例就复用 ✅。 */
    if (PyExceptionInstance_Check(value)) {
        inst = Py_NewRef(value);
    } else if (PyType_Check(value)
               && PyType_IsSubtype((PyTypeObject *)value, (PyTypeObject *)PyExc_BaseException)) {
        inst = PyObject_CallNoArgs(value);
        if (inst == NULL) { Py_DECREF(cause_inst); Py_DECREF(cause); return -1; }
    } else {
        Py_DECREF(cause_inst);
        Py_DECREF(cause);
        PyErr_SetString(PyExc_TypeError, "exceptions must derive from BaseException");
        return -1;
    }
    PyException_SetCause(inst, cause_inst);  /* 返回 void ✅；偷走 cause_inst 的引用 ✅ */
    /* **`__suppress_context__`** ✅：没有公开 setter ✅ -> 直接设属性 ✅（BaseException 上可写 ✅）。 */
    if (PyObject_SetAttrString(inst, "__suppress_context__", Py_True) < 0) {
        Py_DECREF(inst);
        Py_DECREF(cause);
        PyErr_Clear();
        PyErr_SetString(PyExc_RuntimeError, "failed to suppress exception context");
        return -1;
    }
    PyErr_SetObject((PyObject *)Py_TYPE(inst), inst);
    Py_DECREF(inst);
    Py_DECREF(cause);
    return -1;
}

#endif /* CRFT_RUNTIME_H */
"""