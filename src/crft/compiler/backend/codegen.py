"""IR -> C 代码生成 ✅（C-API 后端 ✅）。

生成策略：**语句式** ✅ —— 每个表达式落成一个临时变量 ✅，
这样短路运算 ✅ / 条件表达式 ✅ / 推导式 ✅ 都能自然表达 ✅。

所有权纪律 ✅：
    - 临时变量与局部变量都持有**新引用** ✅；
    - 赋值是"转移所有权" ✅（旧值先 DECREF ✅，新值置 NULL 防二次释放 ✅）；
    - 函数出口统一清理 ✅（正常路径与错误路径汇合 ✅）。

v1 **不支持** try/except/finally 与 with ✅（需要 C 级异常展开 ✅ —— 留待 M3 ✅）；
这些函数整函数回退 .pyc ✅（见 compiler/fallback.py ✅）。
"""

from __future__ import annotations

import re
import ast

from ..frontend.subset import Unsupported
from .. import ir, optimize


# 向量调用的参数槽位上限 ✅（超出走通用路径 ✅ ✅）。
MAX_VECTORCALL_ARGS = 16

# **无参 str 方法** ✅ —— 顺序必须与 `runtime.h` 里的 `crft_str_desc` 一致 ✅。
_STR0_METHODS = [
    "isalnum", "isalpha", "isdigit", "isspace", "islower", "isupper",
    "lower", "upper", "strip", "lstrip", "rstrip", "isidentifier",
    "title", "capitalize", "casefold", "swapcase",
]

# try/except 的实现上限 ✅（嵌套深度 ✅ / 每层 handler 数 ✅）。
MAX_TRY_DEPTH = 12
MAX_TRY_HANDLERS = 8
# **with 帧的编号基址** ✅（>= 该值即 with 帧 ✅ —— 与 try 帧区分 ✅）。
WITH_FRAME_BASE = 1000
# **finally 帧的编号基址** ✅（再高一档 ✅）
FINALLY_FRAME_BASE = 2000
# finally 嵌套上限 ✅（与 try 共用同一个栈 ✅）
MAX_FINALLY_DEPTH = MAX_TRY_DEPTH
# **缺省切片上限** —— `s[2:]` 的 upper 在 IR 里是 None，发射处会 clamp 到实际长度。
_OPEN_UPPER = 1 << 62

# **整数比较的 C 运算符**（条件上下文里能直接比 C 值的那些）
_INT_CMP_C = {
    "<": "<", "<=": "<=", ">": ">", ">=": ">=", "==": "==", "!=": "!=",
}

# **临时量被显式置 NULL 的那一行** —— 这是「槽位已经空了」的唯一静态证据。
# 临时量复用只认它（见 FunctionGen.emit / new_tmp）。
_TEMP_NULL_RE = re.compile(r"^(crft_t\d+) = NULL;$")


class _TryBody:
    """try 的"内层" ✅ —— 剥掉 finally 之后要执行的语句 ✅。

    有 handler -> 生成一个**没有 finally 的 try 节点** ✅（复用同一套 handler 分派 ✅）；
    没有 handler -> 直接是 body（+ else）✅（纯 try/finally 不压 try 帧 ✅）。
    """

    def __init__(self, node):
        self.body = list(node.get("body", []))
        self.handlers = list(node.get("handlers", []))
        self.orelse = list(node.get("orelse", []))

    def statements(self) -> list:
        if not self.handlers:
            return list(self.body) + list(self.orelse)
        from .. import ir as _ir

        return [
            _ir.node(
                "try",
                body=self.body,
                handlers=self.handlers,
                orelse=self.orelse,
                finalbody=[],
            )
        ]


def c_ident(name: str) -> str:
    """Python 名字 -> C 标识符 ✅（加前缀避开 C 关键字 ✅）。"""
    out = []
    for ch in name:
        if ch.isalnum() or ch == "_":
            out.append(ch)
        else:
            out.append("_")
    return "v_" + "".join(out)


def c_bytes_literal_bytes(data: bytes) -> str:
    """任意字节 -> C 字符串字面量 ✅（八进制转义 ✅）。"""
    out = ["\""]
    for byte in data:
        if byte == 0x5C:
            out.append("\\\\")
        elif byte == 0x22:
            out.append("\\" + chr(34))
        elif byte == 0x0A:
            out.append("\\n")
        elif byte == 0x0D:
            out.append("\\r")
        elif byte == 0x09:
            out.append("\\t")
        elif 0x20 <= byte <= 0x7E:
            out.append(chr(byte))
        else:
            out.append("\\%03o" % byte)
    out.append("\"")
    return "".join(out)


def _chunked_literal(data: bytes, size: int = 4096) -> str:
    """**超长字符串要切成多段** ✅ —— MSVC 有 `C2026: 字符串太大` ✅（一个字符串字面量 ~64KB 上限 ✅）。
    C 里相邻字面量会**自动拼接** ✅ -> `"abc" "def"` 等价于 `"abcdef"` ✅，语义完全不变 ✅。
    """
    if len(data) <= size:
        return c_bytes_literal_bytes(data)
    parts = [c_bytes_literal_bytes(data[i:i + size]) for i in range(0, len(data), size)]
    return "(" + " ".join(parts) + ")"


def py_str_expr(text: str) -> str:
    """Python 字符串 -> 建对象的 C 表达式 ✅（新引用 ✅）。

    **孤立代理字符** ✅（`test/` 里很多 ✅）编不进 UTF-8 ✅ ——
    用 `surrogatepass` 编成字节 ✅ + `PyUnicode_DecodeUTF8(..., "surrogatepass")` ✅，
    建出来的字符串与源码里**完全一致** ✅。
    """
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:
        raw = text.encode("utf-8", "surrogatepass")
        return "PyUnicode_DecodeUTF8(" + _chunked_literal(raw) + ", " + str(len(raw)) + ", \"surrogatepass\")"
    return "PyUnicode_DecodeUTF8(" + _chunked_literal(data) + ", " + str(len(data)) + ", NULL)"


def c_string(text: str) -> str:
    """字符串字面量 -> C 字符串 ✅（按 **UTF-8 字节**转义 ✅）。

    **用八进制转义** ✅（\\NNN ✅）而不是 \\xNN ✅ —— 后者后面紧跟十六进制字符时会歧义 ✅。
    """
    # **超长字符串要切段** ✅（`C2026: 字符串太大` ✅ —— MSVC 对单个字面量有上限 ✅）；
    # 相邻字面量自动拼接 ✅，语义不变 ✅。（回退函数的整段源码就走这条路 ✅）
    if len(text) > 4096:
        return _chunked_literal(text.encode("utf-8", "surrogatepass"))
    out = ["\""]
    for byte in text.encode("utf-8"):
        if byte == 0x5C:
            out.append("\\\\")
        elif byte == 0x22:
            out.append("\\" + chr(34))
        elif byte == 0x0A:
            out.append("\\n")
        elif byte == 0x0D:
            out.append("\\r")
        elif byte == 0x09:
            out.append("\\t")
        elif 0x20 <= byte <= 0x7E:
            out.append(chr(byte))
        else:
            out.append("\\%03o" % byte)
    out.append("\"")
    return "".join(out)


BINOP_FUNCS = {
    # **实测：不要自己搞整数快路径** ✅ —— CPython 的 PyNumber_Add 对精确 int 已经很快 ✅，
    # 我们包一层（两次 PyLong_AsLongLong + 溢出检查）反而**更慢** ✅（loop_num 1.30× -> 0.99× ✅）。
    "+": "PyNumber_Add",
    "-": "PyNumber_Subtract",
    "*": "PyNumber_Multiply",
    "/": "PyNumber_TrueDivide",
    "//": "PyNumber_FloorDivide",
    "%": "PyNumber_Remainder",
    "**": "PyNumber_Power",
    "<<": "PyNumber_Lshift",
    ">>": "PyNumber_Rshift",
    "|": "PyNumber_Or",
    "^": "PyNumber_Xor",
    "&": "PyNumber_And",
    # **矩阵乘** ✅（`@` ✅；以前整函数回退 ✅）
    "@": "PyNumber_MatrixMultiply",
}

AUG_FUNCS = {
    "+": "PyNumber_InPlaceAdd",
    "-": "PyNumber_InPlaceSubtract",
    "*": "PyNumber_InPlaceMultiply",
    "/": "PyNumber_InPlaceTrueDivide",
    "//": "PyNumber_InPlaceFloorDivide",
    "%": "PyNumber_InPlaceRemainder",
    "**": "PyNumber_InPlacePower",
    "<<": "PyNumber_InPlaceLshift",
    ">>": "PyNumber_InPlaceRshift",
    "|": "PyNumber_InPlaceOr",
    "^": "PyNumber_InPlaceXor",
    "&": "PyNumber_InPlaceAnd",
    "@": "PyNumber_InPlaceMatrixMultiply",
}

CMP_CODES = {
    "==": "Py_EQ",
    "!=": "Py_NE",
    "<": "Py_LT",
    "<=": "Py_LE",
    ">": "Py_GT",
    ">=": "Py_GE",
}


def const_expr(value) -> str:
    """常量 -> C 表达式 ✅（返回**新引用** ✅）。"""
    if value is None:
        return "Py_NewRef(Py_None)"
    if value is True:
        return "Py_NewRef(Py_True)"
    if value is False:
        return "Py_NewRef(Py_False)"
    if isinstance(value, int):
        # **超出 int64 的整数不能写进 C 字面量**（#436 实测 `error C2177: 常量太大` ✅）：
        # `2 ** 200` 这类常量以前生成 `PyLong_FromLongLong(16069...376)` ✅ -> MSVC 直接编译失败 ✅。
        # 改用十进制字符串构造 ✅（任意精度 ✅）。
        if -(2 ** 63) <= value < 2 ** 63:
            return "PyLong_FromLongLong(%d)" % value
        return "PyLong_FromString(\"%d\", NULL, 10)" % value
    if isinstance(value, float):
        return "PyFloat_FromDouble(%s)" % repr(value)
    if isinstance(value, str):
        return py_str_expr(value)
    if isinstance(value, bytes):
        return "PyBytes_FromStringAndSize(%s, %d)" % (c_bytes_literal(value), len(value))
    if value is Ellipsis:
        # **`...`** ✅ —— 以前判"不支持" ✅ -> **整个模块**回退 ✅（实测 41 个模块 ✅）
        return "Py_NewRef(Py_Ellipsis)"
    if isinstance(value, complex):
        # **复数** ✅（`1j` ✅）—— 同上 ✅（实测 45 个模块 ✅）
        return "PyComplex_FromDoubles(%.17g, %.17g)" % (value.real, value.imag)
    raise Unsupported("常量类型：" + type(value).__name__)


def const_value_expr(node) -> str | None:
    """**常量类属性** -> C 表达式 ✅（返回新引用 ✅；不支持返回 None ✅）。

    以前类属性一律走 `const_expr(ir.get("value"))` ✅ -> 非 const 节点取不到 value ✅
    -> **静默写成 None** ✅（实测：`__match_args__ = ("x", "y")` 变成 None ✅）。
    现在支持：常量 ✅ / 负号常量 ✅ / 元组 ✅ / 列表 ✅ / 集合 ✅（全常量元素 ✅）。
    """
    kind = getattr(node, "kind", None)
    if kind == "const":
        try:
            return const_expr(node.get("value"))
        except Unsupported:
            return None
    if kind == "unaryop" and node.get("op") in ("-", "+") and node.kids:
        inner = node.kids[0]
        if getattr(inner, "kind", None) != "const":
            return None
        value = inner.get("value")
        if isinstance(value, bool) or not isinstance(value, (int, float, complex)):
            return None
        try:
            return const_expr(-value if node.get("op") == "-" else +value)
        except Unsupported:
            return None
    if kind in ("tuple", "list", "set"):
        parts = [const_value_expr(kid) for kid in node.kids]
        if any(part is None for part in parts):
            return None
        packed = "PyTuple_Pack(" + str(len(parts))
        if parts:
            packed += ", " + ", ".join(parts)
        packed += ")"
        if kind == "tuple":
            return packed
        if kind == "list":
            return "PySequence_List(" + packed + ")"
        return "PySet_New(" + packed + ")"
    return None

def _name_node(name: str):
    """临时造一个 name IR 节点 ✅（海象运算符赋值用 ✅）。"""
    from .. import ir as _ir

    return _ir.node("name", id=name)


class _ScopeStub:
    """**最小作用域** ✅ —— 只给"生成基类表达式"用 ✅（类体里没有局部 ✅）。"""

    locals_: set = set()
    params: set = set()
    globals_: set = set()
    free: set = set()


def _pattern_has_capture(pattern) -> bool:
    """模式里是否含**捕获名**。

    按 IR 的 kind 精确判定 ✅ —— 不能"看到 str 就当捕获" ✅：`case "text"` 的值模式
    载荷本身就是字符串 ✅（第一版这么写，14 个 match 函数被误判回退 ✅）。
    """
    if not isinstance(pattern, tuple) or not pattern:
        return False
    kind = pattern[0]
    payload = pattern[1] if len(pattern) > 1 else None
    if kind == "capture":
        return bool(payload)
    if kind == "as":
        sub, name = payload
        return bool(name) or _pattern_has_capture(sub)
    if kind == "or":
        return any(_pattern_has_capture(sub) for sub in payload)
    if kind == "sequence":
        return any(_pattern_has_capture(sub) for sub in payload)
    if kind == "star":
        return bool(payload)
    if kind == "mapping":
        keys, pats, rest = payload
        return bool(rest) or any(_pattern_has_capture(pat) for pat in pats)
    if kind == "class" and isinstance(payload, dict):
        subs = list(payload.get("pos") or []) + [pat for _name, pat in (payload.get("kw") or [])]
        return any(_pattern_has_capture(sub) for sub in subs)
    return False


def _class_source_name(source: str) -> str:
    """从类源码里取类名 ✅（回退类按位置插入时要用 ✅）。"""
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("class "):
            rest = stripped[6:].split("(")[0].split(":")[0].strip()
            return rest
    return ""


class _CellRewriter(ast.NodeTransformer):
    """把**捕获的名字**改写成 `_crft_cells["名字"]` ✅。

    **放在模块级** ✅ —— 以前写在函数里（嵌套 class ✅）会让那个函数整函数回退 ✅。
    """

    def __init__(self, captured):
        self.captured = set(captured)

    def visit_Name(self, node):
        if node.id in self.captured and isinstance(node.ctx, ast.Load):
            return ast.Subscript(
                value=ast.Name(id="_crft_cells", ctx=ast.Load()),
                slice=ast.Constant(value=node.id),
                ctx=ast.Load(),
            )
        return node


def _rewrite_cells(expr_src: str, captured) -> str:
    """把**捕获的名字**改写成 `_crft_cells["名字"]` ✅（保语义 ✅ 晚绑定 ✅）。"""
    tree = ast.parse(expr_src, mode="eval")
    rewritten = _CellRewriter(captured).visit(tree)
    return ast.unparse(ast.fix_missing_locations(rewritten))


def genexp_source(name: str, elt_src: str, gen_texts, captured=None) -> str:
    """合成**生成器函数**源码 ✅ —— 最外层可迭代对象由参数传入 ✅（立即求值 ✅）。"""
    nl = chr(10)
    captured = set(captured or ())
    if captured:
        elt_src = _rewrite_cells(elt_src, captured)
        gen_texts = [
            (target, _rewrite_cells(iter_src, captured), [_rewrite_cells(c, captured) for c in ifs])
            for target, iter_src, ifs in gen_texts
        ]
        lines = ["def " + name + "(_crft_cells, _crft_it):"]
    else:
        lines = ["def " + name + "(_crft_it):"]
    depth = 1
    for index, (target_src, iter_src, ifs) in enumerate(gen_texts):
        iterable = "_crft_it" if index == 0 else "(" + iter_src + ")"
        lines.append("    " * depth + "for " + target_src + " in " + iterable + ":")
        depth += 1
        for cond in ifs:
            lines.append("    " * depth + "if not (" + cond + "):")
            lines.append("    " * (depth + 1) + "continue")
    lines.append("    " * depth + "yield (" + elt_src + ")")
    return nl.join(lines) + nl


def trampoline_source(tb_name: str, private: str, params) -> str:
    """生成**跳板函数**源码 ✅ —— 能给出真实签名时就用真实签名 ✅。

    为什么值得 ✅：`inspect.signature(instance.method)` 会读跳板的 code object ✅ ——
    泛型跳板（`*args, **kwargs`）会让签名变成 `(*args, **kwargs)` ✅（与源码不一致 ✅）。
    条件（不满足就退回泛型 ✅，**语义永远正确优先** ✅）：
      - 没有 `*args` / `**kwargs` / 仅关键字参数 ✅；
      - 所有默认值都是**字面量** ✅（可以直接写进源码 ✅）。
    """
    names = list(params.get("names", []))
    defaults = list(params.get("defaults", []))
    if params.get("vararg") or params.get("kwarg") or params.get("kwonly"):
        return (
            "def " + tb_name + "(self, *args, **kwargs):" + chr(10)
            + "    return " + private + "(self, *args, **kwargs)" + chr(10)
        )
    parts = []
    for index, name in enumerate(names):
        # **builder 把"没有默认值"填成 None** ✅（defaults 与 names 等长 ✅）
        node = defaults[index] if index < len(defaults) else None
        if node is None:
            parts.append(name)
            continue
        if node.kind != "const":
            return (
                "def " + tb_name + "(self, *args, **kwargs):" + chr(10)
                + "    return " + private + "(self, *args, **kwargs)" + chr(10)
            )
        parts.append(name + "=" + repr(node.get("value")))
    # 关键字参数在这里会被绑到跳板的同名参数上 ✅ -> 再按位置传下去 ✅（等价 ✅）
    forwarded = ", ".join(names)
    return (
        "def " + tb_name + "(" + ", ".join(parts) + "):" + chr(10)
        + "    return " + private + "(" + forwarded + ")" + chr(10)
    )


def trampoline_factory_source(factory: str, tb_name: str, params) -> str:
    """**工厂版跳板** ✅ —— 被装饰的函数以**参数**传进来 ✅，不按名字查 globals ✅（#129 ✅）。

    为什么必须这样 ✅：跳板是**普通 Python 函数** ✅，它引用别的名字时查的是
    `__globals__`（= 模块字典）✅ —— 于是那个私有名只能留在模块命名空间里 ✅。
    改成"把函数当参数传"之后 ✅，私有名可以彻底删掉 ✅。
    """
    nl = chr(10)
    names = list(params.get("names", []))
    defaults = list(params.get("defaults", []))
    generic = (
        "    def " + tb_name + "(self, *args, **kwargs):" + nl
        + "        return _crft_fn(self, *args, **kwargs)" + nl
    )
    if params.get("vararg") or params.get("kwarg") or params.get("kwonly"):
        return "def " + factory + "(_crft_fn):" + nl + generic + "    return " + tb_name + nl
    parts = []
    for index, name in enumerate(names):
        node = defaults[index] if index < len(defaults) else None
        if node is None:
            parts.append(name)
            continue
        if node.kind != "const":
            return "def " + factory + "(_crft_fn):" + nl + generic + "    return " + tb_name + nl
        parts.append(name + "=" + repr(node.get("value")))
    forwarded = ", ".join(names)
    body = (
        "    def " + tb_name + "(" + ", ".join(parts) + "):" + nl
        + "        return _crft_fn(" + forwarded + ")" + nl
    )
    return "def " + factory + "(_crft_fn):" + nl + body + "    return " + tb_name + nl


def method_doc(name: str, meta) -> str:
    """CPython 的 ml_doc 约定 ✅：文本签名 + 分隔符 + 文档 ✅。"""
    if not meta:
        return ""
    doc = meta.get("doc") or ""
    sig = meta.get("sig") or ""
    if sig:
        # **名字前缀是硬要求** ✅：CPython 先比对 doc[:len(name)] == name 且紧跟 "(" ✅
        # 少了名字 -> 解析失败 ✅ -> __text_signature__ 为 None 且 __doc__ 变成整串 ✅（实测 ✅）
        # 分隔符是 "\n--\n\n" ✅ -> __text_signature__ 与 __doc__ 各归各位 ✅
        return name + sig + chr(10) + "--" + chr(10) + chr(10) + doc
    return doc


class ConstantPool:
    """**模块级常量池** ✅ —— 每个字面量只创建一次 ✅。

    不建池的话 ✅：循环里每轮都 `PyLong_FromLongLong(2)` / `PyUnicode_FromString(...)` ✅ ——
    纯开销 ✅（CPython 解释器是直接把常量从 co_consts 里 LOAD_CONST ✅）。
    池化之后 ✅：常量在模块初始化时建一次 ✅，用的时候只 `Py_INCREF` ✅。
    """

    def __init__(self):
        self.entries = []          # [(C 变量名, 值)]
        self.index = {}            # (类型名, 值) -> C 变量名

    def ref(self, value) -> str:
        # **类型进键** ✅ —— True / 1 / 1.0 是三个不同的常量 ✅
        key = (type(value).__name__, value)
        name = self.index.get(key)
        if name is not None:
            return name
        name = "crft_c" + str(len(self.entries))
        self.index[key] = name
        self.entries.append((name, value))
        return name

    def adopt(self, other) -> None:
        """把另一个池的常量并进来 ✅（多个生成器共用一个模块 ✅）。"""
        for _name, value in getattr(other, "entries", []):
            self.ref(value)


def emit_pool_statics(out: list, pool) -> None:
    """常量池的**静态声明** ✅（翻译单元级 ✅ —— 所有函数共享 ✅）。

    **插到 `#include` 之后** ✅ —— 声明必须在文件作用域 ✅，
    而且类型 `PyObject` 要先由 `Python.h` 声明 ✅（插在开头会 C2143 ✅ 实测 ✅）。
    """
    if pool is None or not pool.entries:
        return
    decls = [""]
    for name, _value in pool.entries:
        decls.append("static PyObject *" + name + " = NULL;")
    index = 0
    for i, line in enumerate(out):
        if line.startswith("#include"):
            index = i + 1
    out[index:index] = decls


def emit_pool_init(out: list, pool, indent: str = "    ") -> None:
    """常量池的**初始化** ✅（模块 init 里执行一次 ✅）。"""
    if pool is None or not pool.entries:
        return
    for name, value in pool.entries:
        out.append(indent + name + " = " + const_expr(value) + ";")
        out.append(indent + "if (" + name + " == NULL) return -1;")


def generate_generator_function(gen: FunctionGen) -> str:
    """**生成器函数**（第 41~42 轮）：结构体 + resume 状态机 + 迭代器协议 + 工厂。

    关键设计：`local_var` / `int_iv` / `int_ib` / `new_helper` 在生成器模式下都返回**结构体槽位**
    （`gen->gN`）—— 于是已有的语句/表达式发射器**一行都不用改**，局部变量天然跨 `yield` 存活。
    只支持"不跨 `yield` 的 try/with"（driver 侧校验），其余形状一律诚实回退。
    """
    nl = chr(10)
    name = c_ident(gen.func_name)
    struct = "crft_gen_" + name
    order = list(getattr(gen, "gen_slot_order", []))
    out = []
    out.append("/* 生成器：" + gen.func_name + " */")
    out.append("typedef struct {")
    out.append("    PyObject_HEAD")
    out.append("    int state;")
    out.append("    int closing;   /* close() 正在注入 GeneratorExit */")
    out.append("    PyObject *deleg;   /* `yield from` 正在委托的迭代器（close 时要关掉） */")
    out.append("    PyObject *retval;  /* `return x` 的值（转成 StopIteration.value） */")
    out.append("    PyObject *sendval; /* 驱动方 send(v) 送进来的值（`await` 要喂给子迭代器） */")
    out.append("    int anext;         /* 本对象是 async 生成器，且当前是 __anext__ 驱动 */")
    # **try / with 帧栈也要跨 `yield` 存活**（第 46 轮）：挂起前存进结构体，恢复时搬回来。
    out.append("    int try_n;")
    out.append("    int try_idx[" + str(MAX_TRY_DEPTH) + "];")
    out.append("    PyObject *try_types[" + str(MAX_TRY_DEPTH) + "][" + str(MAX_TRY_HANDLERS) + "];")
    out.append("    int try_nh[" + str(MAX_TRY_DEPTH) + "];")
    out.append("    PyObject *with_mgr[" + str(MAX_TRY_DEPTH) + "];")
    for index, key in enumerate(order):
        if key.startswith("iv_"):
            out.append("    long long g" + str(index) + ";")
        elif key.startswith("ib_"):
            out.append("    int g" + str(index) + ";")
        else:
            out.append("    PyObject *g" + str(index) + ";")
    out.append("} " + struct + ";")
    out.append("")
    # ---- resume：状态机本体 ----
    decls = []
    for tmp in gen.tmp_names:
        decls.append("    PyObject *" + tmp + " = NULL;")
    for helper in gen.helper_names:
        decls.append("    PyObject *" + helper + " = NULL;")
    for int_helper in gen.int_helpers:
        decls.append("    int " + int_helper + " = 0;")
    for int64_helper in getattr(gen, "int64_helpers", []):
        decls.append("    long long " + int64_helper + " = 0;")
    for ref in sorted(gen.declared_attrs):
        decls.append("    static PyObject *" + ref + " = NULL;")
    out.append("static PyObject *" + struct + "_resume(" + struct + " *gen) {")
    out.extend(decls)
    # **标准声明块**（与普通函数一致）：循环/try/with 的落地代码要引用这些名字
    out.append("    PyObject *crft_vargs[" + str(MAX_VECTORCALL_ARGS + 1) + "];")
    out.append("    PyObject *crft_kwnames = NULL;")
    out.append("    PyObject *crft_mname = NULL;")
    out.append("    PyObject *crft_prev_et = NULL, *crft_prev_ev = NULL, *crft_prev_etb = NULL;")
    out.append("    int crft_try_n = 0;")
    out.append("    int crft_try_idx[" + str(MAX_TRY_DEPTH) + "];")
    out.append("    PyObject *crft_try_types[" + str(MAX_TRY_DEPTH) + "][" + str(MAX_TRY_HANDLERS) + "];")
    out.append("    int crft_try_nh[" + str(MAX_TRY_DEPTH) + "];")
    out.append("    PyObject *crft_with_mgr[" + str(MAX_TRY_DEPTH) + "] = { NULL };")
    # **恢复 try/with 帧栈**（第一次调用时结构体是零初始化的，搬回来也只是全 0）
    out.append("    crft_try_n = gen->try_n;")
    out.append("    memcpy(crft_try_idx, gen->try_idx, sizeof(crft_try_idx));")
    out.append("    memcpy(crft_try_types, gen->try_types, sizeof(crft_try_types));")
    out.append("    memcpy(crft_try_nh, gen->try_nh, sizeof(crft_try_nh));")
    out.append("    memcpy(crft_with_mgr, gen->with_mgr, sizeof(crft_with_mgr));")
    out.append("    if (!gen->closing && PyErr_Occurred()) goto crft_error;   /* throw() 注入 */")
    out.append("    if (gen->closing) {")
    out.append("        /* `close()`：在挂起点注入 GeneratorExit -> 走正常异常分派（finally / with 会被执行） */")
    out.append("        PyErr_SetNone(PyExc_GeneratorExit);")
    out.append("        goto crft_error;")
    out.append("    }")
    out.append("    switch (gen->state) {")
    out.append("    case 0: break;")
    for index, label in enumerate(gen.resume_labels, start=1):
        out.append("    case " + str(index) + ": goto " + label + ";")
    out.append("    default: return NULL;")
    out.append("    }")
    body_lines = list(gen.lines[gen.binding_end:])
    # **异常分派**（第 44 轮）：`try`/`with` 的 handler 分派必须放在 `crft_error:` 之后，
    # 否则 `goto crft_error` 直接返回 -> 异常绕过 except（实测：生成器里的 try 不生效）。
    # `emit_try_handlers()` 会自己收尾到 `crft_no_match:` -> `goto crft_error`（此时栈已空）。
    handlers = gen.emit_try_handlers() if (gen.try_blocks or gen.with_blocks or gen.finally_all) else []
    for line in body_lines:
        out.append(line)
    out.append("    gen->state = -1;   /* 结束：之后再 next() 就是 StopIteration */")
    out.append("    return NULL;")
    if handlers:
        out.append("crft_error:")
        out.extend(handlers)
    else:
        out.append("crft_error:")
    out.append("    if (crft_gen_exit() != NULL && PyErr_ExceptionMatches(crft_gen_exit())) {")
    out.append("        PyErr_Clear();   /* `return x` -> 正常结束（retval 由 _next 翻成 StopIteration） */")
    out.append("    }")
    out.append("    gen->state = -1;   /* 抛过异常/已结束的生成器：之后再 next() 是 StopIteration */")
    out.append("    return NULL;")
    out.append("}")
    out.append("")
    # ---- 迭代器协议 ----
    out.append("static PyObject *" + struct + "_next(PyObject *self) {")
    out.append("    " + struct + " *crft_g = (" + struct + " *)self;")
    out.append("    PyObject *crft_r = " + struct + "_resume(crft_g);")
    out.append("    if (crft_g->anext) {   /* async 生成器：结束要抛 StopAsyncIteration */")
    out.append("        crft_g->anext = 0;")
    out.append("        if (crft_r == NULL && !PyErr_Occurred()) {")
    out.append("            Py_CLEAR(crft_g->retval);")
    out.append("            PyErr_SetNone(PyExc_StopAsyncIteration);")
    out.append("        }")
    out.append("    }")
    out.append("    if (crft_r == NULL && !PyErr_Occurred() && crft_g->retval != NULL) {")
    out.append("        PyErr_SetObject(PyExc_StopIteration, crft_g->retval);   /* StopIteration.value */")
    out.append("        Py_CLEAR(crft_g->retval);")
    out.append("    }")
    out.append("    return crft_r;")
    out.append("}")
    out.append("")
    # **协程协议**（第 50 轮）：`__await__` 返回自己 —— 我们本来就是迭代器，`send/throw/close` 齐全，
    # 所以 `await coro` 的驱动方按迭代器协议推就行。
    out.append("static PyObject *" + struct + "_await(PyObject *self) {")
    out.append("    Py_INCREF(self);")
    out.append("    return self;")
    out.append("}")
    out.append("")
    if getattr(gen, "is_asyncgen", False):
        # **async 生成器**（第 58 轮）：`__aiter__` 返回自己；`__anext__` 把"取下一个值"
        # 变成一个可 await 的对象 —— 我们直接返回自己（它是迭代器 + 有 `am_await`），
        # 靠 `anext` 标志让 `_next` 在结束时抛 `StopAsyncIteration`。
        out.append("static PyObject *" + struct + "_aiter(PyObject *self) {")
        out.append("    Py_INCREF(self);")
        out.append("    return self;")
        out.append("}")
        out.append("")
        out.append("static PyObject *" + struct + "_anext(PyObject *self) {")
        out.append("    ((" + struct + " *)self)->anext = 1;")
        out.append("    Py_INCREF(self);")
        out.append("    return self;   /* awaitable: next item */")
        out.append("}")
        out.append("")
    out.append("static PyObject *" + struct + "_iter(PyObject *self) {")
    out.append("    Py_INCREF(self);")
    out.append("    return self;")
    out.append("}")
    out.append("")
    out.append("static void " + struct + "_dealloc(PyObject *self) {")
    out.append("    Py_CLEAR(((" + struct + " *)self)->deleg);")
    out.append("    for (int crft_i = 0; crft_i < " + str(MAX_TRY_DEPTH) + "; crft_i++) {")
    out.append("        Py_CLEAR(((" + struct + " *)self)->with_mgr[crft_i]);")
    out.append("        for (int crft_j = 0; crft_j < " + str(MAX_TRY_HANDLERS) + "; crft_j++) {")
    out.append("            Py_CLEAR(((" + struct + " *)self)->try_types[crft_i][crft_j]);")
    out.append("        }")
    out.append("    }")
    for index, key in enumerate(order):
        if key.startswith("iv_") or key.startswith("ib_"):
            continue
        out.append("    Py_XDECREF(((" + struct + " *)self)->g" + str(index) + ");")
    out.append("    Py_TYPE(self)->tp_free(self);")
    out.append("}")
    out.append("")
    # ---- 协议方法：close / throw / send（第 45 轮） ----
    # 我们支持的子集里 **没有任何代码能捕获挂起点抛进来的异常**（跨 yield 的 try/with 一律回退），
    # 因此这三个方法在语义上都退化成"结束生成器 + 清理槽位"，与 CPython 完全一致。
    clear_slots = ["    Py_CLEAR(((" + struct + " *)self)->g" + str(index) + ");"
                   for index, key in enumerate(order)
                   if not (key.startswith("iv_") or key.startswith("ib_"))]
    out.append("static PyObject *" + struct + "_close(PyObject *self) {")
    out.append("    " + struct + " *crft_self = (" + struct + " *)self;")
    out.append("    if (crft_self->state < 0) { Py_RETURN_NONE; }   /* 已结束：幂等 */")
    # **在挂起点注入 GeneratorExit**：真正执行 `finally` / `with.__exit__`，
    # 而不是直接把槽位丢掉（那会静默跳过清理代码）。
    # **`yield from` 的委托对象也要关**（它的 `finally` 才跑得起来）
    out.append("    if (crft_self->deleg != NULL) {")
    out.append("        PyObject *crft_d = crft_self->deleg;")
    out.append("        crft_self->deleg = NULL;")
    out.append("        PyObject *crft_dc = PyObject_CallMethod(crft_d, \"close\", NULL);")
    out.append("        Py_DECREF(crft_d);")
    out.append("        if (crft_dc == NULL) return NULL;")
    out.append("        Py_DECREF(crft_dc);")
    out.append("    }")
    out.append("    crft_self->closing = 1;")
    out.append("    PyObject *crft_r = " + struct + "_resume(crft_self);")
    out.append("    crft_self->closing = 0;")
    out.append("    if (crft_r != NULL && crft_r != Py_None) {")
    out.append("        Py_DECREF(crft_r);")
    out.append("        PyErr_SetString(PyExc_RuntimeError, \"generator ignored GeneratorExit\");")
    out.append("        return NULL;")
    out.append("    }")
    out.append("    Py_XDECREF(crft_r);")
    out.append("    if (PyErr_Occurred()) {")
    out.append("        if (PyErr_ExceptionMatches(PyExc_GeneratorExit) || PyErr_ExceptionMatches(PyExc_StopIteration)) {")
    out.append("            PyErr_Clear();")
    out.append("        } else {")
    out.append("            return NULL;   /* 清理代码自己抛了别的异常 -> 交给调用方 */")
    out.append("        }")
    out.append("    }")
    out.append("    Py_CLEAR(crft_self->retval);   /* close 不算 normal return */")
    out.append("    crft_self->state = -1;")
    out.extend(clear_slots)
    out.append("    Py_RETURN_NONE;")
    out.append("}")
    out.append("")
    out.append("static PyObject *" + struct + "_throw(PyObject *self, PyObject *args) {")
    out.append("    PyObject *crft_typ = NULL, *crft_val = NULL, *crft_tb = NULL;")
    out.append("    if (!PyArg_ParseTuple(args, \"O|OO:throw\", &crft_typ, &crft_val, &crft_tb)) return NULL;")
    # **不要在这里把生成器置成结束**：挂起的生成器要在挂起点注入异常（第 46 轮）
    # **三种调用形式**（`throw(t)` / `throw(t, v)` / `throw(t, v, tb)`）+ 类/实例都收：
    # 用 `PyErr_SetObject`（它自己会规范化），实例形式按 CPython 的规矩取 `type(obj), obj`。
    out.append("    if (crft_val == NULL) {")
    out.append("        if (PyExceptionClass_Check(crft_typ)) {")
    out.append("            PyErr_SetNone(crft_typ);")
    out.append("        } else {")
    out.append("            PyErr_SetObject((PyObject *)Py_TYPE(crft_typ), crft_typ);")
    out.append("        }")
    out.append("    } else {")
    out.append("        PyErr_SetObject(crft_typ, crft_val);")
    out.append("    }")
    out.append("    if (crft_tb != NULL) {")
    out.append("        PyObject *crft_t = NULL, *crft_v = NULL, *crft_b = NULL;")
    out.append("        PyErr_Fetch(&crft_t, &crft_v, &crft_b);")
    out.append("        Py_XDECREF(crft_b);")
    out.append("        PyErr_Restore(crft_t, crft_v, Py_NewRef(crft_tb));")
    out.append("    }")
    # 已结束的生成器：异常直接抛给调用方
    out.append("    if (((" + struct + " *)self)->state < 0) return NULL;")
    # 挂起中：**在挂起点注入异常** —— resume 入口看到 pending 异常就 `goto crft_error`，
    # 于是 `except` / `finally` / `with.__exit__` 都按正常异常路径执行（与 CPython 一致）。
    out.append("    PyObject *crft_r = " + struct + "_resume((" + struct + " *)self);")
    out.append("    if (crft_r == NULL && !PyErr_Occurred()) {")
    out.append("        PyErr_SetNone(PyExc_StopIteration);   /* 捕获后跑完 -> 生成器结束 */")
    out.append("        return NULL;")
    out.append("    }")
    out.append("    return crft_r;")
    out.append("}")
    out.append("")
    out.append("static PyObject *" + struct + "_send(PyObject *self, PyObject *arg) {")
    out.append("    " + struct + " *crft_g = (" + struct + " *)self;")
    out.append("    if (crft_g->state == 0 && arg != Py_None) {")
    out.append("        PyErr_SetString(PyExc_TypeError, \"can't send non-None value to a just-started generator\");")
    out.append("        return NULL;")
    out.append("    }")
    # **把值存起来**：协程里 `await` 要把它喂给子迭代器（没有 await 时它只是被丢弃）
    out.append("    Py_XSETREF(crft_g->sendval, Py_NewRef(arg));")
    out.append("    return " + struct + "_next(self);")
    out.append("}")
    out.append("")
    out.append("static PyMethodDef " + struct + "_methods[] = {")
    out.append("    {\"close\", (PyCFunction)" + struct + "_close, METH_NOARGS, \"close()\"},")
    out.append("    {\"throw\", (PyCFunction)" + struct + "_throw, METH_VARARGS, \"throw(typ[, val[, tb]])\"},")
    out.append("    {\"send\", (PyCFunction)" + struct + "_send, METH_O, \"send(value)\"},")
    if getattr(gen, "is_asyncgen", False):
        out.append("    {\"__aiter__\", (PyCFunction)" + struct + "_aiter, METH_NOARGS, \"__aiter__\"},")
        out.append("    {\"__anext__\", (PyCFunction)" + struct + "_anext, METH_NOARGS, \"__anext__\"},")
        out.append("    {\"athrow\", (PyCFunction)" + struct + "_throw, METH_VARARGS, \"athrow(...)\"},")
        out.append("    {\"aclose\", (PyCFunction)" + struct + "_close, METH_NOARGS, \"aclose()\"},")
    elif getattr(gen, "is_async", False):
        out.append("    {\"__await__\", (PyCFunction)" + struct + "_await, METH_NOARGS, \"__await__\"},")
    out.append("    {NULL, NULL, 0, NULL}")
    out.append("};")
    out.append("")
    out.append("static PyType_Slot " + struct + "_slots[] = {")
    out.append("    {Py_tp_dealloc, (void *)" + struct + "_dealloc},")
    out.append("    {Py_tp_iter, (void *)" + struct + "_iter},")
    out.append("    {Py_tp_iternext, (void *)" + struct + "_next},")
    out.append("    {Py_tp_methods, (void *)" + struct + "_methods},")
    if getattr(gen, "is_asyncgen", False):
        out.append("    {Py_am_aiter, (void *)" + struct + "_aiter},")
        out.append("    {Py_am_anext, (void *)" + struct + "_anext},")
    elif getattr(gen, "is_async", False):
        # **`await x` 查的是 `tp_as_async->am_await`**（不是 `tp_methods` 里的 `__await__`）——
        # 纯 C 类型必须显式给这个槽位，否则 CPython 报 "object can't be awaited"（实测）。
        out.append("    {Py_am_await, (void *)" + struct + "_await},")
    out.append("    {0, NULL}")
    out.append("};")
    out.append("")
    out.append("static PyType_Spec " + struct + "_spec = {")
    out.append("    " + c_string(str(getattr(gen, "module_name", "")) + "." + gen.func_name
                                     + ("<coro>" if getattr(gen, "is_async", False) else "<gen>")) + ",")
    out.append("    sizeof(" + struct + "), 0,")
    out.append("    Py_TPFLAGS_DEFAULT,")
    out.append("    " + struct + "_slots")
    out.append("};")
    out.append("")
    # ---- 工厂：查参数 -> 分配实例 -> 绑定参数到槽位 -> 返回（**函数体不执行**） ----
    out.append("static PyObject *crft_fn_" + name + "(PyObject *self, PyObject *args, PyObject *kwargs) {")
    out.append("    static PyTypeObject *crft_type = NULL;")
    out.append("    " + struct + " *gen = NULL;")
    # `crft_kw` / `crft_kwv` 由**参数绑定块自己声明**（重复声明会 C2374），这里不再补。
    for int_helper in gen.int_helpers:
        out.append("    int " + int_helper + " = 0;")
    for int64_helper in getattr(gen, "int64_helpers", []):
        out.append("    long long " + int64_helper + " = 0;")
    for tmp in gen.tmp_names:
        out.append("    PyObject *" + tmp + " = NULL;")
    out.append("    (void)self;")
    out.append("    if (crft_type == NULL) {")
    out.append("        crft_type = (PyTypeObject *)PyType_FromSpec(&" + struct + "_spec);")
    out.append("        if (crft_type == NULL) return NULL;")
    out.append("    }")
    out.append("    gen = (" + struct + " *)crft_type->tp_alloc(crft_type, 0);")
    out.append("    if (gen == NULL) return NULL;")
    out.append("    gen->state = 0;")
    # **参数绑定**：与普通函数同一套代码，写进 `gen->gN` 槽位
    for line in gen.lines[:gen.binding_end]:
        out.append(line)
    out.append("    return (PyObject *)gen;")
    out.append("crft_error:")
    out.append("    Py_XDECREF(gen);")
    out.append("    Py_XDECREF(crft_kw);")
    out.append("    return NULL;")
    out.append("}")
    return nl.join(out)

def generate_function(gen: FunctionGen) -> str:
    """生成一个函数的完整 C 代码 ✅。"""
    if getattr(gen, "gen_mode", False):
        return generate_generator_function(gen)
    nl = chr(10)
    body = nl.join(gen.lines)
    decls = []
    for name in sorted(gen.scope.locals_):
        decls.append("    PyObject *" + c_ident(name) + " = NULL;")
    # **每个临时变量都要单独初始化** ✅ ——
    # 写成 `PyObject *a, *b = NULL;` ✅ 只有最后一个被初始化 ✅ 其余是**野指针** ✅
    # → 清理时 Py_XDECREF(野指针 ✅) → **访问违例** ✅（实测 ✅）。
    for name in gen.tmp_names:
        decls.append("    PyObject *" + name + " = NULL;")
    for name in gen.helper_names:
        decls.append("    PyObject *" + name + " = NULL;")
    for name in gen.int_helpers:
        decls.append("    int " + name + " = 0;")
    for name in getattr(gen, "int64_helpers", []):
        decls.append("    long long " + name + " = 0;")
    if getattr(gen, "needs_cur_exc", False):
        decls.append("    PyObject *crft_cur_exc = NULL;")
    # **向量调用的暂存** ✅（每个函数一份 ✅ —— 避免重复声明 ✅ ✅）
    decls.append("    PyObject *crft_vargs[" + str(MAX_VECTORCALL_ARGS + 1) + "];")
    decls.append("    PyObject *crft_kwnames = NULL;")
    decls.append("    PyObject *crft_mname = NULL;")
    # **try 栈** ✅（每个函数一份 ✅ —— try/except 的实现状态 ✅ ✅）
    decls.append("    PyObject *crft_prev_et = NULL, *crft_prev_ev = NULL, *crft_prev_etb = NULL;")
    decls.append("    int crft_try_n = 0;")
    decls.append("    int crft_try_idx[" + str(MAX_TRY_DEPTH) + "];")
    decls.append("    PyObject *crft_try_types[" + str(MAX_TRY_DEPTH) + "][" + str(MAX_TRY_HANDLERS) + "];")
    decls.append("    int crft_try_nh[" + str(MAX_TRY_DEPTH) + "];")
    decls.append("    PyObject *crft_with_mgr[" + str(MAX_TRY_DEPTH) + "] = { NULL };")
    # **interned 属性名** ✅ —— 必须声明在函数顶部 ✅（块内声明在别的分支不可见 ✅ ✅）
    for ref in sorted(gen.declared_attrs):
        decls.append("    static PyObject *" + ref + " = NULL;")
    for _stup in getattr(gen, "static_tuples", []):
        decls.append("    static PyObject *" + _stup + " = NULL;")
    cleanup = []
    # **crft_kwv 是借用引用** ✅（PyDict_GetItemWithError ✅）—— **不能 DECREF** ✅
    # （多 DECREF 一次 ✅ → 提前释放 ✅ → 后续 use-after-free ✅ → 访问违例 ✅）
    # **`crft_shifted` 只在方法描述符模式（`base=1`）里声明** ✅ —— 无条件清理会引用**未声明变量** ✅
    # （实测：`pip._vendor.pygments.lexers.python` ✅ `C2065` ✅）。
    if getattr(gen, "used_shifted", False):
        cleanup.append("    Py_XDECREF(crft_shifted);")
    cleanup.append("    Py_XDECREF(crft_kw);")
    for name in sorted(gen.scope.locals_):
        cleanup.append("    Py_XDECREF(" + c_ident(name) + ");")
    for name in gen.helper_names:
        cleanup.append("    Py_XDECREF(" + name + ");")
    for name in gen.tmp_names:
        cleanup.append("    Py_XDECREF(" + name + ");")
    lines = []
    if bool(getattr(gen, "fastcall", False)):
        # **`METH_FASTCALL`** ✅（#189 ✅）—— 简单函数用它 ✅：CPython 直接把参数**栈**给进来 ✅
        # -> **快路径不建 tuple** ✅（每次调用省一次分配 ✅）；慢路径把协议**还原**成 tuple/dict ✅，
        # 复用下面**同一套绑定代码** ✅（关键字/报错语义完全不变 ✅）。
        lines.append("static PyObject *crft_fn_" + c_ident(gen.func_name)
                     + "(PyObject *self, PyObject *const *crft_fa, Py_ssize_t crft_fnn, PyObject *crft_fk) {")
        lines.append("    PyObject *result = NULL;")
        lines.append("    PyObject *args = NULL;")
        lines.append("    PyObject *kwargs = NULL;")
        _fpos = gen.fast_positional()
        # **必须在声明块之后** ✅（v_xxx 要先声明 ✅）；前两条是绑定块"搬上来"的声明 ✅
        _prologue = ["    PyObject *crft_kw = NULL;", "    PyObject *crft_kwv = NULL;"]
        if getattr(gen, "bound_label", ""):
            _prologue.append("    if (crft_fk == NULL && crft_fnn == " + str(len(_fpos)) + ") {")
            for _i, _p in enumerate(_fpos):
                _var = c_ident(_p)
                _prologue.append("        " + _var + " = crft_fa[" + str(_i) + "];")
                _prologue.append("        Py_INCREF(" + _var + ");")
            _prologue.append("        goto " + gen.bound_label + ";")
            _prologue.append("    }")
        _prologue.append("    args = PyTuple_New(crft_fnn);")
        _prologue.append("    if (args == NULL) goto crft_error;")
        _prologue.append("    for (Py_ssize_t crft_i = 0; crft_i < crft_fnn; crft_i++) {")
        _prologue.append("        PyObject *crft_v = crft_fa[crft_i];")
        _prologue.append("        Py_INCREF(crft_v);")
        _prologue.append("        PyTuple_SET_ITEM(args, crft_i, crft_v);")
        _prologue.append("    }")
        _prologue.append("    if (crft_fk != NULL && PyTuple_GET_SIZE(crft_fk) > 0) {")
        _prologue.append("        kwargs = PyDict_New();")
        _prologue.append("        if (kwargs == NULL) goto crft_error;")
        _prologue.append("        for (Py_ssize_t crft_i = 0; crft_i < PyTuple_GET_SIZE(crft_fk); crft_i++) {")
        _prologue.append("            if (PyDict_SetItem(kwargs, PyTuple_GET_ITEM(crft_fk, crft_i), crft_fa[crft_fnn + crft_i]) < 0) goto crft_error;")
        _prologue.append("        }")
        _prologue.append("    }")
    else:
        lines.append("static PyObject *crft_fn_" + c_ident(gen.func_name) + "(PyObject *self, PyObject *args, PyObject *kwargs) {")
        lines.append("    PyObject *result = NULL;")
    lines.extend(decls)
    if bool(getattr(gen, "fastcall", False)):
        lines.extend(_prologue)
    lines.append(body)
    lines.append("    result = Py_NewRef(Py_None);")
    lines.append("    goto crft_unwind;")
    lines.append("crft_error:")
    lines.extend(gen.emit_try_handlers())
    # **未捕获异常** ✅ 才补 AOT 位置提示 ✅（已捕获的走 handler ✅ 不加 ✅）。
    _where_name = getattr(gen, "module_name", "") or ""
    if _where_name and gen.func_name and not str(gen.func_name).startswith("_crft"):
        lines.append("    if (PyErr_Occurred()) crft_annotate_exc(" + c_string(_where_name + ":" + str(gen.func_name)) + ");")
    lines.append("    result = NULL;")
    lines.append("    goto crft_done;")
    lines.append("crft_unwind:")
    if getattr(gen, "needs_unwind", False):
        lines.extend(gen.emit_unwind_code())
    else:
        # **一次都没压过帧** -> 退栈段是死代码（每个函数省 ~12 行 C）
        lines.append("    ;")
    lines.append("crft_done:")
    lines.extend(cleanup)
    lines.append("    return result;")
    lines.append("}")
    return nl.join(lines)

def module_body_parts(gen: FunctionGen):
    """模块级语句 -> (声明, 语句, 清理) ✅。"""
    nl = chr(10)
    decls = []
    for name in gen.tmp_names:
        decls.append("    PyObject *" + name + " = NULL;")
    for name in gen.helper_names:
        decls.append("    PyObject *" + name + " = NULL;")
    for name in gen.int_helpers:
        decls.append("    int " + name + " = 0;")
    for name in getattr(gen, "int64_helpers", []):
        decls.append("    long long " + name + " = 0;")
    if getattr(gen, "needs_cur_exc", False):
        decls.append("    PyObject *crft_cur_exc = NULL;")
    # **向量调用的暂存** ✅（每个函数一份 ✅ —— 避免重复声明 ✅ ✅）
    decls.append("    PyObject *crft_vargs[" + str(MAX_VECTORCALL_ARGS + 1) + "];")
    decls.append("    PyObject *crft_kwnames = NULL;")
    decls.append("    PyObject *crft_mname = NULL;")
    # **try 栈** ✅（每个函数一份 ✅ —— try/except 的实现状态 ✅ ✅）
    decls.append("    PyObject *crft_prev_et = NULL, *crft_prev_ev = NULL, *crft_prev_etb = NULL;")
    decls.append("    int crft_try_n = 0;")
    decls.append("    int crft_try_idx[" + str(MAX_TRY_DEPTH) + "];")
    decls.append("    PyObject *crft_try_types[" + str(MAX_TRY_DEPTH) + "][" + str(MAX_TRY_HANDLERS) + "];")
    decls.append("    int crft_try_nh[" + str(MAX_TRY_DEPTH) + "];")
    decls.append("    PyObject *crft_with_mgr[" + str(MAX_TRY_DEPTH) + "] = { NULL };")
    for ref in sorted(gen.declared_attrs):
        decls.append("    static PyObject *" + ref + " = NULL;")
    cleanup = []
    for name in gen.helper_names:
        cleanup.append("    Py_XDECREF(" + name + ");")
    for name in gen.tmp_names:
        cleanup.append("    Py_XDECREF(" + name + ");")
    return decls, list(gen.lines), cleanup, list(getattr(gen, "stmt_marks", []))




def generate_module_single_phase(module_name: str, init_symbol: str, functions: list,
                                 key_names: list, module_gen=None, alias_init: str | None = None,
                                 fallback_code: dict | None = None, classes: list | None = None,
                                 consts=None, func_meta=None, genexps=None,
                                 decorated_functions=None, source_file="",
                                 fallback_classes=None, class_order=None,
                                 body_marks=None, inline_class_sources=None,
                                 class_factories=None, module_annotations=None,
                                 module_annotation_strings=None) -> str:
    """生成整个模块的 C 代码 ✅ —— **单阶段初始化** ✅（与 Cython 一致 ✅）。

    **为什么单阶段** ✅：
    - CPython 的 `PyModuleDef_Init()` 返回**模块对象** ✅（不是 def 指针 ✅）——
      stub 的多阶段判定 `mod->ob_type == PyModuleDef_Type` ✅ 对它不成立 ✅；
    - 单阶段下 init 直接返回模块 ✅ → stub 的单阶段路径 ✅ → 模块体在 init 里已执行 ✅；
    - 代价：模块体**只能执行一次** ✅ → bootstrap **不要**再调 `exec_def` ✅。
    """
    # **必须在生成模块体之前设好** ✅ —— 模块体在 `module_body_parts` 里就地生成 ✅
    if module_gen is not None and inline_class_sources:
        module_gen.inline_class_sources = dict(inline_class_sources)
    nl = chr(10)
    q = chr(34)
    out = []
    out.append("/* 由 crft AOT 编译器生成 —— 请勿手改 ✅ */")
    out.append("#include <Python.h>")
    out.append("#include " + q + "crft_runtime.h" + q)
    pass


    out.append("")
    out.append("static PyObject *crft_globals = NULL;")
    out.append("static PyObject *crft_helper_ns = NULL;")
    out.append("static PyObject *crft_builtins = NULL;")
    out.append("static PyObject *crft_builtins_module = NULL;")
    out.append("")
    for key in sorted(set(key_names)):
        out.append("static PyObject *crft_key_" + c_ident(key) + " = NULL;")
    out.append("")
    # **代码生成覆盖所有函数** ✅（含类方法 ✅ —— 它们的 C 代码要有 ✅）
    all_gens = list(functions)
    for cls in (classes or []):
        for _method_name, gen in cls.get("methods", []):
            all_gens.append(gen)
    for gen in all_gens:
        gen.module_name = module_name
        out.append(generate_function(gen))
        out.append("")
    out.append("static PyMethodDef crft_methods[] = {")
    _internal_prefixes = ("_crft_", "crft_")
    internal_gens = [g for g in functions if g.func_name.startswith(_internal_prefixes)]
    public_gens = [g for g in functions if not g.func_name.startswith(_internal_prefixes)]
    for gen in functions:
        cast = "(PyCFunction)(void(*)(void))crft_fn_" + c_ident(gen.func_name)
        # **元数据保真** ✅：ml_doc 带文本签名 + 文档 ✅（inspect.signature 可用 ✅）
        _doc = method_doc(gen.func_name, (func_meta or {}).get(gen.func_name))
        _flags = "METH_FASTCALL | METH_KEYWORDS" if bool(getattr(gen, "fastcall", False)) else "METH_VARARGS | METH_KEYWORDS"
        out.append("    {" + q + gen.func_name + q + ", " + cast + ", " + _flags + ", " + c_string(_doc) + "},")
    out.append("    {NULL, NULL, 0, NULL}")
    out.append("};")
    out.append("")
    # --- 模块体 ✅（在 init 里执行一次 ✅）---
    out.append("static int crft_run_body(PyObject *m) {")
    # **常量池初始化** ✅（模块 init 里只做一次 ✅ —— 函数与模块体都要用 ✅）
    emit_pool_init(out, consts)
    body_decls = []
    body_cleanup = []
    if module_gen is not None:
        body_decls, body_lines, body_cleanup, body_marks = module_body_parts(module_gen)
        out.extend(body_decls)
    out.append("    crft_globals = PyModule_GetDict(m);")
    out.append("    if (crft_globals == NULL) return -1;")
    out.append("    crft_builtins_module = PyImport_AddModule(\"builtins\");")
    out.append("    if (crft_builtins_module == NULL) return -1;")
    out.append("    crft_builtins = PyModule_GetDict(crft_builtins_module);")
    # **内部辅助命名空间** ✅（#129 ✅）—— 生成器辅助 ✅ 跳板 ✅ 类工厂 ✅ 都放这里 ✅
    out.append("    crft_helper_ns = PyDict_New();")
    out.append("    if (crft_helper_ns == NULL) return -1;")
    if internal_gens:
        _names = [_g.func_name for _g in internal_gens]
        out.append("    {")
        out.append("        static const char *const crft_internal_names[] = {" + ", ".join(c_string(_n) for _n in _names) + ", NULL};")
        out.append("        for (int i = 0; crft_internal_names[i] != NULL; i++) {")
        out.append("            PyObject *v = PyDict_GetItemString(crft_globals, crft_internal_names[i]);")
        out.append("            if (v == NULL) continue;")
        out.append("            Py_INCREF(v);")
        out.append("            int rc = PyDict_SetItemString(crft_helper_ns, crft_internal_names[i], v);")
        out.append("            Py_DECREF(v);")
        out.append("            if (rc < 0) return -1;")
        out.append("            if (PyDict_DelItemString(crft_globals, crft_internal_names[i]) < 0) PyErr_Clear();")
        out.append("        }")
        out.append("    }")
    # **闭包工厂**（#410 ✅）：把"带捕获的内层函数"包成**真正的函数对象** ✅，
    # 而不是 `functools.partial` ✅ —— 因为 `functools.wraps` 要给 wrapper 写 `__name__` ✅，
    # partial 不接受属性 ✅（实测 `AttributeError` ✅），函数对象可以 ✅。
    _closure_src = chr(10).join((
        "def _crft_make_closure(fn, cells, name, doc, argnames, dflt_keys=None):",
        "    def wrapper(*args, **kwargs):",
        "        return fn(cells, *args, **kwargs)",
        "    wrapper.__name__ = name",
        "    wrapper.__qualname__ = name",
        "    if doc:",
        "        wrapper.__doc__ = doc",
        "    if argnames:",
        "        import inspect",
        "        # 默认值也进 signature（#459）：默认值在 def 语句处求值后住在 cells 里，",
        "        # 这里按 dflt_keys 取回来当 Parameter.default（没有就是空）。",
        "        _empty = inspect.Parameter.empty",
        "        _params = []",
        "        for _n in argnames:",
        "            _k = (dflt_keys or {}).get(_n)",
        "            _d = _empty",
        "            if _k is not None and cells is not None:",
        "                _d = cells.get(_k, _empty)",
        "            _params.append(inspect.Parameter(_n, inspect.Parameter.POSITIONAL_OR_KEYWORD, default=_d))",
        "        wrapper.__signature__ = inspect.Signature(_params)",
        "    return wrapper",
        "",
        # **PEP 649 的 `__annotate__`**（#460）：3.14 起 `annotationlib.get_annotations()` **优先**读它 ✅，
        # 只设 `__annotations__` 不够 ✅ —— `functools.singledispatch.register(func)` 正是这样读注解 ✅。
        "def _crft_make_annotate(anns):",
        "    def __annotate__(format=1):",
        "        return dict(anns)",
        "    return __annotate__",
        "",
        "def _crft_make_closure0(fn, name, doc, argnames):",
        "    def wrapper(*args, **kwargs):",
        "        return fn(*args, **kwargs)",
        "    wrapper.__name__ = name",
        "    wrapper.__qualname__ = name",
        "    if doc:",
        "        wrapper.__doc__ = doc",
        "    if argnames:",
        "        import inspect",
        "        wrapper.__signature__ = inspect.Signature([",
        "            inspect.Parameter(n, inspect.Parameter.POSITIONAL_OR_KEYWORD)",
        "            for n in argnames",
        "        ])",
        "    return wrapper",
    ))
    out.append("    {")
    out.append("        PyObject *crft_cf = PyRun_String(" + c_string(_closure_src) + ", Py_file_input, crft_globals, crft_helper_ns);")
    out.append("        if (crft_cf == NULL) return -1;")
    out.append("        Py_DECREF(crft_cf);")
    out.append("    }")
    out.append("    if (crft_builtins == NULL) return -1;")
    # **模块字典要有 __builtins__** ✅ —— exec/eval 源码时（回退函数 ✅/跳板 ✅/lambda ✅）
    # CPython 会去 globals 找它 ✅；没有就往上找帧 ✅ -> 没有帧时 `KeyError: '__builtins__'` ✅（实测 ✅）
    out.append("    if (PyDict_SetItemString(crft_globals, \"__builtins__\", crft_builtins) < 0) return -1;")
    # **`__package__`** ✅：相对导入（`from . import x`）要靠它 ✅。
    # 以前模块字典里没有 ✅ -> 回退函数里的相对导入报「相对导入没有包上下文」✅（实测 ✅）。
    _pkg = module_name.rpartition(".")[0]
    out.append("    {")
    out.append("        PyObject *crft_pkg = PyUnicode_FromString(" + c_string(_pkg) + ");")
    out.append("        if (crft_pkg == NULL) return -1;")
    out.append("        if (PyDict_SetItemString(crft_globals, \"__package__\", crft_pkg) < 0) { Py_DECREF(crft_pkg); return -1; }")
    out.append("        Py_DECREF(crft_pkg);")
    out.append("    }")
    if source_file:
        # **`__file__` 保真** ✅ —— 源码路径在编译期就知道 ✅（运行期不去猜 ✅）
        out.append("    {")
        out.append("        PyObject *crft_file = PyUnicode_FromString(" + c_string(source_file) + ");")
        out.append("        if (crft_file == NULL) return -1;")
        out.append("        if (PyDict_SetItemString(crft_globals, \"__file__\", crft_file) < 0) { Py_DECREF(crft_file); return -1; }")
        out.append("        Py_DECREF(crft_file);")
        out.append("    }")
    for key in sorted(set(key_names)):
        out.append("    crft_key_" + c_ident(key) + " = PyUnicode_InternFromString(" + q + key + q + ");")
        out.append("    if (crft_key_" + c_ident(key) + " == NULL) return -1;")
    # **类工厂** ✅（函数里"捕获外层局部"的类 ✅ —— 用工厂函数造出**真闭包** ✅）
    # **模块级注解** ✅ —— 走**模块 globals** 执行 ✅，CPython 会把它们写进模块的
    # `__annotations__` ✅（与源码一致 ✅）。没有注解就不发 ✅。
    # **future 注解** ✅ -> `__annotations__` 放**字符串** ✅（与 CPython 的 PEP 563 语义一致 ✅）
    if module_annotation_strings:
        out.append("    {")
        out.append("        PyObject *crft_anns = PyDict_New();")
        out.append("        if (crft_anns == NULL) return -1;")
        for _name, _src in module_annotation_strings:
            out.append("        {")
            out.append("            PyObject *k = PyUnicode_FromString(" + c_string(_name) + ");")
            out.append("            PyObject *v = PyUnicode_FromString(" + c_string(_src) + ");")
            out.append("            if (k == NULL || v == NULL) { Py_XDECREF(k); Py_XDECREF(v); Py_DECREF(crft_anns); return -1; }")
            out.append("            if (PyDict_SetItem(crft_anns, k, v) < 0) { Py_DECREF(k); Py_DECREF(v); Py_DECREF(crft_anns); return -1; }")
            out.append("            Py_DECREF(k); Py_DECREF(v);")
            out.append("        }")
        out.append("        if (PyDict_SetItemString(crft_globals, \"__annotations__\", crft_anns) < 0) { Py_DECREF(crft_anns); return -1; }")
        out.append("        Py_DECREF(crft_anns);")
        out.append("    }")
    if module_annotations:
        out.append("    {")
        out.append("        PyObject *crft_mann = PyRun_String("
                   + c_string(chr(10).join(module_annotations))
                   + ", Py_file_input, crft_globals, crft_globals);")
        out.append("        if (crft_mann == NULL) return -1;")
        out.append("        Py_DECREF(crft_mann);")
        out.append("    }")
    for _key, factory in (class_factories or {}).items():
        out.append("    {")
        out.append("        PyObject *crft_fac = PyRun_String(" + c_string(factory["source"]) + ", Py_file_input, crft_globals, crft_helper_ns);")
        out.append("        if (crft_fac == NULL) return -1;")
        out.append("        Py_DECREF(crft_fac);")
        out.append("    }")
    # **生成器表达式的辅助函数** ✅ —— 必须在 `crft_globals` 就绪**之后** ✅、
    # 模块体与类创建**之前** ✅（装饰器/模块体都可能用到 ✅）；
    # 放在 globals 之前实测报 "globals must be a real dict" ✅
    for gen_name in sorted(genexps or {}):
        out.append("    {")
        out.append("        PyObject *crft_g = PyRun_String(" + c_string(genexps[gen_name]) + ", Py_file_input, crft_globals, crft_helper_ns);")
        out.append("        if (crft_g == NULL) return -1;")
        out.append("        Py_DECREF(crft_g);")
        out.append("    }")
    # **模块体先跑** ✅ —— 装饰器名往往来自模块体的 import ✅（实测：先套装饰器会 NameError ✅）
    # **模块体 + 类创建：按源码顺序交错** ✅
    # **没有模块体也要建类** ✅（纯函数/类模块很常见 ✅ —— 以前这里把类漏掉了 ✅）
    marks = list(body_marks or [])
    # **只按位置稳定排序** ✅ —— 同一位置（前面没有模块体语句 ✅）的多个类必须保持**源码顺序** ✅
    # （`class Both(Tagged, Other)` 的基类必须先创建 ✅ —— 按元组整体排序会变成字母序 ✅ -> NameError ✅ 实测 ✅）
    order = sorted(class_order or [], key=lambda item: item[0])
    cursor = 0
    if True:
        if module_gen is None:
            body_lines = []
            marks = []
        for (pos, name, is_fallback) in order:
            end = marks[pos - 1] if (pos > 0 and pos - 1 < len(marks)) else (0 if pos == 0 else len(body_lines))
            out.extend(body_lines[cursor:end])
            cursor = end
            if is_fallback:
                for _order, class_source in (fallback_classes or []):
                    if _order and _class_source_name(class_source) == name:
                        out.append("    {")
                        out.append("        PyObject *crft_cls_src = PyRun_String(" + c_string(class_source) + ", Py_file_input, crft_globals, crft_globals);")
                        out.append("        if (crft_cls_src == NULL) return -1;")
                        out.append("        Py_DECREF(crft_cls_src);")
                        out.append("    }")
                        break
            else:
                out.append("    if (crft_make_" + c_ident(name) + "() < 0) return -1;")
        out.extend(body_lines[cursor:])
        # **没被 class_order 覆盖的回退类** ✅（理论上不会有 ✅ —— 保底 ✅）
        covered = {name for (_pos, name, is_fb) in order if is_fb}
        for _order, class_source in (fallback_classes or []):
            if _class_source_name(class_source) in covered:
                continue
            out.append("    {")
            out.append("        PyObject *crft_cls_src = PyRun_String(" + c_string(class_source) + ", Py_file_input, crft_globals, crft_globals);")
            out.append("        if (crft_cls_src == NULL) return -1;")
            out.append("        Py_DECREF(crft_cls_src);")
            out.append("    }")
    # **模块级装饰器** ✅ —— 原生实现已经是模块属性 ✅；造一个 **Python 跳板** ✅
    # （把原生函数绑成私有名 ✅ 避免自引用递归 ✅），套上装饰器 ✅ 再换回公开名 ✅。
    # **只有真的 AOT 了的函数才需要跳板** ✅ —— 回退函数的**源码 exec 已经把装饰器套好了** ✅
    # （再套一次就是双重装饰 ✅）；而且回退函数在这个位置**还没绑进模块字典** ✅
    # -> 查出来是 NULL ✅ -> `crft: decorated function missing` ✅（实测：
    # `pip._vendor.distlib.util` 的 `@contextmanager def tempdir()` ✅ 是生成器 ✅ 走回退 ✅）。
    aot_native_names = {getattr(gen, "func_name", "") for gen in (functions or [])}
    for func_name, decorator_sources in (decorated_functions or []):
        if func_name not in aot_native_names:
            continue
        raw_name = "_crft_raw_" + func_name
        tb_name = "_crft_dtb_" + func_name
        out.append("    {")
        out.append("        PyObject *crft_raw = PyDict_GetItemString(crft_globals, " + c_string(func_name) + ");")
        out.append("        if (crft_raw == NULL) {")
        out.append("            PyErr_SetString(PyExc_NameError, \"crft: decorated function missing\");")
        out.append("            return -1;")
        out.append("        }")
        out.append("        Py_INCREF(crft_raw);")
        # **私有名留在 globals** ✅ —— 跳板是 **Python 函数** ✅，它按名字查 `__globals__` ✅，
        # 所以这些名字必须在模块字典里 ✅（#129 的"装饰器跳板"部分留待下一轮 ✅）。
        # **不再需要私有名** —— 函数对象直接传给工厂 ✅
        pass  # crft_raw 的引用留到工厂调用之后再放
        # **工厂版** ✅：把被装饰函数当参数传 ✅（这样 `_crft_raw_*` 不必留在 globals ✅）
        factory_name = "_crft_mk_" + func_name
        tb_source = trampoline_factory_source(factory_name, tb_name, {"names": [], "vararg": "crft_args", "kwarg": "crft_kw"})
        out.append("        PyObject *crft_tb = PyRun_String(" + c_string(tb_source) + ", Py_file_input, crft_globals, crft_helper_ns);")
        out.append("        if (crft_tb == NULL) return -1;")
        out.append("        Py_DECREF(crft_tb);")
        out.append("        PyObject *crft_fac = PyDict_GetItemString(crft_helper_ns, " + c_string(factory_name) + ");")
        out.append("        if (crft_fac == NULL) return -1;")
        out.append("        PyObject *crft_fn = PyObject_CallOneArg(crft_fac, crft_raw);")
        out.append("        Py_DECREF(crft_raw);")
        out.append("        if (crft_fn == NULL) return -1;")
        # **改回公开名字**（#410 ✅）：跳板函数叫 `_crft_dtb_xxx` ✅，
        # 不修正的话 `functools.wraps(fn)` 会把 `__name__` 抄成这个内部名 ✅（用户看得见 ✅）。
        out.append("        { PyObject *crft_nm = PyUnicode_FromString(" + c_string(func_name) + ");")
        out.append("          if (crft_nm == NULL) { Py_DECREF(crft_fn); return -1; }")
        out.append("          if (PyObject_SetAttrString(crft_fn, \"__name__\", crft_nm) < 0) { Py_DECREF(crft_nm); Py_DECREF(crft_fn); return -1; }")
        out.append("          if (PyObject_SetAttrString(crft_fn, \"__qualname__\", crft_nm) < 0) { Py_DECREF(crft_nm); Py_DECREF(crft_fn); return -1; }")
        out.append("          Py_DECREF(crft_nm); }")
        # **docstring 也带过去**（#411 ✅）：跳板函数是 PyRun_String 建的 ✅ -> `__doc__` 是 None ✅；
        # `functools.wraps` 会把 None 抄进包装函数 ✅ -> 用户在 `help()` / `__doc__` 里看不到文档 ✅。
        _doc_of_func = ((func_meta or {}).get(func_name) or {}).get("doc") or ""
        if _doc_of_func:
            out.append("        { PyObject *crft_doc = PyUnicode_FromStringAndSize(" + c_string(_doc_of_func) + ", " + str(len(_doc_of_func.encode("utf-8"))) + ");")
            out.append("          if (crft_doc == NULL) { Py_DECREF(crft_fn); return -1; }")
            out.append("          if (PyObject_SetAttrString(crft_fn, \"__doc__\", crft_doc) < 0) { Py_DECREF(crft_doc); Py_DECREF(crft_fn); return -1; }")
            out.append("          Py_DECREF(crft_doc); }")
        # **注解 + `__annotate__`**（#460）：且必须在**应用装饰器之前**设好 ✅ ——
        # `functools.singledispatch.register(func)` 在**装饰时**就要读注解 ✅。模块级作用域求值 ✅。
        _anns_of_func = ((func_meta or {}).get(func_name) or {}).get("annotations") or []
        if _anns_of_func:
            out.append("        { PyObject *crft_ann = PyDict_New();")
            out.append("          if (crft_ann == NULL) { Py_DECREF(crft_fn); return -1; }")
            for _pname, _ann_src in _anns_of_func:
                _av = "crft_av_" + c_ident(_pname)
                out.append("          PyObject *" + _av + " = PyRun_String(" + c_string(_ann_src) + ", Py_eval_input, crft_globals, crft_globals);")
                out.append("          if (" + _av + " == NULL) { Py_DECREF(crft_ann); Py_DECREF(crft_fn); return -1; }")
                out.append("          if (PyDict_SetItemString(crft_ann, " + c_string(_pname) + ", " + _av + ") < 0) { Py_DECREF(" + _av + "); Py_DECREF(crft_ann); Py_DECREF(crft_fn); return -1; }")
                out.append("          Py_DECREF(" + _av + ");")
            out.append("          if (PyObject_SetAttrString(crft_fn, \"__annotations__\", crft_ann) < 0) { Py_DECREF(crft_ann); Py_DECREF(crft_fn); return -1; }")
            out.append("          PyObject *crft_af = PyDict_GetItemString(crft_helper_ns, \"_crft_make_annotate\");")
            out.append("          if (crft_af == NULL) { Py_DECREF(crft_ann); Py_DECREF(crft_fn); return -1; }")
            out.append("          PyObject *crft_anno = PyObject_CallOneArg(crft_af, crft_ann);")
            out.append("          Py_DECREF(crft_ann);")
            out.append("          if (crft_anno == NULL) { Py_DECREF(crft_fn); return -1; }")
            out.append("          if (PyObject_SetAttrString(crft_fn, \"__annotate__\", crft_anno) < 0) { Py_DECREF(crft_anno); Py_DECREF(crft_fn); return -1; }")
            out.append("          Py_DECREF(crft_anno); }")
        pass  # crft_raw 的引用留到工厂调用之后再放
        for segment in reversed([s for s in decorator_sources if s]):
            out.append("        {")
            out.append("            PyObject *dec = PyRun_String(" + c_string(segment) + ", Py_eval_input, crft_globals, crft_globals);")
            out.append("            if (dec == NULL) { Py_DECREF(crft_fn); return -1; }")
            out.append("            PyObject *wrapped = PyObject_CallOneArg(dec, crft_fn);")
            out.append("            Py_DECREF(dec);")
            out.append("            if (wrapped == NULL) { Py_DECREF(crft_fn); return -1; }")
            out.append("            Py_DECREF(crft_fn);")
            out.append("            crft_fn = wrapped;")
            out.append("        }")
        out.append("        if (PyDict_SetItemString(crft_globals, " + c_string(func_name) + ", crft_fn) < 0) { Py_DECREF(crft_fn); return -1; }")
        out.append("        Py_DECREF(crft_fn);")
        out.append("    }")
    if module_gen is not None:
        out.extend(body_cleanup)
    out.append("    return 0;")
    if module_gen is not None:
        out.append("crft_error:")
        # **模块级 try/except 的分派** ✅ —— 以前只给**函数**发分派（见 generate_function ✅），
        # **模块体漏了** ✅ -> 模块级 `try: import x except ImportError:` 的异常没人接 ✅
        # -> 整个模块导入失败 ✅（实测：`pip._vendor.rich.pretty` 的 `import attr` ✅）。
        # 必须挂在**错误出口** ✅（放到正常路径里会每句都跑一遍分派 ✅）。
        out.extend(module_gen.emit_try_handlers())
        out.extend(body_cleanup)
        out.append("    return -1;")
    out.append("}")
    out.append("")
    # --- ��� ✅：每类一个方法表 ✅（方法名带类名前缀 ✅ —— 避免同名冲突 ✅）---
    classes = classes or []
    for cls in classes:
        descriptors = set(cls.get("descriptor_methods") or ())
        # **`__init__` 有原生实现 -> 走 `tp_init`** ✅：`type_call` 会**直接**调 ✅，
        # 省掉"查 __init__ 属性 + 造绑定方法"✅（造实例密集时差别很大 ✅）。
        has_native_init = "__init__" in descriptors
        if has_native_init:
            out.append("static int crft_init_" + c_ident(cls["name"]) + "(PyObject *self, PyObject *args, PyObject *kwargs) {")
            out.append("    PyObject *res = crft_fn_" + c_ident(cls["name"] + ".__init__") + "(self, args, kwargs);")
            out.append("    if (res == NULL) return -1;")
            out.append("    Py_DECREF(res);")
            out.append("    return 0;")
            out.append("}")
            out.append("")
        if not has_native_init:
            # **没有原生 `__init__`** ✅：tp_init 里按属性查 `self.__init__` 再调 ✅。
            # **不能放在 tp_new 里** ✅ —— `cls.__new__(cls)` 也会跑 tp_new ✅，
            # 那时不该调 `__init__` ✅（实测：`copy.copy` -> `copyreg.__newobj__` ->
            # `P.__init__() missing 1 required positional argument` ✅）。
            out.append("static int crft_init_" + c_ident(cls["name"]) + "(PyObject *self, PyObject *args, PyObject *kwargs) {")
            # **在 MRO 的 `tp_dict` 里找 `__init__`** ✅（**不能**用属性查找 ✅ ——
            # 找不到时拿到的是 object 的 slot wrapper ✅，它的实现就是回调 `tp_init` ✅
            # -> 无限递归 ✅，实测 RecursionError ✅）。
            out.append("    PyObject *init = NULL;")
            out.append("    PyObject *mro = ((PyTypeObject *)Py_TYPE(self))->tp_mro;")
            out.append("    Py_ssize_t nmro = mro ? PyTuple_GET_SIZE(mro) : 0;")
            out.append("    for (Py_ssize_t i = 0; i < nmro; i++) {")
            out.append("        PyObject *base = PyTuple_GET_ITEM(mro, i);")
            out.append("        if (base == (PyObject *)&PyBaseObject_Type) continue;")
            out.append("        PyObject *bd = ((PyTypeObject *)base)->tp_dict;")
            out.append("        if (bd == NULL) continue;")
            out.append("        PyObject *cand = PyDict_GetItemString(bd, \"__init__\");")
            # **跳过堆类型自动挂的 slot wrapper** ✅：它包的就是 `tp_init` 本身 ✅
            # -> 再调一次就无限递归 ✅（实测 RecursionError ✅）；
            # 静态 C 基类（list/dict）的 wrapper 包的是真正的 C 初始化 ✅ -> 可以用 ✅。
            out.append("        if (cand != NULL && Py_TYPE(cand) == &PyWrapperDescr_Type")
            out.append("            && (((PyTypeObject *)base)->tp_flags & Py_TPFLAGS_HEAPTYPE)) { continue; }")
            out.append("        if (cand != NULL) { init = cand; break; }")
            out.append("    }")
            out.append("    if (init == NULL) return 0;")
            out.append("    Py_ssize_t n = PyTuple_GET_SIZE(args);")
            out.append("    PyObject *cargs = PyTuple_New(n + 1);")
            out.append("    if (cargs == NULL) return -1;")
            out.append("    PyTuple_SET_ITEM(cargs, 0, Py_NewRef(self));")
            out.append("    for (Py_ssize_t i = 0; i < n; i++) PyTuple_SET_ITEM(cargs, i + 1, Py_NewRef(PyTuple_GET_ITEM(args, i)));")
            out.append("    { PyObject *res = PyObject_Call(init, cargs, kwargs);")
            out.append("      Py_DECREF(cargs);")
            out.append("      if (res == NULL) return -1;")
            out.append("      Py_DECREF(res);")
            out.append("      return 0; }")
            out.append("}")
            out.append("")
        # **tp_new** ✅：只分配实例 ✅（初始化交给 tp_init ✅ —— 与 CPython 一致 ✅）
        out.append("static PyObject *crft_new_" + c_ident(cls["name"]) + "(PyTypeObject *type, PyObject *args, PyObject *kwargs) {")
        out.append("    (void)args; (void)kwargs;")
        # **抽象类检查** ✅：`object.__new__` 会拦 ✅，我们自己的 tp_new 要补上 ✅
        # （实测：`abc.ABC` 的抽象基类以前能直接实例化 ✅）。
        out.append("    if (PyType_HasFeature(type, Py_TPFLAGS_IS_ABSTRACT)) {")
        out.append("        PyErr_Format(PyExc_TypeError, \"Can't instantiate abstract class %s\", type->tp_name);")
        out.append("        return NULL;")
        out.append("    }")
        out.append("    return type->tp_alloc(type, 0);")
        out.append("}")
        out.append("")
        # **实例结构体 = 属性槽位** ✅（M5 ✅）—— 属性存在 C 结构里 ✅，
        # 编译产物读 `self.x` 时可以**按偏移直接取** ✅（不必过属性协议 ✅）。
        # 仍然保留 MANAGED_DICT ✅ -> 没声明过的属性照旧可以挂在实例字典上 ✅。
        slots = list(cls.get("slots") or ())
        # **`__slots__`：关掉托管字典**（#399，dunder fuzz 逮到）：
        # 只认字面量 tuple/list[str] 的 `__slots__`（其它形态保持旧行为 ✅，宁可宽松不误伤 ✅）。
        _slot_names = None
        for _attr_entry in cls.get("attrs") or ():
            if _attr_entry[0] != "__slots__":
                continue
            _node = _attr_entry[3] if len(_attr_entry) > 3 else None
            if isinstance(_node, (ast.Tuple, ast.List)):
                _values = [getattr(_el, "value", None) for _el in _node.elts]
                if _values and all(isinstance(_v, str) for _v in _values):
                    _slot_names = set(_values)
            break
        _has_dict = _slot_names is None
        struct_name = "crft_inst_" + c_ident(cls["name"])
        # **`__dict__` 访问器** ✅：`Py_TPFLAGS_MANAGED_DICT` 只给存储 ✅，不给 `__dict__` 属性 ✅
        # -> `obj.__dict__.update(...)`（copy/pickle 默认路径 ✅）会 AttributeError ✅（实测 ✅）。
        out.append("static PyGetSetDef crft_cls_" + c_ident(cls["name"]) + "_getset[] = {")
        if _has_dict:
            out.append("    {\"__dict__\", PyObject_GenericGetDict, PyObject_GenericSetDict, NULL, NULL},")
        out.append("    {NULL, NULL, NULL, NULL, NULL}")
        out.append("};" )
        out.append("" )
        out.append("static PyMemberDef crft_cls_" + c_ident(cls["name"]) + "_members[] = {")
        for index, slot_name in enumerate(slots):
            # **Py_T_OBJECT_EX** ✅：3.12+ 的公开名字 ✅（`structmember.h` 里的 T_OBJECT_EX 已废弃 ✅）
            out.append("    {" + q + slot_name + q + ", Py_T_OBJECT_EX, offsetof(" + struct_name + ", s" + str(index) + "), 0, NULL},")
        out.append("    {NULL, 0, 0, 0, NULL}")
        out.append("};")
        out.append("")
        # **GC 回调** ✅ —— HAVE_GC 要求 traverse ✅；
        # 托管字典也要 visit/clear ✅（否则字典里的循环引用回收不到 ✅）。
        out.append("static int crft_traverse_" + c_ident(cls["name"]) + "(PyObject *self, visitproc visit, void *arg) {")
        out.append("    Py_VISIT(Py_TYPE(self));")
        if _has_dict:
            out.append("    PyObject_VisitManagedDict(self, visit, arg);")
        for index, _slot in enumerate(slots):
            out.append("    Py_VISIT(((" + struct_name + " *)self)->s" + str(index) + ");")
        out.append("    return 0;")
        out.append("}")
        out.append("")
        out.append("static int crft_clear_" + c_ident(cls["name"]) + "(PyObject *self) {")
        if _has_dict:
            out.append("    PyObject_ClearManagedDict(self);")
        for index, _slot in enumerate(slots):
            out.append("    Py_CLEAR(((" + struct_name + " *)self)->s" + str(index) + ");")
        out.append("    return 0;")
        out.append("}")
        out.append("")
        # **`__getstate__` 函数** ✅（槽位 + 托管字典 ✅ —— pickle/copy 用 ✅）
        out.append("static PyObject *crft_getstate_" + c_ident(cls["name"]) + "(PyObject *self, PyObject *noargs) {")
        out.append("    (void)noargs;")
        out.append("    PyObject *crft_gd = NULL;")
        out.append("    PyObject *crft_gs = PyDict_New();")
        out.append("    if (crft_gs == NULL) return NULL;")
        for index, slot_name in enumerate(slots):
            out.append("    { PyObject *v = ((" + struct_name + " *)self)->s" + str(index) + "; if (v != NULL && PyDict_SetItemString(crft_gs, " + q + slot_name + q + ", v) < 0) { Py_DECREF(crft_gs); return NULL; } }")
        out.append("    crft_gd = PyObject_GenericGetDict(self, NULL);")
        out.append("    if (crft_gd == NULL) { PyErr_Clear(); }" )
        out.append("    { PyObject *crft_res = PyTuple_Pack(2, crft_gd ? crft_gd : Py_None, crft_gs); Py_XDECREF(crft_gd); Py_DECREF(crft_gs); return crft_res; }")
        out.append("}")
        out.append("")
        out.append("static PyObject *crft_setstate_" + c_ident(cls["name"]) + "(PyObject *self, PyObject *state) {")
        out.append("    PyObject *crft_sd = NULL;")
        out.append("    PyObject *crft_ss = NULL;")
        out.append("    if (PyTuple_Check(state) && PyTuple_GET_SIZE(state) == 2) {")
        out.append("        crft_sd = PyTuple_GET_ITEM(state, 0);")
        out.append("        crft_ss = PyTuple_GET_ITEM(state, 1);")
        out.append("    } else { crft_sd = state; }")
        out.append("    if (crft_sd != NULL && crft_sd != Py_None) {")
        out.append("        if (!PyDict_Check(crft_sd)) { PyErr_SetString(PyExc_TypeError, \"invalid state\"); return NULL; }")
        out.append("        if (PyObject_GenericSetDict(self, crft_sd, NULL) < 0) return NULL;")
        out.append("    }")
        out.append("    if (crft_ss != NULL && crft_ss != Py_None) {")
        out.append("        PyObject *crft_k; PyObject *crft_v; Py_ssize_t crft_pos = 0;")
        out.append("        while (PyDict_Next(crft_ss, &crft_pos, &crft_k, &crft_v)) {")
        out.append("            if (PyObject_SetAttr(self, crft_k, crft_v) < 0) return NULL;")
        out.append("        }")
        out.append("    }")
        out.append("    Py_RETURN_NONE;")
        out.append("}")
        out.append("" )
        out.append("static PyMethodDef crft_cls_" + c_ident(cls["name"]) + "_state[] = {")
        out.append("    {\"__getstate__\", (PyCFunction)crft_getstate_" + c_ident(cls["name"]) + ", METH_NOARGS, NULL},")
        out.append("    {\"__setstate__\", (PyCFunction)crft_setstate_" + c_ident(cls["name"]) + ", METH_O, NULL},")
        out.append("    {NULL, NULL, 0, NULL}")
        out.append("};" )
        out.append("")
        out.append("static PyType_Slot crft_cls_" + c_ident(cls["name"]) + "_slots[] = {")
        out.append("    {Py_tp_new, (void *)crft_new_" + c_ident(cls["name"]) + "},")
        out.append("    {Py_tp_members, (void *)crft_cls_" + c_ident(cls["name"]) + "_members},")
        out.append("    {Py_tp_getset, (void *)crft_cls_" + c_ident(cls["name"]) + "_getset},")
        out.append("    {Py_tp_init, (void *)crft_init_" + c_ident(cls["name"]) + "},")
        out.append("    {Py_tp_traverse, (void *)crft_traverse_" + c_ident(cls["name"]) + "},")
        out.append("    {Py_tp_clear, (void *)crft_clear_" + c_ident(cls["name"]) + "},")
        out.append("    {0, NULL}")
        out.append("};")
        out.append("")
        out.append("static PyType_Spec crft_cls_" + c_ident(cls["name"]) + "_spec = {")
        out.append("    " + q + module_name + "." + cls["name"] + q + ",")
        out.append("    sizeof(" + struct_name + "), 0,")
        # **MANAGED_DICT 必须配 HAVE_GC** ✅ —— 托管字典的指针存在对象**前置头**里 ✅，
        # 没有 GC 标志就不会预留那块空间 ✅ -> 成员偏移与托管字典**重叠** ✅ -> 堆损坏 ✅（实测 ✅）。
        out.append(("    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_GC | Py_TPFLAGS_MANAGED_DICT | Py_TPFLAGS_MANAGED_WEAKREF,") if _has_dict else ("    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_GC,"))
        out.append("    crft_cls_" + c_ident(cls["name"]) + "_slots")
        out.append("};")
        out.append("")
        descriptors = set(cls.get("descriptor_methods") or ())
        out.append("static PyMethodDef crft_cls_" + c_ident(cls["name"]) + "_methods[] = {")
        for method_name, _gen in cls.get("methods", []):
            if method_name in descriptors:
                continue
            cast = "(PyCFunction)(void(*)(void))crft_fn_" + c_ident(cls["name"] + "." + method_name)
            # **私有名带类名** ✅ —— 不同类的同名方法（如 __init__ ✅）不会冲突 ✅
            private = "_crft_" + cls["name"] + "_" + method_name
            out.append("    {" + q + private + q + ", " + cast + ", METH_VARARGS | METH_KEYWORDS, NULL},")
        out.append("    {NULL, NULL, 0, NULL}")
        out.append("};")
        out.append("")
        # **原生方法描述符表** ✅（公开方法名 ✅ —— 描述符按这个方法名建 ✅）
        if descriptors:
            out.append("static PyMethodDef crft_cls_" + c_ident(cls["name"]) + "_desc[] = {")
            for method_name, gen in cls.get("methods", []):
                if method_name not in descriptors:
                    continue
                cast = "(PyCFunction)(void(*)(void))crft_fn_" + c_ident(cls["name"] + "." + method_name)
                doc = method_doc(method_name, (func_meta or {}).get(cls["name"] + "." + method_name))
                out.append("    {" + q + method_name + q + ", " + cast + ", METH_VARARGS | METH_KEYWORDS, " + c_string(doc) + "},")
            out.append("    {NULL, NULL, 0, NULL}")
            out.append("};")
            out.append("")
        # **跳板源码** ✅：把 self 传给原生方法 ✅（普通 PyCFunction ✅ 不绑定 self ✅）
        # **无装饰器的方法不再要跳板** ✅ —— 它们直接以**原生方法描述符**挂到类上 ✅（省一个 Python 帧 ✅）
        for method_name, _gen in cls.get("methods", []):
            if method_name in descriptors:
                continue
            tb_name = "_crft_tb_" + cls["name"] + "_" + method_name
            private = "_crft_" + cls["name"] + "_" + method_name
            # **工厂版** ✅：把私有函数当参数传 ✅ -> 私有名与跳板名都不用进模块 globals ✅
            src = trampoline_factory_source("_crft_mk_" + cls["name"] + "_" + method_name, tb_name, _gen.params)
            out.append("static const char *crft_tb_" + c_ident(cls["name"] + "." + method_name) + " = " + c_string(src) + ";")
        out.append("")
    # **前置声明** ✅ —— 模块定义里要引用它 ✅，而定义在后面 ✅（否则 `C2099 初始值设定项不是常量` ✅）
    out.append("static void crft_module_free(void *m);")
    out.append("static struct PyModuleDef crft_module = {")
    out.append("    PyModuleDef_HEAD_INIT,")
    out.append("    " + q + module_name + q + ",")
    out.append("    NULL,")
    # **m_size = -1** ✅ —— `PyModule_ExecDef()` 要求 **m_size < 0** ✅
    # （m_size >= 0 是"带状态"模块 ✅ → ExecDef 报 "module has state" ✅）。
    out.append("    -1,")
    out.append("    crft_methods,")
    out.append("    NULL,")
    # **m_free 必须清掉我们的静态指针** ✅（#188 ✅）——
    # `crft_globals` / `crft_helper_ns` / `crft_builtins` 是**借用**的静态指针 ✅，
    # 模块释放后它们指向**已释放对象** ✅；如果关停阶段还有 Python 对象（跳板函数 ✅ 回退函数 ✅）
    # 被 GC 调到 ✅ 就会 deref 野指针 ✅ -> `Garbage-collecting` 里的访问违例 ✅（实测 ✅）。
    out.append("    crft_module_free,")
    out.append("    NULL, NULL")
    out.append("};")
    out.append("")
    out.append("static void crft_module_free(void *m) {")
    out.append("    (void)m;")
    out.append("    crft_globals = NULL;")
    # **helper ns 是我们自己 new 的** ✅ —— 泄漏它会在解释器收尾时留下循环 ✅
    # （实测：用了生成器辅助对象的模块退出期 0xC0000005 ✅）。这里正常 DECREF ✅。
    out.append("    Py_CLEAR(crft_helper_ns);")
    out.append("    crft_builtins = NULL;")
    out.append("    crft_builtins_module = NULL;")
    out.append("}")
    out.append("")
    # --- 函数级回退 ✅：内嵌 marshal 后的 code object ✅ ---
    # --- 函数级回退 ✅：内嵌**函数源码** ✅ ---
    # 运行期用 `Py_CompileString()` 编译 ✅（公开稳定 API ✅ —— 避开 marshal 的 C API ✅）。
    fallback_code = fallback_code or {}
    if fallback_code:
        out.append("typedef struct {")
        out.append("    const char *name;")
        out.append("    const char *source;")
        out.append("    const char *filename;")
        out.append("} crft_fb_entry;")
        out.append("")
        out.append("static const crft_fb_entry crft_fallbacks[] = {")
        # **按源码顺序安装** ✅ —— 装饰器在使用前必须已定义 ✅（按名字排会 NameError ✅）
        for name in sorted(fallback_code, key=lambda n: (fallback_code[n].get("order", 0), n)):
            item = fallback_code[name]
            out.append(
                "    {" + q + name + q + ", "
                + c_string(item.get("source", ""))
                + ", "
                + c_string(item.get("filename", "<crft>"))
                + "},",
            )
        out.append("    {NULL, NULL, NULL}")
        out.append("};")
        out.append("")
    out.append("PyMODINIT_FUNC " + init_symbol + "(void) {")
    # **PyModule_New + AddFunctions + SetModuleDef** ✅ ——
    # PyModuleDef_Init 在 3.14 返回 **def 实例** ✅（不是模块 ✅）；
    # PyModule_Create 在 3.14 要求 **m_size >= 0** ✅（我们是 -1 ✅ → 报
    # "bad argument to internal function" ✅）。
    # → 手工搭模块 ✅：名字 ✅ + 方法表 ✅ + def 关联 ✅（供 GetDef ✅）。
    out.append("    PyObject *m = PyModule_New(" + q + module_name + q + ");")
    out.append("    if (m == NULL) return NULL;")
    out.append("    if (PyModule_AddFunctions(m, crft_methods) < 0) { Py_DECREF(m); return NULL; }")
    # **不设 m_def** ✅ —— `PyModule_SetModuleDef` 在 3.14 **没有导出** ✅（实测 ✅）；
    # 我们也不需要 ✅ —— 引导模块对 exec_done 的记录**不会**调 exec_def ✅。
    out.append("    if (crft_run_body(m) < 0) { Py_DECREF(m); return NULL; }")
    # --- 函数级回退 ✅：内嵌源码 -> 在模块字典里 exec ✅ ---
    # **必须排在类创建之前** ✅ —— 类装饰器/方法装饰器是在建类时就要求值的 ✅，
    # 装饰器本身可能正是回退函数 ✅（实测：顺序反了会 NameError ✅）。
    if fallback_code:
        out.append("    for (int i = 0; crft_fallbacks[i].name != NULL; i++) {")
        # **在模块字典里 exec** ✅ —— 函数的 __globals__ 就是模块字典 ✅
        out.append("        PyObject *code = Py_CompileString(crft_fallbacks[i].source, crft_fallbacks[i].filename, Py_file_input);")
        out.append("        if (code == NULL) { Py_DECREF(m); return NULL; }")
        out.append("        PyObject *res = PyEval_EvalCode(code, crft_globals, crft_globals);")
        out.append("        Py_DECREF(code);")
        out.append("        if (res == NULL) { Py_DECREF(m); return NULL; }")
        out.append("        Py_DECREF(res);")
        out.append("    }")
    # --- 类 ✅：每个类生成一个 `crft_make_<类名>()` ✅ ---
    # **为什么要拆成函数** ✅：类必须**按源码位置**创建 ✅（例如 `csv.py` 的
    # `register_dialect('excel', excel)` 就在模块体里用到了类 ✅）。
    # 拆开之后 ✅：模块体在正确的语句边界上调用 ✅，函数定义放在 init 之后 ✅（前面有前置声明 ✅）。
    class_makers: list = []
    for cls in classes:
        saved_out = out
        out = []
        # **每个类自己的描述符集合** ✅（循环不隔离作用域 ✅ —— 复用上一个类的集合会漏跳过 ✅）
        descriptors = set(cls.get("descriptor_methods") or ())
        _method_names = {_name for _name, _gen in cls.get("methods", [])}
        # **`__eq__` 定义了却没定义 `__hash__` -> 类不可哈希**（#398，差分 fuzz 逮到）：
        # CPython 在 `type.__new__` 里自动把 `__hash__` 设成 None ✅；我们是建类后再挂方法 ✅，
        # 这条规则不会自动生效 ✅ -> 手工补上 ✅，否则 AOT 类会"意外可哈希" ✅。
        # 注：`_deleted_names` 只在某些分支里定义，这里直接从 `dels` 里判 ✅（#399 修好后暴露 ✅）。
        _needs_hash_none = (
            "__eq__" in _method_names
            and "__hash__" not in _method_names
            and not any("__eq__" in _dnames for _dnames, _dline in (cls.get("dels") or ()))
        )
        # **类体 `del` 删掉的名字** ✅：方法干脆**不挂** ✅（属性在 del 块里删 ✅）。
        _deleted_names = {
            _dn
            for _dnames, _dline in (cls.get("dels") or ())
            for _dn in _dnames
        }
        table = "crft_cls_" + c_ident(cls["name"]) + "_methods"
        out.append("    {")
        pass
        pass

        # 方法**在建类之后**挂上去 ✅ —— 3.14 的
        # `PyDescr_NewMethod(PyTypeObject *, PyMethodDef *)` ✅ 需要**类** ✅。
        # 用**方法描述符** ✅ → 调用时绑定 self ✅（普通 PyCFunction ✅ 不绑定 ✅）。
        pass


        # **只给"跳板方法"建私有 PyCFunction** ✅ —— 表里也只有它们 ✅（索引必须对齐 ✅）
        trampoline_methods = [
            (name, gen) for name, gen in cls.get("methods", []) if name not in descriptors
        ]
        for idx, (method_name, _gen) in enumerate(trampoline_methods):
            out.append("        {")
            out.append("            PyObject *fn = PyCFunction_NewEx(&" + table + "[" + str(idx) + "], NULL, NULL);")
            out.append("            if (fn == NULL) { Py_DECREF(m); return NULL; }")
            out.append("            if (PyDict_SetItemString(crft_helper_ns, " + q + "_crft_" + cls["name"] + "_" + method_name + q + ", fn) < 0) { Py_DECREF(fn); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(fn);")
            out.append("        }")
        for method_name, _gen in cls.get("methods", []):
            if method_name in descriptors:
                continue
            tb = "_crft_tb_" + cls["name"] + "_" + method_name
            out.append("        {")
            out.append("            PyObject *t = PyRun_String(crft_tb_" + c_ident(cls["name"] + "." + method_name) + ", Py_file_input, crft_globals, crft_helper_ns);")
            out.append("            if (t == NULL) { Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(t);")
            out.append("        }")
        # **类体命名空间** ✅：非 const 类属性的表达式按源码求值 ✅，
        # 必须能看见**类体前面定义的方法** ✅（`firstweekday = property(get, set)` 这种 ✅）。
        needs_ns = (bool(cls.get("unpacks")) or bool(cls.get("expr_stmts"))
                    or bool(cls.get("prop_groups"))
                    or any(const_value_expr(_e[1]) is None for _e in cls.get("attrs") or ()))
        if needs_ns:
            out.append("        PyObject *crft_cns = PyDict_New();")
            out.append("        if (crft_cns == NULL) { Py_DECREF(m); return NULL; }")
            for _idx, (_mname, _mgen) in enumerate(trampoline_methods):
                out.append("        {")
                out.append("            PyObject *fn = PyCFunction_NewEx(&" + table + "[" + str(_idx) + "], NULL, NULL);")
                out.append("            if (fn == NULL) { Py_DECREF(m); return NULL; }")
                out.append("            if (PyDict_SetItemString(crft_cns, " + q + _mname + q + ", fn) < 0) { Py_DECREF(fn); Py_DECREF(m); return NULL; }")
                out.append("            Py_DECREF(fn);")
                out.append("        }")
            _desc_idx = 0
            for _mname, _mgen in cls.get("methods", []):
                if _mname not in descriptors:
                    continue
                out.append("        {")
                out.append("            PyObject *fn = PyCFunction_NewEx(&crft_cls_" + c_ident(cls["name"]) + "_desc[" + str(_desc_idx) + "], NULL, NULL);")
                out.append("            if (fn == NULL) { Py_DECREF(m); return NULL; }")
                out.append("            if (PyDict_SetItemString(crft_cns, " + q + _mname + q + ", fn) < 0) { Py_DECREF(fn); Py_DECREF(m); return NULL; }")
                out.append("            Py_DECREF(fn);")
                out.append("        }")
                _desc_idx += 1
        # **建类** ✅ —— 有实例结构体的走 `PyType_FromSpec` ✅；
        # **继承的类**走 `type(name, (Base,), ns)` ✅（布局由基类决定 ✅，我们只挂方法 ✅）。
        maker_error_label = False
        if cls.get("inherited"):
            base_irs = cls.get("bases") or []
            base_tmps = []
            if not base_irs:
                out.append("        PyObject *crft_base0 = (PyObject *)&PyBaseObject_Type;")
                out.append("        Py_INCREF(crft_base0);")
                base_tmps.append("crft_base0")
            else:
                for index, base_ir in enumerate(base_irs):
                    base_gen = FunctionGen("<class base>", None, [], _ScopeStub(), None)
                    base_tmp = base_gen.emit_expr(base_ir)
                    # **每个基类的临时变量要加前缀** ✅ —— 否则多个基类都用 `crft_t0` ✅
                    # -> C2374 重定义 ✅（实测 ✅）
                    prefix = "crft_b" + str(index) + "_"

                    def _renamed(text: str, _prefix=prefix) -> str:
                        return text.replace("crft_t", _prefix + "t").replace("crft_h", _prefix + "h")

                    for tmp in base_gen.tmp_names:
                        out.append("        PyObject *" + _renamed(tmp) + " = NULL;")
                    out.extend("    " + _renamed(line) for line in base_gen.lines)
                    base_tmp = _renamed(base_tmp)
                    maker_error_label = True
                    out.append("        PyObject *crft_base" + str(index) + " = " + base_tmp + ";")
                    out.append("        " + base_tmp + " = NULL;")
                    base_tmps.append("crft_base" + str(index))
            out.append("        PyObject *crft_bases = PyTuple_Pack(" + str(len(base_tmps)) + ", " + ", ".join(base_tmps) + ");")
            for tmp in base_tmps:
                out.append("        Py_DECREF(" + tmp + ");")
            out.append("        if (crft_bases == NULL) return -1;")
            # **类定义关键字参数** ✅：值在这里求值 ✅；`metaclass=` 单独拿出来当元类 ✅，
            # 其余原样传给元类 ✅（`class C(B, tag=1)` -> `__init_subclass__(tag=1)` ✅）。
            out.append("        PyObject *crft_kwds = PyDict_New();")
            out.append("        if (crft_kwds == NULL) { Py_DECREF(crft_bases); return -1; }")
            out.append("        PyObject *crft_metacls = NULL;")
            for _kw_idx, (_kw_name, _kw_ir) in enumerate(cls.get("keywords") or ()):
                _kw_gen = FunctionGen("<class kw>", None, [], _ScopeStub(), None)
                _kw_tmp = _kw_gen.emit_expr(_kw_ir)
                _kw_prefix = "crft_kw" + str(_kw_idx) + "_"

                def _kw_rename(text: str, _prefix=_kw_prefix) -> str:
                    return text.replace("crft_t", _prefix + "t").replace("crft_h", _prefix + "h")

                for tmp in _kw_gen.tmp_names:
                    out.append("        PyObject *" + _kw_rename(tmp) + " = NULL;")
                out.extend("    " + _kw_rename(line) for line in _kw_gen.lines)
                _kw_tmp = _kw_rename(_kw_tmp)
                maker_error_label = True
                out.append("        PyObject *crft_kwv" + str(_kw_idx) + " = " + _kw_tmp + ";")
                out.append("        " + _kw_tmp + " = NULL;")
                if _kw_name == "metaclass":
                    out.append("        crft_metacls = crft_kwv" + str(_kw_idx) + ";")
                else:
                    out.append("        if (PyDict_SetItemString(crft_kwds, " + q + _kw_name + q + ", crft_kwv" + str(_kw_idx) + ") < 0) { Py_DECREF(crft_kwv" + str(_kw_idx) + "); Py_DECREF(crft_kwds); Py_DECREF(crft_bases); return -1; }")
                    out.append("        Py_DECREF(crft_kwv" + str(_kw_idx) + ");")
            # **用了 `__mro_entries__` 要留 `__orig_bases__`** ✅ ——
            # 否则 `Generic.__init_subclass__` 报 `Cannot inherit from plain Generic` ✅（实测 ✅）。
            out.append("        PyObject *crft_orig_bases = NULL;")
            # **展开非类型基类** ✅（#196 ✅）—— `Generic[T]` / `Protocol[T]` / `list[int]` 这些
            # 基类**不是类型** ✅，靠 `__mro_entries__` 参与建类 ✅（CPython 的 `__build_class__` 也这么做 ✅）。
            # 以前我们直接在编译期拒绝 ✅（"带下标的基类" 69 处 ✅）。
            out.append("        {")
            out.append("            PyObject *crft_nb = PyList_New(0);")
            out.append("            int crft_mro_used = 0;")
            out.append("            if (crft_nb == NULL) { Py_DECREF(crft_bases); return -1; }")
            out.append("            for (Py_ssize_t crft_bi = 0; crft_bi < PyTuple_GET_SIZE(crft_bases); crft_bi++) {")
            out.append("                PyObject *crft_b = PyTuple_GET_ITEM(crft_bases, crft_bi);")
            out.append("                if (PyType_Check(crft_b)) {")
            out.append("                    if (PyList_Append(crft_nb, crft_b) < 0) { Py_DECREF(crft_nb); Py_DECREF(crft_bases); return -1; }")
            out.append("                    continue;")
            out.append("                }")
            out.append("                crft_mro_used = 1;")
            out.append("                PyObject *crft_me = PyObject_GetAttrString(crft_b, \"__mro_entries__\");")
            out.append("                if (crft_me == NULL) { Py_DECREF(crft_nb); Py_DECREF(crft_bases); return -1; }")
            out.append("                PyObject *crft_ent = PyObject_CallOneArg(crft_me, crft_bases);")
            out.append("                Py_DECREF(crft_me);")
            out.append("                if (crft_ent == NULL) { Py_DECREF(crft_nb); Py_DECREF(crft_bases); return -1; }")
            out.append("                PyObject *crft_seq = PySequence_Fast(crft_ent, \"__mro_entries__\");")
            out.append("                Py_DECREF(crft_ent);")
            out.append("                if (crft_seq == NULL) { Py_DECREF(crft_nb); Py_DECREF(crft_bases); return -1; }")
            out.append("                for (Py_ssize_t crft_ei = 0; crft_ei < PySequence_Fast_GET_SIZE(crft_seq); crft_ei++) {")
            out.append("                    if (PyList_Append(crft_nb, PySequence_Fast_GET_ITEM(crft_seq, crft_ei)) < 0) { Py_DECREF(crft_seq); Py_DECREF(crft_nb); Py_DECREF(crft_bases); return -1; }")
            out.append("                }")
            out.append("                Py_DECREF(crft_seq);")
            out.append("            }")
            out.append("            if (crft_mro_used) {")
            out.append("                crft_orig_bases = Py_NewRef(crft_bases);")
            out.append("            }")
            out.append("            PyObject *crft_nt = PyList_AsTuple(crft_nb);")
            out.append("            Py_DECREF(crft_nb);")
            out.append("            if (crft_nt == NULL) { Py_DECREF(crft_bases); return -1; }")
            out.append("            Py_DECREF(crft_bases);")
            out.append("            crft_bases = crft_nt;")
            out.append("        }")
            out.append("        PyObject *crft_cname = PyUnicode_FromString(" + q + cls["name"] + q + ");")
            out.append("        if (crft_cname == NULL) { Py_DECREF(crft_bases); return -1; }")
            out.append("        PyObject *crft_ns = PyDict_New();")
            out.append("        if (crft_ns == NULL) { Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
            # **走"元类 + __prepare__"的通用建类流程** ✅ —— 以前直接 `type(name, bases, ns)` ✅：
            # ① 不调 `__prepare__`（`Enum` 需要它塞 `_member_names` ✅）；
            # ② 不处理 `__mro_entries__`（`Generic[T]` 这类带下标的基类 ✅）。
            # 现在：取第一个基类的**元类** ✅ -> 调它的 `__prepare__` ✅ -> 再调元类本身 ✅。
            out.append("        PyObject *crft_mt = crft_metacls != NULL")
            out.append("            ? crft_metacls")
            out.append("            : (crft_bases != NULL && PyTuple_GET_SIZE(crft_bases) > 0")
            out.append("                ? (PyObject *)Py_TYPE(PyTuple_GET_ITEM(crft_bases, 0)) : (PyObject *)&PyType_Type);")
            # **显式 metaclass 的合法性** ✅：必须是类型 ✅，且是所有基类元类的子类 ✅（CPython 的 winner 规则 ✅）。
            out.append("        if (crft_metacls != NULL) {")
            out.append("            if (!PyType_Check(crft_metacls)) { PyErr_SetString(PyExc_TypeError, \"metaclass must be a type\"); Py_DECREF(crft_metacls); Py_DECREF(crft_kwds); Py_DECREF(crft_bases); return -1; }")
            out.append("            for (Py_ssize_t crft_mi = 0; crft_mi < PyTuple_GET_SIZE(crft_bases); crft_mi++) {")
            out.append("                PyObject *crft_mb = PyTuple_GET_ITEM(crft_bases, crft_mi);")
            out.append("                if (!PyObject_IsInstance(crft_mt, (PyObject *)Py_TYPE(crft_mb))) { PyErr_Format(PyExc_TypeError, \"metaclass conflict: %s\", ((PyTypeObject *)crft_mt)->tp_name); Py_DECREF(crft_metacls); Py_DECREF(crft_kwds); Py_DECREF(crft_bases); return -1; }")
            out.append("            }")
            out.append("        }")
            # **探 `__prepare__` 之前先把残留异常清掉** ✅ —— 取不到是**预期情况** ✅，
            # 但 CPython 会认为"内建方法在有异常的情况下返回了值" ✅ ->
            # `<built-in method __prepare__ ...> returned a result with an exception set` ✅（实测 ✅）。
            out.append("        if (PyErr_Occurred()) PyErr_Clear();")
            out.append("        PyObject *crft_prep = PyObject_GetAttrString(crft_mt, \"__prepare__\");")
            out.append("        if (crft_prep != NULL) {")
            out.append("            PyObject *prep_ns = PyObject_CallFunctionObjArgs(crft_prep, crft_cname, crft_bases, NULL);")
            out.append("            Py_DECREF(crft_prep);")
            out.append("            if (prep_ns == NULL) { Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
            out.append("            Py_DECREF(crft_ns);")
            out.append("            crft_ns = prep_ns;")
            out.append("        } else {")
            out.append("            PyErr_Clear();")
            out.append("        }")
            # **枚举成员必须建类前就在命名空间里** ✅（#195 ✅）——
            # Enum 靠命名空间里的赋值**认成员** ✅；建类后再 SetAttr 它就不认了 ✅（实测 ✅）。
            for _na_entry in cls.get("ns_attrs") or ():
                _na_name, _na_ir = _na_entry[0], _na_entry[1]
                out.append("        {")
                out.append("            PyObject *nav = " + const_expr(_na_ir.get("value")) + ";")
                out.append("            if (nav == NULL) { Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
                # **必须走 `PyObject_SetItem`** ✅ —— `PyDict_SetItemString` 会**绕过**
                # 命名空间对象的 Python 层 `__setitem__` ✅；EnumDict 正是在那里记 `_member_names` ✅
                # -> 绕过去就"没有成员" ✅（实测 ✅ `<enum 'Color'> has no members` ✅）。
                out.append("            {")
                out.append("                PyObject *nak = PyUnicode_FromString(" + c_string(_na_name) + ");")
                out.append("                if (nak == NULL) { Py_DECREF(nav); Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
                out.append("                int narc = PyObject_SetItem(crft_ns, nak, nav);")
                out.append("                Py_DECREF(nak); Py_DECREF(nav);")
                out.append("                if (narc < 0) { Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
                out.append("            }")
                out.append("            Py_DECREF(nav);")
                out.append("        }")
            # **命名空间里必须有 __module__**（#211）—— CPython 的 __build_class__ 会在跑类体之前
            # 放进去，而 typing 之类会在**建类时**读 ns['__module__']（实测：KeyError: '__module__'）。
            # 我们以前只在建类**之后** SetAttr，所以这里必须补一份。
            out.append("        {")
            out.append("            PyObject *crft_mod_name = PyUnicode_FromString(" + q + module_name + q + ");")
            out.append("            if (crft_mod_name == NULL) { Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
            out.append("            PyObject *crft_mod_key = PyUnicode_FromString(\"__module__\");")
            out.append("            if (crft_mod_key == NULL || PyObject_SetItem(crft_ns, crft_mod_key, crft_mod_name) < 0) { Py_XDECREF(crft_mod_key); Py_DECREF(crft_mod_name); Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
            out.append("            Py_DECREF(crft_mod_key); Py_DECREF(crft_mod_name);")
            out.append("        }")
            out.append("        if (crft_orig_bases != NULL) {")
            out.append("            PyObject *crft_obk = PyUnicode_FromString(\"__orig_bases__\");")
            out.append("            if (crft_obk == NULL || PyObject_SetItem(crft_ns, crft_obk, crft_orig_bases) < 0) { Py_XDECREF(crft_obk); Py_DECREF(crft_orig_bases); Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
            out.append("            Py_DECREF(crft_obk);")
            out.append("            Py_DECREF(crft_orig_bases);")
            out.append("        }")
            # **注解先放进命名空间** ✅：元类（`typing.NamedTuple`/Enum）建类时会读它 ✅。
            if cls.get("ann_entries"):
                out.append("        {")
                out.append("            PyObject *crft_anns = PyDict_New();")
                out.append("            if (crft_anns == NULL) { Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
                for _an_name, _an_src in cls.get("ann_entries") or ():
                    if cls.get("future_annotations"):
                        out.append("            { PyObject *av = PyUnicode_FromString(" + c_string(_an_src) + ");")
                    else:
                        out.append("            { PyObject *av = PyRun_String(" + c_string(_an_src) + ", Py_eval_input, crft_globals, crft_ns);")
                    out.append("              if (av == NULL) { Py_DECREF(crft_anns); Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
                    out.append("              if (PyDict_SetItemString(crft_anns, " + q + _an_name + q + ", av) < 0) { Py_DECREF(av); Py_DECREF(crft_anns); Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
                    out.append("              Py_DECREF(av); }")
                out.append("            if (PyDict_SetItemString(crft_ns, \"__annotations__\", crft_anns) < 0) { Py_DECREF(crft_anns); Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); return -1; }")
                out.append("            Py_DECREF(crft_anns);")
                out.append("        }")
            out.append("        PyObject *crft_cargs = PyTuple_Pack(3, crft_cname, crft_bases, crft_ns);")
            out.append("        if (crft_cargs == NULL) { Py_DECREF(crft_ns); Py_DECREF(crft_cname); Py_DECREF(crft_bases); Py_DECREF(crft_kwds); return -1; }")
            out.append("        PyObject *cls = PyObject_Call(crft_mt, crft_cargs, crft_kwds);")
            out.append("        Py_DECREF(crft_cargs);")
            out.append("        Py_DECREF(crft_kwds);")
            out.append("        Py_DECREF(crft_ns);")
            out.append("        Py_DECREF(crft_cname);")
            out.append("        Py_DECREF(crft_bases);")
        else:
            out.append("        PyObject *cls = (PyObject *)PyType_FromSpec(&crft_cls_" + c_ident(cls["name"]) + "_spec);")
            # **`PyType_FromSpec` 会自动往类字典里塞 `__init__`/`__new__` 的 slot wrapper** ✅
            # -> `cls.__dict__` 里凭空多出这两个名字 ✅ —— `dataclasses` 一看 `__init__` 已存在 ✅
            # 就不生成自己的 ✅（实测：`P(1, 2)` 之后没有 `x` ✅）。删掉 ✅（type_call 直接走槽位 ✅，
            # 不依赖类字典 ✅），再 `PyType_Modified` 让缓存失效 ✅。
            out.append("        if (cls != NULL) {")
            out.append("            PyTypeObject *crft_tt = (PyTypeObject *)cls;")
            out.append("            if (crft_tt->tp_dict != NULL) {")
            out.append("                if (PyDict_DelItemString(crft_tt->tp_dict, \"__init__\") < 0) PyErr_Clear();")
            # **`__new__` 保留** ✅ —— `copyreg.__newobj__` 会走 `cls.__new__(cls)` ✅，
            # 删掉就落到 `object.__new__` ✅ -> 「object.__new__(P) is not safe」✅。
            out.append("                PyType_Modified(crft_tt);")
            out.append("            }")
            out.append("        }")
        out.append("        if (cls == NULL) { Py_DECREF(m); return NULL; }")
        out.append("        crft_type_" + c_ident(cls["name"]) + " = cls;")
        out.append("        Py_INCREF(crft_type_" + c_ident(cls["name"]) + ");")
        out.append("        {")
        out.append("            PyObject *mod_name = PyUnicode_FromString(" + q + module_name + q + ");")
        out.append("            if (mod_name == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
        out.append("            if (PyObject_SetAttrString(cls, \"__module__\", mod_name) < 0) { Py_DECREF(mod_name); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
        out.append("            Py_DECREF(mod_name);")
        out.append("        }")
        # **类文档保真** ✅
        if cls.get("doc"):
            out.append("        {")
            out.append("            PyObject *cd = PyUnicode_FromString(" + c_string(cls["doc"]) + ");")
            out.append("            if (cd == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            if (PyObject_SetAttrString(cls, \"__doc__\", cd) < 0) { Py_DECREF(cd); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(cd);")
            out.append("        }")
        # **跳板进命名空间** ✅（普通 Python 函数 ✅ → 作为方法时自动绑定 self ✅ ✅）
        for method_name, _gen in cls.get("methods", []):
            if method_name in descriptors:
                continue
            tb = "_crft_tb_" + cls["name"] + "_" + method_name
            decorators = (cls.get("method_decorators") or {}).get(method_name) or []
            out.append("        {")
            out.append("            PyObject *facv = PyDict_GetItemString(crft_helper_ns, " + q + "_crft_mk_" + cls["name"] + "_" + method_name + q + ");")
            out.append("            if (facv == NULL) { Py_DECREF(m); return NULL; }")
            out.append("            PyObject *privv = PyDict_GetItemString(crft_helper_ns, " + q + "_crft_" + cls["name"] + "_" + method_name + q + ");")
            out.append("            if (privv == NULL) { Py_DECREF(m); return NULL; }")
            out.append("            PyObject *tbv = PyObject_CallOneArg(facv, privv);")
            out.append("            if (tbv == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_INCREF(tbv);")
            out.append("            PyObject *mn = PyUnicode_FromString(" + q + method_name + q + ");")
            out.append("            if (mn == NULL) { Py_DECREF(tbv); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            # **先设 __name__ 再套装饰器** ✅ —— property 等描述符没有可写的 __name__ ✅
            out.append("            if (PyObject_SetAttrString(tbv, \"__name__\", mn) < 0) { PyErr_Clear(); }")
            out.append("            Py_DECREF(mn);")
            # **方法元数据保真** ✅：__doc__ / __qualname__ / __module__ ✅
            _mmeta = (func_meta or {}).get(cls["name"] + "." + method_name) or {}
            if _mmeta.get("doc"):
                out.append("            {")
                out.append("                PyObject *dd = PyUnicode_FromString(" + c_string(_mmeta["doc"]) + ");")
                out.append("                if (dd != NULL) { PyObject_SetAttrString(tbv, \"__doc__\", dd); Py_DECREF(dd); }")
                out.append("            }")
            if _mmeta.get("qualname"):
                out.append("            {")
                out.append("                PyObject *qn = PyUnicode_FromString(" + c_string(_mmeta["qualname"]) + ");")
                out.append("                if (qn != NULL) { PyObject_SetAttrString(tbv, \"__qualname__\", qn); Py_DECREF(qn); }")
                out.append("            }")
            out.append("            PyObject_SetAttrString(tbv, \"__module__\", PyUnicode_FromString(" + q + module_name + q + "));")
            out.append("            PyErr_Clear();")
            # **装饰器** ✅：按**逆序**应用 ✅（@a @b def f -> a(b(f)) ✅），与 CPython 一致 ✅
            for segment in reversed(decorators):
                out.append("            {")
                out.append("                PyObject *dec = PyRun_String(" + c_string(segment) + ", Py_eval_input, crft_globals, crft_globals);")
                out.append("                if (dec == NULL) { Py_DECREF(tbv); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                out.append("                PyObject *nv = PyObject_CallOneArg(dec, tbv);")
                out.append("                Py_DECREF(dec);")
                out.append("                if (nv == NULL) { Py_DECREF(tbv); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                out.append("                Py_DECREF(tbv);")
                out.append("                tbv = nv;")
                out.append("            }")
            out.append("            if (PyObject_SetAttrString(cls, " + q + method_name + q + ", tbv) < 0) { Py_DECREF(tbv); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(tbv);")
            out.append("        }")
        if _needs_hash_none:
            out.append("        { PyObject *crft_none = Py_None; Py_INCREF(crft_none);")
            out.append("          if (PyObject_SetAttrString(cls, \"__hash__\", crft_none) < 0) { Py_DECREF(crft_none); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("          Py_DECREF(crft_none); }")
        # **`__getstate__`** ✅：`object.__getstate__` 认不出我们 C 结构里的槽位 ✅
        # -> `__reduce_ex__` 认为实例没有状态 ✅ -> `pickle.dumps` 报「cannot pickle ... object」✅（实测 ✅）。
        # 这里给它一个原生 `__getstate__`（返回 `(托管字典, 槽位字典)` ✅，与 CPython 的 object 一致 ✅），
        # **不伪造 `__slots__` 属性** ✅（那会让 `hasattr(cls, '__slots__')` 与 CPython 不一致 ✅）。
        if slots and ("__getstate__" not in _method_names or "__setstate__" not in _method_names):
            out.append("        {")
            if "__getstate__" not in _method_names:
                out.append("            PyObject *crft_gsd = PyDescr_NewMethod((PyTypeObject *)cls, &crft_cls_" + c_ident(cls["name"]) + "_state[0]);")
                out.append("            if (crft_gsd == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                out.append("            if (PyObject_SetAttrString(cls, \"__getstate__\", crft_gsd) < 0) { Py_DECREF(crft_gsd); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                out.append("            Py_DECREF(crft_gsd);")
            if "__setstate__" not in _method_names:
                out.append("            PyObject *crft_ssd = PyDescr_NewMethod((PyTypeObject *)cls, &crft_cls_" + c_ident(cls["name"]) + "_state[1]);")
                out.append("            if (crft_ssd == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                out.append("            if (PyObject_SetAttrString(cls, \"__setstate__\", crft_ssd) < 0) { Py_DECREF(crft_ssd); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                out.append("            Py_DECREF(crft_ssd);")
            out.append("        }")

        # **类体解包赋值** ✅（`a, b = f()` ✅）—— 建类后求值一次 ✅ 再逐个挂属性 ✅
        for _unames, _uir, _usrc, _unode in cls.get("unpacks") or ():
            out.append("        {")
            out.append("            PyObject *crft_uv = PyRun_String(" + c_string(_usrc)
                       + ", Py_eval_input, crft_globals, crft_cns);")
            out.append("            if (crft_uv == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            PyObject *crft_useq = PySequence_Fast(crft_uv, \"cannot unpack class attribute\");")
            out.append("            Py_DECREF(crft_uv);")
            out.append("            if (crft_useq == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            if (PySequence_Fast_GET_SIZE(crft_useq) != " + str(len(_unames)) + ") {")
            # **文案带实际个数**（#428）：与 CPython 3.14 一致
            out.append("                if (PySequence_Fast_GET_SIZE(crft_useq) < " + str(len(_unames)) + ") { PyErr_Format(PyExc_ValueError, \"not enough values to unpack (expected %d, got %zd)\", " + str(len(_unames)) + ", PySequence_Fast_GET_SIZE(crft_useq)); }"
                       + " else { PyErr_Format(PyExc_ValueError, \"too many values to unpack (expected %d, got %zd)\", " + str(len(_unames)) + ", PySequence_Fast_GET_SIZE(crft_useq)); }")
            out.append("                Py_DECREF(crft_useq); Py_DECREF(cls); Py_DECREF(m); return NULL;")
            out.append("            }")
            for _ui, _uname in enumerate(_unames):
                out.append("            {")
                out.append("                PyObject *crft_uit = PySequence_Fast_GET_ITEM(crft_useq, " + str(_ui) + ");")
                out.append("                Py_INCREF(crft_uit);")
                out.append("                if (PyObject_SetAttrString(cls, " + q + _uname + q + ", crft_uit) < 0) { Py_DECREF(crft_uit); Py_DECREF(crft_useq); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                out.append("                if (crft_cns != NULL && PyDict_SetItemString(crft_cns, " + q + _uname + q + ", crft_uit) < 0) { Py_DECREF(crft_uit); Py_DECREF(crft_useq); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                out.append("                Py_DECREF(crft_uit);")
                out.append("            }")
            out.append("            Py_DECREF(crft_useq);")
            out.append("        }")

        # **类属性** ✅
        for _attr_entry in cls.get("attrs", []):
            attr_name, attr_ir = _attr_entry[0], _attr_entry[1]
            _attr_expr = const_value_expr(attr_ir)
            out.append("        {")
            if _attr_expr is None:
                # **非 const 类属性** ✅：建类时按源码求值 ✅（globals 里找名字 ✅；
                # driver 已确认没引用类作用域里的名字 ✅）。
                _attr_src = _attr_entry[2] if len(_attr_entry) > 2 else ""
                if not _attr_src:
                    raise Unsupported("类属性值不是常量：" + str(attr_name))
                if needs_ns:
                    # **locals = 类体命名空间** ✅（方法已就位 ✅；globals 仍是模块字典 ✅）。
                    out.append("            PyObject *av = PyRun_String(" + c_string(_attr_src)
                               + ", Py_eval_input, crft_globals, crft_cns);")
                else:
                    out.append("            PyObject *av = PyRun_String(" + c_string(_attr_src)
                               + ", Py_eval_input, crft_globals, crft_globals);")
            else:
                out.append("            PyObject *av = " + _attr_expr + ";")
            out.append("            if (av == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            if (PyObject_SetAttrString(cls, " + q + attr_name + q + ", av) < 0) { Py_DECREF(av); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            if needs_ns:
                out.append("            if (crft_cns != NULL && PyDict_SetItemString(crft_cns, " + q + attr_name + q + ", av) < 0) { Py_DECREF(av); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(av);")
            out.append("        }")
        # **类体下标/属性赋值** ✅（`dispatch[int] = save_long` ✅）—— 按源码执行 ✅
        for _esrc, _enode in cls.get("expr_stmts") or ():
            out.append("        {")
            out.append("            PyObject *crft_esr = PyRun_String(" + c_string(_esrc)
                       + ", Py_file_input, crft_globals, crft_cns);")
            out.append("            if (crft_esr == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(crft_esr);")
            out.append("        }")
        # **类体 `del name`** ✅：把属性从类上删掉 ✅（以前整类回退 ✅）
        for _dnames, _dline in cls.get("dels") or ():
            for _dn in _dnames:
                # **每个 `del` 名字单独一个块**（#442 ✅）：以前块在循环外 ✅ ->
                # `del a; del b` 会**重复声明** `crft_dk` ✅ -> `error C2374: 重定义` ✅（实测 ✅）。
                out.append("        {")
                out.append("            PyObject *crft_dk = PyUnicode_FromString(" + c_string(_dn) + ");")
                out.append("            if (crft_dk == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
                if needs_ns:
                    out.append("            if (crft_cns != NULL) { if (PyDict_DelItem(crft_cns, crft_dk) < 0) PyErr_Clear(); }")
                out.append("            if (PyObject_DelAttr(cls, crft_dk) < 0) PyErr_Clear();")
                out.append("            Py_DECREF(crft_dk);")
                out.append("        }")
        # **property 链** ✅：整组成源码 exec 到**类命名空间** ✅（`@x.setter` 要看见前面的 `x` ✅），
        # 再把最终对象挂到类上 ✅（`x` 最终是 property ✅）。必须在 `cns` 释放**之前** ✅。
        for _pname, _psrc in cls.get("prop_groups") or ():
            out.append("        {")
            out.append("            PyObject *crft_pgr = PyRun_String(" + c_string(_psrc) + ", Py_file_input, crft_globals, crft_cns);")
            out.append("            if (crft_pgr == NULL) { Py_DECREF(crft_cns); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(crft_pgr);")
            out.append("            PyObject *crft_pgv = PyDict_GetItemString(crft_cns, " + q + _pname + q + ");")
            out.append("            if (crft_pgv == NULL) { Py_DECREF(crft_cns); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_INCREF(crft_pgv);")
            out.append("            if (PyObject_SetAttrString(cls, " + q + _pname + q + ", crft_pgv) < 0) { Py_DECREF(crft_pgv); Py_DECREF(crft_cns); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(crft_pgv);")
            out.append("        }")
        if needs_ns:
            out.append("        Py_DECREF(crft_cns);")
            out.append("        crft_cns = NULL;")

        # **原生方法描述符** ✅ —— 建类后挂上去 ✅（PyDescr_NewMethod 需要类对象 ✅）。
        # 好处 ✅：调用时 `self` 由**描述符**绑定 ✅ -> 省掉 Python 跳板帧 ✅。
        desc_index = 0
        for method_name, _gen in cls.get("methods", []):
            if method_name not in descriptors:
                continue
            if method_name in _deleted_names:
                desc_index += 1
                continue
            out.append("        {")
            out.append("            PyObject *crft_d = PyDescr_NewMethod((PyTypeObject *)cls, &crft_cls_" + c_ident(cls["name"]) + "_desc[" + str(desc_index) + "]);")
            out.append("            if (crft_d == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            if (PyObject_SetAttrString(cls, " + q + method_name + q + ", crft_d) < 0) { Py_DECREF(crft_d); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(crft_d);")
            out.append("        }")
            desc_index += 1
        # **类体里的 import** ✅ —— exec 到临时命名空间 ✅，再把里面的名字挂成类属性 ✅
        for imp_source in (cls.get("imports") or []):
            out.append("        {")
            out.append("            PyObject *crft_imp_ns = PyDict_New();")
            out.append("            if (crft_imp_ns == NULL) { Py_DECREF(cls); return -1; }")
            out.append("            PyObject *crft_imp_res = PyRun_String(" + c_string(imp_source) + ", Py_file_input, crft_globals, crft_imp_ns);")
            out.append("            if (crft_imp_res == NULL) { Py_DECREF(crft_imp_ns); Py_DECREF(cls); return -1; }")
            out.append("            Py_DECREF(crft_imp_res);")
            out.append("            PyObject *crft_imp_keys = PyDict_Keys(crft_imp_ns);")
            out.append("            if (crft_imp_keys == NULL) { Py_DECREF(crft_imp_ns); Py_DECREF(cls); return -1; }")
            out.append("            for (Py_ssize_t k = 0; k < PyList_GET_SIZE(crft_imp_keys); k++) {")
            out.append("                PyObject *key = PyList_GET_ITEM(crft_imp_keys, k);")
            out.append("                PyObject *val = PyDict_GetItemWithError(crft_imp_ns, key);")
            out.append("                if (val == NULL) continue;")
            out.append("                if (PyObject_SetAttr(cls, key, val) < 0) { Py_DECREF(crft_imp_keys); Py_DECREF(crft_imp_ns); Py_DECREF(cls); return -1; }")
            out.append("            }")
            out.append("            Py_DECREF(crft_imp_keys);")
            out.append("            Py_DECREF(crft_imp_ns);")
            out.append("        }")
        # **回退方法** ✅ —— 把源码 exec 进模块字典 ✅ -> 挂到类上 ✅ -> 删掉临时名 ✅
        for fb_name, fb_source, _fb_order in (cls.get("fallback_methods") or []):
            if fb_name in _deleted_names:
                continue
            out.append("        {")
            out.append("            PyObject *crft_fbm = PyRun_String(" + c_string(fb_source) + ", Py_file_input, crft_globals, crft_globals);")
            out.append("            if (crft_fbm == NULL) { Py_DECREF(cls); return -1; }")
            out.append("            Py_DECREF(crft_fbm);")
            out.append("            PyObject *crft_fbv = PyDict_GetItemString(crft_globals, " + q + fb_name + q + ");")
            out.append("            if (crft_fbv == NULL) { Py_DECREF(cls); return -1; }")
            out.append("            Py_INCREF(crft_fbv);")
            out.append("            if (PyObject_SetAttrString(cls, " + q + fb_name + q + ", crft_fbv) < 0) { Py_DECREF(crft_fbv); Py_DECREF(cls); return -1; }")
            out.append("            Py_DECREF(crft_fbv);")
            out.append("            if (PyDict_DelItemString(crft_globals, " + q + fb_name + q + ") < 0) { PyErr_Clear(); }")
            out.append("        }")
        # **只有注解的类体条目** ✅（`x: int` ✅）—— 建一个临时命名空间 exec 它们 ✅，
        # 把这个命名空间的 `__annotations__` 挂到类上 ✅（与源码执行语义一致 ✅）。
        ann_sources = cls.get("ann_only") or []
        if ann_sources:
            # **放进一个临时类体里 exec** ✅ —— 模块级的 `x: int` 会把注解写进
            # **模块的** `__annotations__` ✅（不是 locals ✅）-> 必须借一个类体 ✅
            _ann_head = ""
            if cls.get("future_annotations"):
                # **`from __future__ import annotations`** ✅：注解要存**字符串** ✅（与 CPython 一致 ✅）
                _ann_head = "from __future__ import annotations" + chr(10)
            ann_src = _ann_head + "class _CrftAnnTmp:" + chr(10) + chr(10).join("    " + line for line in ann_sources) + chr(10)
            out.append("        {")
            out.append("            PyObject *crft_ann_ns = PyDict_New();")
            out.append("            if (crft_ann_ns == NULL) { Py_DECREF(cls); return -1; }")
            out.append("            PyObject *crft_ann_res = PyRun_String(" + c_string(ann_src) + ", Py_file_input, crft_globals, crft_ann_ns);")
            out.append("            if (crft_ann_res == NULL) { Py_DECREF(crft_ann_ns); Py_DECREF(cls); return -1; }")
            out.append("            Py_DECREF(crft_ann_res);")
            out.append("            PyObject *crft_ann_cls = PyDict_GetItemString(crft_ann_ns, \"_CrftAnnTmp\");")
            out.append("            PyObject *crft_anns = crft_ann_cls ? PyObject_GetAttrString(crft_ann_cls, \"__annotations__\") : NULL;")
            out.append("            Py_XDECREF(crft_anns);")
            out.append("            crft_anns = crft_ann_cls ? PyObject_GetAttrString(crft_ann_cls, \"__annotations__\") : NULL;")
            out.append("            if (crft_anns != NULL && PyObject_SetAttrString(cls, \"__annotations__\", crft_anns) < 0) { Py_DECREF(crft_ann_ns); Py_DECREF(cls); return -1; }")
            out.append("            Py_DECREF(crft_ann_ns);")
            out.append("        }")
        # **类体里的类** ✅ —— 源码 exec 到模块字典 ✅，再挂到外层类上 ✅，最后把模块字典里的临时名删掉 ✅
        for inner_name, _order, inner_source in (cls.get("inner_classes") or []):
            out.append("        {")
            out.append("            PyObject *crft_inner_src = PyRun_String(" + c_string(inner_source) + ", Py_file_input, crft_globals, crft_globals);")
            out.append("            if (crft_inner_src == NULL) { Py_DECREF(cls); return -1; }")
            out.append("            Py_DECREF(crft_inner_src);")
            out.append("            PyObject *crft_inner = PyDict_GetItemString(crft_globals, " + q + inner_name + q + ");")
            out.append("            if (crft_inner == NULL) { Py_DECREF(cls); return -1; }")
            out.append("            Py_INCREF(crft_inner);")
            out.append("            if (PyObject_SetAttrString(cls, " + q + inner_name + q + ", crft_inner) < 0) { Py_DECREF(crft_inner); Py_DECREF(cls); return -1; }")
            out.append("            Py_DECREF(crft_inner);")
            out.append("            if (PyDict_DelItemString(crft_globals, " + q + inner_name + q + ") < 0) { PyErr_Clear(); }")
            out.append("        }")
        # **`__set_name__` 钩子** ✅：CPython 在**建类时**对类字典里每个值调 `__set_name__(owner, name)` ✅；
        # 我们的属性/方法都是**建类后**挂的 ✅ -> 必须补调 ✅（否则描述符拿不到自己的名字 ✅ —— 实测 ✅）。
        out.append("        {")
        out.append("            PyObject *crft_dict = (PyObject *)((PyTypeObject *)cls)->tp_dict;")
        out.append("            PyObject *crft_items = crft_dict ? PyDict_Items(crft_dict) : NULL;")
        out.append("            if (crft_items == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
        out.append("            for (Py_ssize_t crft_si = 0; crft_si < PyList_GET_SIZE(crft_items); crft_si++) {")
        out.append("                PyObject *crft_pair = PyList_GET_ITEM(crft_items, crft_si);")
        out.append("                PyObject *crft_key = PyTuple_GET_ITEM(crft_pair, 0);")
        out.append("                PyObject *crft_val = PyTuple_GET_ITEM(crft_pair, 1);")
        out.append("                PyObject *crft_sn = PyObject_GetAttrString(crft_val, \"__set_name__\");")
        out.append("                if (crft_sn == NULL) {")
        out.append("                    if (PyErr_ExceptionMatches(PyExc_AttributeError)) PyErr_Clear();")
        out.append("                    else { Py_DECREF(crft_items); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
        out.append("                } else {")
        out.append("                    PyObject *crft_snr = PyObject_CallFunctionObjArgs(crft_sn, cls, crft_key, NULL);")
        out.append("                    Py_DECREF(crft_sn);")
        out.append("                    if (crft_snr == NULL) { Py_DECREF(crft_items); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
        out.append("                    Py_DECREF(crft_snr);")
        out.append("                }")
        out.append("            }")
        out.append("            Py_DECREF(crft_items);")
        out.append("        }")
        # **隐式 staticmethod** ✅：CPython 对 `__new__` 自动套 staticmethod ✅ ——
        # 我们是建类后自己挂的 ✅ -> 不套的话 `Meta.__new__` 会被当成实例方法 ✅，
        # 建类时报「descriptor '__new__' ... doesn't apply to a 'type' object」✅（实测 ✅）。
        if any(_mn == "__new__" for _mn, _mg in cls.get("methods") or ()) or any(
            _fb_name == "__new__" for _fb_name, _fb_src, _fb_line in cls.get("fallback_methods") or ()
        ):
            # **原生描述符要取裸 PyCFunction** ✅：staticmethod 包描述符时 ✅，
            # 调用方传进来的是**类型**（不是类的实例 ✅）-> 描述符类型检查直接拒 ✅。
            _nw_is_desc = "__new__" in descriptors
            _nw_desc_idx = 0
            for _mn3, _mg3 in cls.get("methods", []):
                if _mn3 not in descriptors:
                    continue
                if _mn3 == "__new__":
                    break
                _nw_desc_idx += 1
            out.append("        {")
            if _nw_is_desc:
                out.append("            PyObject *crft_nw = PyCFunction_NewEx(&crft_cls_" + c_ident(cls["name"]) + "_desc[" + str(_nw_desc_idx) + "], NULL, NULL);")
            else:
                out.append("            PyObject *crft_nw = PyObject_GetAttrString(cls, \"__new__\");")
            out.append("            if (crft_nw != NULL) {")
            out.append("                PyObject *crft_nwm = PyStaticMethod_New(crft_nw);")
            out.append("                Py_DECREF(crft_nw);")
            out.append("                if (crft_nwm == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("                if (PyObject_SetAttrString(cls, \"__new__\", crft_nwm) < 0) { Py_DECREF(crft_nwm); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("                Py_DECREF(crft_nwm);")
            out.append("            } else { PyErr_Clear(); }")
            out.append("        }")
        # **隐式 classmethod** ✅：CPython 对 `__init_subclass__` / `__class_getitem__` 自动套 classmethod ✅。
        # 我们是建类后自己挂的方法 ✅ -> 要显式包一层 ✅（否则 `class C(Base, tag=...)` 会报
        # 「unbound method ... needs an argument」✅ —— 实测 ✅）。
        for _cm_name in ("__init_subclass__", "__class_getitem__"):
            if not any(_mn == _cm_name for _mn, _mg in cls.get("methods") or ()):
                continue
            _cm_is_desc = _cm_name in descriptors
            _cm_desc_idx = 0
            for _mn2, _mg2 in cls.get("methods", []):
                if _mn2 not in descriptors:
                    continue
                if _mn2 == _cm_name:
                    break
                _cm_desc_idx += 1
            out.append("        {")
            if _cm_is_desc:
                # **原生方法描述符** ✅：包的是 `PyDescr_NewMethod` ✅ -> 再当 classmethod 用会
                # 绑到实例上 ✅（「doesn't apply to a 'type' object」✅）。要拿**裸 PyCFunction** ✅。
                out.append("            PyObject *crft_cm = PyCFunction_NewEx(&crft_cls_" + c_ident(cls["name"]) + "_desc[" + str(_cm_desc_idx) + "], NULL, NULL);")
            else:
                out.append("            PyObject *crft_cm = PyObject_GetAttrString(cls, " + q + _cm_name + q + ");")
            out.append("            if (crft_cm != NULL) {")
            out.append("                PyObject *crft_cmw = PyClassMethod_New(crft_cm);")
            out.append("                Py_DECREF(crft_cm);")
            out.append("                if (crft_cmw == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("                if (PyObject_SetAttrString(cls, " + q + _cm_name + q + ", crft_cmw) < 0) { Py_DECREF(crft_cmw); Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("                Py_DECREF(crft_cmw);")
            out.append("            } else { PyErr_Clear(); }")
            out.append("        }")
        if cls.get("inherited"):
            # **抽象类重算** ✅：方法是我们**建类之后**才挂上去的 ✅，`ABCMeta.__new__` 在建类时
            # 看不见它们 ✅ -> `__abstractmethods__` 为空 ✅ -> 抽象基类居然能实例化 ✅（实测 ✅）。
            # 挂完方法后调用 CPython 自己的 `_abc._abc_init` 重算一次 ✅（与 abc.py 同一入口 ✅）。
            out.append("        {")
            out.append("            PyObject *crft_abcmod = PyImport_ImportModule(\"abc\");")
            out.append("            if (crft_abcmod != NULL) {")
            out.append("                PyObject *crft_abcm = PyObject_GetAttrString(crft_abcmod, \"ABCMeta\");")
            out.append("                Py_DECREF(crft_abcmod);")
            out.append("                if (crft_abcm != NULL) {")
            out.append("                    int crft_isabc = PyObject_IsSubclass((PyObject *)Py_TYPE(cls), crft_abcm);")
            out.append("                    Py_DECREF(crft_abcm);")
            out.append("                    if (crft_isabc > 0) {")
            out.append("                        PyObject *crft_mod2 = PyImport_ImportModule(\"_abc\");")
            out.append("                        if (crft_mod2 != NULL) {")
            out.append("                            PyObject *crft_init = PyObject_GetAttrString(crft_mod2, \"_abc_init\");")
            out.append("                            Py_DECREF(crft_mod2);")
            out.append("                            if (crft_init != NULL) {")
            out.append("                                PyObject *crft_ar = PyObject_CallOneArg(crft_init, cls);")
            out.append("                                Py_DECREF(crft_init);")
            out.append("                                if (crft_ar == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("                                Py_DECREF(crft_ar);")
            out.append("                            } else { PyErr_Clear(); }")
            out.append("                        } else { PyErr_Clear(); }")
            out.append("                    } else if (crft_isabc < 0) { PyErr_Clear(); }")
            out.append("                }")
            out.append("            } else { PyErr_Clear(); }")
            out.append("        }")
        # **类装饰器** ✅：建类之后按逆序应用 ✅（@a @b class C -> a(b(C)) ✅）
        for segment in reversed(cls.get("decorators") or []):
            out.append("        {")
            out.append("            PyObject *dec = PyRun_String(" + c_string(segment) + ", Py_eval_input, crft_globals, crft_globals);")
            out.append("            if (dec == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            PyObject *nv = PyObject_CallOneArg(dec, cls);")
            out.append("            Py_DECREF(dec);")
            out.append("            if (nv == NULL) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
            out.append("            Py_DECREF(cls);")
            out.append("            cls = nv;")
            out.append("        }")
        out.append("        if (PyDict_SetItemString(crft_globals, " + q + cls["name"] + q + ", cls) < 0) { Py_DECREF(cls); Py_DECREF(m); return NULL; }")
        out.append("        Py_DECREF(cls);")
        out.append("    }")
        maker_lines = [
            line.replace("Py_DECREF(m); return NULL;", "return -1;")
            for line in out
        ]
        # **错误标签不能塞在 return 0 之前** ✅ —— 否则成功路径也会 fall through 到 `return -1` ✅（实测 ✅）
        out = saved_out
        class_makers.append((cls["name"], maker_lines, maker_error_label))
    out.append("    return m;")
    out.append("}")
    if alias_init:
        out.append("")
        out.append("PyMODINIT_FUNC " + alias_init + "(void) {")
        out.append("    return " + init_symbol + "();")
        out.append("}")
    # **类创建函数定义** ✅（放在 init 之后 ✅ —— 前面已有前置声明 ✅）
    for cls_name, maker_lines, needs_label in class_makers:
        out.append("")
        out.append("static int crft_make_" + c_ident(cls_name) + "(void) {")
        # **类创建函数里用到的 interned 属性名要在这里声明** ✅ ——
        # 它们是 `static` **函数内**变量 ✅，声明在别的函数里这个函数看不见 ✅
        # （实测：`crft_an_v_local` 未声明 ✅）。初始化仍是"用前检查" ✅（幂等 ✅）。
        _attrs = set()
        for _line in maker_lines:
            _pos = 0
            while True:
                _idx = _line.find("crft_an_", _pos)
                if _idx < 0:
                    break
                _end = _idx
                while _end < len(_line) and (_line[_end].isalnum() or _line[_end] == "_"):
                    _end += 1
                _attrs.add(_line[_idx:_end])
                _pos = _end
        for _ref in sorted(_attrs):
            out.append("    static PyObject *" + _ref + " = NULL;")
        out.extend(maker_lines)
        out.append("    return 0;")
        if needs_label:
            out.append("crft_error:")
            out.append("    return -1;")
        out.append("}")
    # **常量池的静态声明** ✅ —— 放在 include 之后 ✅（必须在文件作用域 ✅）
    emit_pool_statics(out, consts)

    # **实例结构体也必须在函数体之前** ✅ —— 属性快路径要按偏移解引用 ✅
    declarations = []
    for cls in (classes or []):
        class_slots = list(cls.get("slots") or ())
        class_struct = "crft_inst_" + c_ident(cls["name"])
        declarations.append("typedef struct {")
        declarations.append("    PyObject_HEAD")
        for index, _slot in enumerate(class_slots):
            declarations.append("    PyObject *s" + str(index) + ";")
        declarations.append("} " + class_struct + ";")
        declarations.append("static PyObject *crft_type_" + c_ident(cls["name"]) + " = NULL;")
        declarations.append("")
    # **类创建函数的前置声明** ✅ —— 模块体里要调用它们 ✅（定义在 init 之后 ✅）
    for cls in (classes or []):
        declarations.append("static int crft_make_" + c_ident(cls["name"]) + "(void);")
    if classes:
        declarations.append("")
    if declarations:
        index = 0
        for i, line in enumerate(out):
            if line.startswith("#include"):
                index = i + 1
        out[index:index] = [""] + declarations
    return nl.join(out) + nl


class FunctionGen:
    """生成一个函数的 C 代码 ✅。"""

    def __init__(self, func_name, params, body, scope, consts=None, use_pool=True,
                 class_methods=None, self_attr_writes=None, method_mode=False,
                 class_methods_all=None,
                 known_classes=None, class_attr_types=None, enclosing_class=None, package="", lambda_names=None,
                 cell_names=None, inner_sites=None, closure_names=None, lambda_captures=None,
                 genexp_captures=None, deleted_locals=None, mdef_names=None,
                 cells_only=None, int_safe=None, str_safe=None, default_cells=None,
                 module_names=None):
        # **所在模块的包名** ✅（相对导入要解析成绝对名 ✅）
        self.package = package or ""
        # **模块级绑定的名字** —— 用来判断"这个名字还是不是内建"
        # （`len = my_len` 写在模块里，函数里的 `len(x)` 就不是内建了）。
        self.module_names = set(module_names or ())
        # **lambda 名字表** ✅（(行, 列) -> 模块级函数名 ✅）
        self.lambda_names = dict(lambda_names or {})
        # **闭包** ✅：本函数里"住在 cell 字典里"的局部 ✅ / 嵌套 def 的登记表 ✅ / 自己捕获的名字 ✅
        self.cell_names = set(cell_names or ())
        # 默认值住在 cell 字典里的参数（#153）：参数名 -> cells 键。
        self.default_cells = dict(default_cells or {})
        self.inner_sites = dict(inner_sites or {})
        # **lambda 捕获表** ✅（(行, 列) -> 捕获的名字 ✅）
        self.lambda_captures = dict(lambda_captures or {})
        # **生成器表达式的捕获表** ✅（(行, 列) -> 捕获的名字 ✅）
        self.genexp_captures = dict(genexp_captures or {})
        self.closure_names = set(closure_names or ())
        # **只住 cell 字典的名字** ✅（被内层 `nonlocal` 写过 ✅）—— 读/写都走字典 ✅
        self.cells_only: set = set(cells_only or ())
        # **可以只用 int64 表示的局部** ✅（来自 intflow 分析 ✅）—— 见 #160 ✅
        # **住 cell 字典的名字不参与** ✅ —— cell 里存的是**对象** ✅，
        # 只留 C 值会让内层/闭包看到旧值或 `None` ✅（实测：闭包测试全挂 ✅）。
        self.int_safe: set = set(int_safe or ()) - self.cell_names - self.cells_only - self.closure_names
        # **肯定是字符串的局部** ✅（`s = s + t` 原地追加特化用 ✅）
        self.str_safe: set = set(str_safe or ())
        # **结构性复杂就不优化** ✅ —— 嵌套 def / lambda 捕获 / 推导式捕获 / 类工厂 都会
        # 以"对象"形式间接访问局部 ✅，只留 C 值会让它们看到旧值 ✅（实测崩溃 ✅）。
        if self.inner_sites or self.lambda_captures or self.genexp_captures:
            self.int_safe = set()
        self.int64_index = 0
        # **`METH_FASTCALL`** ✅（#189 ✅）：真 = 用新签名（不建 tuple ✅）
        self.fastcall = False
        # **绑定结束的落点标签** ✅（快路径跳到它 ✅）
        self.bound_label = ""
        # **单参直调的复用元组** ✅（每个调用点一个 ✅）：省掉每次 `PyTuple_New` ✅。
        self.static_tuples: list = []
        # **`crft_shifted` 是否真的声明过** ✅（清理段要用同一个判据 ✅）
        self.used_shifted = False
        self.cells_var = ""
        self.func_name = func_name
        # **原生方法描述符模式** ✅：`self` 从 C 的 `self` 参数拿 ✅（不再是 args[0] ✅）
        self.method_mode = bool(method_mode)
        # **跨类直调表** ✅（module 级共享 ✅ —— 类先编译 ✅，函数后编译就能看到 ✅）。
        self.class_methods_all = class_methods_all if class_methods_all is not None else {}
        # **直调优化** ✅：本类已 AOT 的方法（名字 -> C 函数名 ✅）与"被赋过值的 self 属性" ✅。
        # 只有**没被 self.X = ... 覆盖**的方法才敢直调 ✅（否则会绕过实例属性 ✅ -> 语义偏差 ✅）。
        # **保持引用** ✅（不复制 ✅）—— 类方法是一个个生成的 ✅，
        # 复制的话后面生成的兄弟方法看不见 ✅（直调只能用到"已经生成"的 ✅，避免引用未定义符号 ✅）。
        self.class_methods = class_methods if class_methods is not None else {}
        self.self_attr_writes = set(self_attr_writes or ())
        # **常量池** ✅（同一模块的生成器共用一个 ✅ —— 见 driver ✅）
        self.consts = consts if consts is not None else ConstantPool()
        # **A/B 开关** ✅：关掉就退回"每次新建" ✅（基准对照用 ✅，产品默认开 ✅）
        self.use_pool = use_pool and consts is not None
        self.params = params
        self.body = body
        self.scope = scope
        self.lines: list[str] = []
        self.tmp_index = 0
        self.tmp_names: list[str] = []
        # **临时量复用**：只复用「被显式置 NULL」且**中间没有进出过 C 块**的槽位
        # （epoch 在每次出现 { 或 } 时 +1；epoch 对不上就作废 —— 那条路径上槽位可能还有值）。
        self.release_epoch = 0
        self.free_temps: list = []      # [(epoch, name)]
        self.free_names: set = set()
        self.helper_names: list[str] = []
        self.int_helpers: list[str] = []
        # **int64 临时量** ✅ —— range 快路径的计数器 ✅（函数顶部 long long 声明 ✅）
        self.int64_helpers: list[str] = []
        self.declared_attrs: set = set()
        self.try_blocks: list = []
        # **try 标签用单调计数器** ✅ —— `try_id` 是**分派编号**（可能重复 ✅ 比如同一段
        # finally 体被内联多份 ✅），而 C 标签必须**全函数唯一** ✅（`C2045` ✅ 实测 ✅）。
        self.try_label_index = 0
        self.with_blocks: list = []
        # **finally 块栈** ✅ —— return/break/continue 要先把它们跑掉 ✅
        self.finally_blocks: list = []
        # **所有 finally 块** ✅（分派处要按编号找到它 ✅ —— 生成结束时栈已清空 ✅）
        self.finally_all: list = []
        # **finally 体的副本编号** —— 每次内联都用新编号改标签（#197）
        self.finally_copy_seq = 0
        # **生成器表达式的辅助函数** ✅（名字 -> 源码 ✅ —— 模块 init 里建出来 ✅）
        self.genexp_sources: dict = {}
        # **裸 raise 需要"当前异常"** ✅（用到才声明 ✅）
        self.needs_cur_exc = False
        # **本函数用到的内部属性名** ✅（ref -> 显示名 ✅；诊断/审计用 ✅）
        self.attr_used: dict = {}
        # **会被 `del` 的局部名** ✅ —— 读它们时要检查 NULL ✅（UnboundLocalError ✅）
        self.deleted_locals = set(deleted_locals or ())
        # **读之前可能未绑定**的局部（#452）：None 表示"没分析过 -> 全都查"（安全优先）✅
        self.maybe_unbound: set | None = None
        # **模块级控制流里的 def** ✅（(行, 列) -> {内部名, 公开名} ✅）
        self.mdef_names: dict = dict(mdef_names or {})
        # **match 语句的标签编号** ✅
        self.match_index = 0
        # **模块体控制流里的类** ✅（(行, 列) -> 源码 ✅）
        self.inline_class_sources: dict = {}
        # **类工厂** ✅（函数里捕获外层局部的类 ✅）
        self.class_factories: dict = {}
        # **模块体每条语句结束的行数** ✅（类按源码位置插入用 ✅）
        self.stmt_marks: list = []
        # **类信息** ✅：名字 -> {属性名: 槽位下标} ✅（属性快路径用 ✅）
        self.known_classes: dict = dict(known_classes or {})
        # **类属性类型事实**（类名 -> 属性 -> 类名）：`self.child.x` 这类链式读靠它走槽位
        self.class_attr_types: dict = dict(class_attr_types or {})
        # 本方法所属的类 ✅（`self` 的静态类型 ✅）
        self.enclosing_class = enclosing_class
        # **局部变量的静态类型** ✅（只做乐观推断 ✅ —— 运行时还有 type check 兜底 ✅）
        self.local_types: dict = {}
        # **推导式作用域栈** ✅ —— 每层推导式一个 {名字: C 临时变量} ✅
        # （Python 3 的推导式有**独立作用域** ✅ -> 目标名不能污染函数局部 ✅）
        self.comp_scopes: list = []
        # **用到的模块全局/内建名字** ✅ —— 编译期收集 ✅，模块 init 里 intern 成静态键 ✅
        # （否则每次取名字都要 `PyUnicode_InternFromString` ✅ 真开销 ✅）
        self.global_names: set = set()
        self.loop_stack: list = []
        self.loop_index = 0
        self.label_index = 0
        # **名字绑定标注** —— IR 上的第一份静态事实（local / cell / global / builtin / comp）。
        # 就地标注；codegen 只把它当**额外的保守判断**（原有回退判断保持不变），所以标错也不改语义。
        self.ir_stats: dict = {}
        if body:
            # **一次调用跑完 IR 优化遍**（标注 -> 常量传播），统计记在 self.ir_stats 里。
            body = optimize.optimize_body(body, self)
            self.body = body

    # ---------- 基础设施 ----------
    def emit(self, line: str) -> None:
        self.lines.append("    " + line)
        # 任何 { 或 } 都可能改变「这条路径上槽位是否为空」，所以 epoch 一律推进（保守）
        if "{" in line or "}" in line:
            self.release_epoch += 1
        match = _TEMP_NULL_RE.match(line.strip())
        if match:
            name = match.group(1)
            if name not in self.free_names:
                self.free_names.add(name)
                self.free_temps.append((self.release_epoch, name))

    def new_tmp(self) -> str:
        """新临时量 —— **优先复用**同一个 C 块里刚被释放的槽位。

        为什么安全：只有 `crft_tN = NULL;` 这一行能证明「槽位是空的」（所有权已转移或被释放）；
        而只要中间进出过任何 `{` / `}`，这条证明对**当前路径**就不再成立（另一支可能没走到释放点），
        所以 epoch 变了就作废。回收站是 LIFO，天然贴近「刚用完就复用」。
        """
        while self.free_temps:
            epoch, name = self.free_temps[-1]
            if epoch != self.release_epoch:
                self.free_temps.pop()
                self.free_names.discard(name)
                continue
            self.free_temps.pop()
            self.free_names.discard(name)
            return name
        name = "crft_t" + str(self.tmp_index)
        self.tmp_index += 1
        self.tmp_names.append(name)
        return name

    def new_helper(self) -> str:
        """额外的清理变量 ✅（迭代器等 ✅）—— 也要在出口 DECREF ✅。"""
        name = "crft_h" + str(self.label_index)
        self.label_index += 1
        if getattr(self, "gen_mode", False):
            # **生成器**：迭代器必须活过 `yield` -> 放进结构体槽位（第 42 轮）
            return self.gen_slot("h_" + name)
        self.helper_names.append(name)
        return name

    def gen_slot(self, key: str) -> str:
        """生成器的结构体槽位表达式（`gen->gN`）—— 同名 key 复用同一个槽位。"""
        if getattr(self, "gen_slot_order", None) is None:
            self.gen_slots = {}
            self.gen_slot_order = []
        slots = self.gen_slots
        if key not in slots:
            slots[key] = len(self.gen_slot_order)
            self.gen_slot_order.append(key)
        return "gen->g" + str(slots[key])

    def local_var(self, name: str) -> str:
        if getattr(self, "gen_mode", False):
            # **生成器**：局部变量（含参数）必须跨 `yield` 存活 -> 结构体槽位（第 42 轮）
            return self.gen_slot("v_" + c_ident(name))
        return c_ident(name)

    def name_is_shadowed(self, name: str) -> bool:
        """这个名字在本函数里**不是内建**（参数/局部/cell/闭包/推导式/被 del 过）。

        为什么必须查：`len` / `range` / `int` / `type` 这类直译快路径只比对**名字字符串**，
        `def f(len, xs): return len(xs)` 会被静默翻成 `PyObject_Length(xs)` —— 实测返回 2
        而源码返回 99。这是**错值**，不是慢。

        也覆盖**模块级**同名绑定（`len = my_len`）—— driver 把 `module_bindings()` 传进来。
        只剩一个理论缺口：运行期从外部改模块属性（`mod.len = ...`），那需要在运行期做守卫，
        代价大于收益，不做。
        """
        if name in self.module_names:
            return True
        if name in self.scope.locals_:
            return True
        if name in self.cell_names or name in self.cells_only or name in self.closure_names:
            return True
        if name in self.deleted_locals:
            return True
        return self.comp_var(name) is not None

    def node_is_builtin(self, node) -> bool:
        """这个 name 节点**仍然指向内建**吗 —— IR 标注 + 原回退判断双保险。

        标注来自 `optimize.annotate_bindings`（分析期事实）；没有标注时（模块体、手写 IR）
        退回 `name_is_shadowed` 的字符串判断，行为与以前完全一致。
        """
        if node is None or node.kind != "name":
            return False
        binding = node.get("binding")
        if binding is not None and binding != "builtin":
            return False
        return not self.name_is_shadowed(node.get("id"))

    def is_str_name(self, node) -> bool:
        """这个名字确定是 str 吗 —— **优先读 IR 类型事实**，退回旧的 `str_safe` 集合。

        `ty == "str"` 表示「每个赋值点产出的都是 str」，所以在自拼接处左值一定是 unicode
        （`PyUnicode_Append` 对非 unicode 左值会报内部错误）。
        """
        if node is None or node.kind != "name":
            return False
        if node.get("ty") == "str":
            return True
        return node.get("id") in self.str_safe

    def is_int_name(self, node) -> bool:
        """这个 name 节点是不是「不装箱的整数」局部 —— **优先读 IR 标注**。

        标注由 `optimize.optimize_body` 从 `intflow` 的结论落到 IR 上（只标 True）；
        手写 IR / 模块体没有标注时退回 `self.int_safe` 集合，行为与以前一致。
        """
        if node is None or node.kind != "name":
            return False
        if node.get("int_safe"):
            return True
        return node.get("id") in self.int_safe

    _INT_CALL_NAMES = ("len", "ord", "abs", "min", "max")

    def _int_builtin_call(self, node):
        """认出 `len/ord/abs/min/max(纯实参)` -> `(名字, 实参节点列表)`，否则 None。

        实参必须是**名字或 int64 字面量**（纯）：C 值路径判不可用时会重算装箱版本，
        有副作用的实参就会被算两次（与 intflow 的 `_int_call_ok` 同一条约束）。
        """
        if node is None or node.kind != "call" or node.get("keywords"):
            return None
        kids = list(node.kids or ())
        if len(kids) < 2:
            return None
        func = kids[0]
        if not self.node_is_builtin(func):
            return None
        name = func.get("id")
        if name not in self._INT_CALL_NAMES:
            return None
        args = kids[1:]
        if len(args) != (1 if name in ("len", "ord", "abs") else 2):
            return None
        for arg in args:
            if name in ("len", "ord"):
                if arg is None or arg.kind != "name" or arg.get("ctx") != "load":
                    return None
            elif self._int_operand(arg) is None:
                return None
        return name, args

    def _is_len_of_name(self, node) -> bool:
        """`len(<局部名字>)` 且 `len` 没被遮蔽 —— 整数流分析只放行这种形状。

        只收名字是**语义要求**：`emit_int_assign` 判「不可用」时会重算一遍装箱版本，
        实参若有副作用就会被算两次（见 intflow._len_of_pure 的注释）。
        """
        if node is None or node.kind != "call" or node.get("keywords"):
            return False
        kids = node.kids or []
        if len(kids) != 2:
            return False
        if not self.node_is_builtin(kids[0]) or kids[0].get("id") != "len":
            return False
        arg = kids[1]
        return arg is not None and arg.kind == "name" and arg.get("ctx") == "load"

    def release_temp(self, name: str) -> None:
        """**用完就放**：DECREF 并置 NULL —— 同时把这个槽位交回复用池。

        为什么值得：以前这些操作数临时量要活到函数出口（出口清理里有它们），
        既抬高峰值引用，也占着槽位不能复用。CPython 是"用完即弹栈"，这里对齐它。
        """
        if not name:
            return
        self.emit("Py_DECREF(" + name + ");")
        self.emit(name + " = NULL;")

    def new_static_tuple(self) -> str:
        """**每个调用点一个静态元组** ✅（懒创建 ✅，只给"目标一定是 AOT 函数"的直调用 ✅）。"""
        name = "crft_stup" + str(len(self.static_tuples))
        self.static_tuples.append(name)
        return name

    def new_int_helper(self) -> str:
        """int 临时变量 ✅（比较结果等 ✅）。"""
        name = "crft_i" + str(self.label_index)
        self.label_index += 1
        self.int_helpers.append(name)
        return name

    # ---------- 参数绑定 ----------
    def fastcall_ok(self) -> bool:
        """**能不能切 `METH_FASTCALL`** ✅（#189 ✅）—— 只认**简单签名** ✅：

        无默认值 ✅ 无 `*args` ✅ 无 `**kw` ✅ 无仅关键字 ✅。
        （复杂签名继续走 `METH_VARARGS` ✅，语义完全不变 ✅。）
        """
        params = self.params or {}
        if params.get("vararg") or params.get("kwarg") or params.get("kwonly"):
            return False
        if any(item is not None for item in params.get("defaults", []) or []):
            return False
        if any(item is not None for item in params.get("kwdefaults", []) or []):
            return False
        return True

    def fast_positional(self) -> list:
        """快路径要绑定的**位置参数名** ✅（方法描述符模式下 `self` 从 C 的 self 拿 ✅）。"""
        names = list((self.params or {}).get("names", []) or [])
        if self.method_mode and names and names[0] == "self":
            return names[1:]
        return names

    def emit_binding(self) -> None:
        """把 args/kwargs 绑定到参数变量 ✅。"""
        params = self.params
        names = list(params.get("names", []))
        defaults = list(params.get("defaults", []))
        kwdefaults = list(params.get("kwdefaults", []))
        kwonly = list(params.get("kwonly", []))
        vararg = params.get("vararg")
        kwarg = params.get("kwarg")
        # **方法描述符模式** ✅：self 从 C 的 `self` 拿 ✅ -> 位置参数整体左移一位 ✅
        # **方法的第一个参数就是实例** ✅ —— 不管它叫 `self` 还是别的名字 ✅
        # （Python 语义 ✅；以前只认字面名 `self` ✅ -> `def total(items_self)` 会报
        # `missing required argument` ✅ 实测 ✅）。
        base = 1 if (self.method_mode and names) else 0
        n_pos = len(names)
        # **位置-only 参数**（#427）：只能按位置传 ✅
        _posonly = int(params.get("posonly") or 0)
        _posonly = min(_posonly, n_pos)

        self.emit("/* --- 参数绑定 --- */")
        # **FASTCALL 下这两个声明在函数序言里发** ✅ —— 快路径 `goto` 会**跳过**这里 ✅，
        # 若在这里声明 ✅ -> 变量**未初始化** ✅ -> 出口 `Py_XDECREF(野指针)` ✅
        # （实测：同一函数**第二次调用**必崩 ✅）。
        if not bool(getattr(self, "fastcall", False)):
            self.emit("PyObject *crft_kw = NULL;")
            self.emit("PyObject *crft_kwv = NULL;")
        if base:
            self.emit("PyObject *crft_shifted = NULL;")
            # **记下"真的声明了"** ✅ —— 清理段必须和这里**完全对应** ✅
            # （以前按 `method_mode` 判 ✅ -> 参数不叫 self 时不声明却清理 ✅ -> `C2065` ✅）
            self.used_shifted = True
        # **多余的位置参数必须报错**（#427）：以前**静默忽略** ✅
        # -> `f(1, 2, 3)` 对 `def f(a, b)` 直接算出 3 ✅（源码是 TypeError ✅）✅。
        # 快路径只在**数目刚好**时 `goto` ✅，所以这里是在**绑定之前**统一挡掉 ✅。
        if not vararg:
            _npos_msg = str(n_pos - base)
            _fn = c_string(str(getattr(self, "func_name", "<func>")))
            # **方法模式下 unbound 调用会多一个 self 位置参数**（#427 ✅）：
            # 比如 `__init_subclass__` 由类创建代码按普通函数调用 ✅（cls 在 args[0] ✅）✅。
            _limit = _npos_msg + (" + ((self != NULL) ? 0 : 1)" if base else "")
            self.emit("if (PyTuple_GET_SIZE(args) > " + _limit + ") {")
            self.emit("    PyErr_Format(PyExc_TypeError, \"%s() takes " + _npos_msg + " positional argument" + ("" if _npos_msg == "1" else "s") + " but %d were given\", " + _fn + ", (int)PyTuple_GET_SIZE(args));")
            self.emit("    goto crft_error;")
            self.emit("}")
        # **全位置参数 + 无默认值** ✅ -> **绑定快路径** ✅（#155 ✅）
        # 注意：必须在**所有局部声明之后** ✅ —— 跳过一个带初始化的声明会留下未初始化变量 ✅（实测崩溃 ✅）。
        # **方法描述符（base=1）不走快路径** ✅ —— self 的绑定在下面那段 if/else 里 ✅，
        # 跳过去会让 `v_self` 保持 NULL ✅ -> 方法体里一访问属性就崩 ✅（实测 ✅）。
        # **cells_only 的参数也不行** ✅（要写 cell 字典 ✅）。
        need_fast = (not base and not vararg and not kwarg and not kwonly
                     and not any(item is not None for item in defaults)
                     and not any(item is not None for item in kwdefaults)
                     and not (set(names) & set(self.cells_only)))
        if need_fast:
            n_required = len(names) - base
            self.emit("if (kwargs == NULL && PyTuple_GET_SIZE(args) == " + str(n_required) + ") {")
            for i, name in enumerate(names):
                if base and i == 0:
                    continue
                var = self.local_var(name)
                self.emit("    " + var + " = PyTuple_GET_ITEM(args, " + str(i - base) + ");")
                self.emit("    Py_INCREF(" + var + ");")
            self.emit("    goto crft_bound_" + str(self.label_index) + ";")
            self.emit("}")
        # **空 kwargs 不复制** ✅ —— 类方法的跳板是 `def tb(self, *args, **kwargs)` ✅，
        # 调它时 kwargs 永远是个 dict ✅（哪怕是空 dict ✅）→ 每次都 PyDict_Copy ✅（一次真分配 ✅）。
        self.emit("if (kwargs != NULL && PyDict_GET_SIZE(kwargs) > 0) {")
        self.emit("    crft_kw = PyDict_Copy(kwargs);")
        self.emit("    if (crft_kw == NULL) goto crft_error;")
        self.emit("}")

        if base:
            # **self 从 C self 拿** ✅（描述符调用 ✅）；
            # 兜底 ✅：`tp_new` 是 unbound 调用 ✅（self 在 args[0] ✅）-> 这里才复制一次 ✅。
            var = self.local_var(names[0])
            self.emit("/* self（方法描述符 ✅）*/")
            self.emit("if (self != NULL) {")
            self.emit("    " + var + " = self;")
            self.emit("    Py_INCREF(" + var + ");")
            self.emit("} else {")
            self.emit("    if (PyTuple_GET_SIZE(args) < 1) {")
            self.emit("        PyErr_SetString(PyExc_TypeError, \"crft: missing self\");")
            self.emit("        goto crft_error;")
            self.emit("    }")
            self.emit("    " + var + " = PyTuple_GET_ITEM(args, 0);")
            self.emit("    Py_INCREF(" + var + ");")
            self.emit("    crft_shifted = PyTuple_GetSlice(args, 1, PyTuple_GET_SIZE(args));")
            self.emit("    if (crft_shifted == NULL) goto crft_error;")
            self.emit("    args = crft_shifted;")
            self.emit("}")

        for i, name in enumerate(names):
            if base and i == 0:
                continue
            var = self.local_var(name)
            offset = i - base
            self.emit("/* " + name + " */")
            self.emit("if (" + str(offset) + " < PyTuple_GET_SIZE(args)) {")
            self.emit("    " + var + " = PyTuple_GET_ITEM(args, " + str(offset) + ");")
            self.emit("    Py_INCREF(" + var + ");")
            # **同一个参数既按位置又按关键字传 = 报错**（#427）：以前关键字那份被
            # 静默留在 crft_kw 里 ✅ -> 后面报'缺少其它参数' ✅（文案与行为都不对 ✅）✅。
            if i - base >= _posonly:
                self.emit("    if (crft_kw != NULL && PyDict_GetItemString(crft_kw, " + c_string(name) + ") != NULL) {")
                self.emit("        PyErr_Format(PyExc_TypeError, \"%s() got multiple values for argument '%.200s'\", " + c_string(str(getattr(self, "func_name", "<func>"))) + ", " + c_string(name) + ");")
                self.emit("        goto crft_error;")
                self.emit("    }")
            self.emit("} else {")
            if i - base < _posonly:
                # **位置-only 参数不许按关键字传**（#427 ✅ 与 CPython 同文案 ✅）
                self.emit("    if (crft_kw != NULL && PyDict_GetItemString(crft_kw, " + c_string(name) + ") != NULL) {")
                self.emit("        PyErr_Format(PyExc_TypeError, \"%s() got some positional-only arguments passed as keyword arguments: '%.200s'\", " + c_string(str(getattr(self, "func_name", "<func>"))) + ", " + c_string(name) + ");")
                self.emit("        goto crft_error;")
                self.emit("    }")
                self.emit("    crft_kwv = NULL;")
            else:
                self.emit("    crft_kwv = crft_kw ? PyDict_GetItemWithError(crft_kw, crft_key_" + c_ident(name) + ") : NULL;")
            self.emit("    if (crft_kwv != NULL) {")
            self.emit("        " + var + " = crft_kwv;")
            self.emit("        Py_INCREF(" + var + ");")
            self.emit("        PyDict_DelItem(crft_kw, crft_key_" + c_ident(name) + ");")
            self.emit("    } else {")
            default = defaults[i] if i < len(defaults) else None
            if default is None:
                # **错误文案与 CPython 对齐**（#415 ✅）：`f() missing 1 required positional argument: 'x'` ✅
                self.emit("        PyErr_Format(PyExc_TypeError, \"%s() missing 1 required positional argument: '%.200s'\", " + c_string(str(getattr(self, "func_name", "<func>"))) + ", " + c_string(name) + ");")
                self.emit("        goto crft_error;")
            elif name in self.default_cells and self.closure_names:
                # 默认值在 def 语句处（外层作用域）求过值、存进了这个 def 专属的 cell 字典；
                # 这里"缺省"才取（#153）。
                _cells = self.local_var("_crft_cells")
                self.emit("        crft_kwv = PyDict_GetItemString(" + _cells + ", " + c_string(self.default_cells[name]) + ");")
                self.emit("        if (crft_kwv == NULL) {")
                self.emit("            PyErr_SetString(PyExc_RuntimeError, \"crft: default value missing\");")
                self.emit("            goto crft_error;")
                self.emit("        }")
                self.emit("        " + var + " = crft_kwv;")
                self.emit("        Py_INCREF(" + var + ");")
            else:
                self.emit_value_into(var, default)
            self.emit("    }")
            self.emit("}")

        if vararg:
            var = self.local_var(vararg)
            self.emit("/* *" + vararg + " */")
            self.emit("if (PyTuple_GET_SIZE(args) > " + str(n_pos - base) + ") {")
            self.emit("    " + var + " = PyTuple_GetSlice(args, " + str(n_pos - base) + ", PyTuple_GET_SIZE(args));")
            self.emit("    if (" + var + " == NULL) goto crft_error;")
            self.emit("} else {")
            # **空参数元组用缓存** ✅ —— 每次调用都 `PyTuple_New(0)` 是一次真分配 ✅
            # （`def f(a, *rest)` 这种签名在调用时最常见的就是"没有多余参数" ✅）
            self.emit("    " + var + " = crft_empty_tuple();")
            self.emit("    if (" + var + " == NULL) goto crft_error;")
            self.emit("}")

        for i, name in enumerate(kwonly):
            var = self.local_var(name)
            self.emit("/* " + name + "（仅关键字） */")
            self.emit("crft_kwv = crft_kw ? PyDict_GetItemWithError(crft_kw, crft_key_" + c_ident(name) + ") : NULL;")
            self.emit("if (crft_kwv != NULL) {")
            self.emit("    " + var + " = crft_kwv;")
            self.emit("    Py_INCREF(" + var + ");")
            self.emit("    PyDict_DelItem(crft_kw, crft_key_" + c_ident(name) + ");")
            self.emit("} else {")
            default = kwdefaults[i] if i < len(kwdefaults) else None
            if default is None:
                self.emit("    PyErr_Format(PyExc_TypeError, \"crft: missing required keyword-only argument: %s\", " + c_string(name) + ");")
                self.emit("    goto crft_error;")
            else:
                self.emit_value_into(var, default)
            self.emit("}")

        if kwarg:
            var = self.local_var(kwarg)
            self.emit("/* **" + kwarg + " */")
            self.emit("if (crft_kw != NULL) {")
            self.emit("    " + var + " = crft_kw;")
            self.emit("    crft_kw = NULL;")
            self.emit("} else {")
            self.emit("    " + var + " = PyDict_New();")
            self.emit("    if (" + var + " == NULL) goto crft_error;")
            self.emit("}")
        else:
            self.emit("if (crft_kw != NULL && PyDict_GET_SIZE(crft_kw) > 0) {")
            # **文案与 CPython 对齐**（#427）：`f() got an unexpected keyword argument 'c'` ✅
            self.emit("    PyObject *crft_badkey = NULL;")
            self.emit("    PyObject *crft_kitem = NULL;")
            self.emit("    Py_ssize_t crft_kpos = 0;")
            self.emit("    if (PyDict_Next(crft_kw, &crft_kpos, &crft_badkey, &crft_kitem)) {")
            self.emit("        PyErr_Format(PyExc_TypeError, \"%s() got an unexpected keyword argument '%.200U'\", " + c_string(str(getattr(self, "func_name", "<func>"))) + ", crft_badkey);")
            self.emit("    } else {")
            self.emit("        PyErr_SetString(PyExc_TypeError, \"crft: unexpected keyword argument\");")
            self.emit("    }")
            self.emit("    goto crft_error;")
            self.emit("}")
        # **快路径的落点** ✅ —— 必须在**整个绑定之后** ✅（放前面会跳回绑定 ✅）
        if need_fast:
            self.bound_label = "crft_bound_" + str(self.label_index)
            self.emit(self.bound_label + ": ;")
            self.label_index += 1
        # **整数参数的入口守卫**：参数可能是任意对象，只有"精确 int 且装得进 int64"才置 tag，
        # 否则保持 0 —— 读路径自动退回装箱（语义一致，只是慢）。
        for name in self.int_param_names():
            var = self.local_var(name)
            iv = self.int_iv(name)
            ib = self.int_ib(name)
            self.emit("/* " + name + "（整数参数） */")
            self.emit(ib + " = 0;")
            self.emit("if (" + var + " != NULL && PyLong_CheckExact(" + var + ")) {")
            self.emit("    long long crft_pg = PyLong_AsLongLong(" + var + ");")
            self.emit("    if (crft_pg == -1 && PyErr_Occurred()) { PyErr_Clear(); }")
            self.emit("    else { " + iv + " = crft_pg; " + ib + " = 1; }")
            self.emit("}")

    def int_param_names(self) -> list:
        """哪些**参数**被整数流判成不装箱（要发入口守卫）。"""
        params = self.params or {}
        names = list(params.get("names") or []) + list(params.get("kwonly") or [])
        out = []
        for name in names:
            if name in ("self", "_crft_cells"):
                continue
            if name in self.int_safe and name not in self.cell_names and name not in self.cells_only:
                out.append(name)
        return sorted(set(out))

    # ---------- 赋值 ----------
    def int_iv(self, name: str) -> str:
        """不装箱整数的 **C 值** 变量名 ✅（函数顶部 long long 声明 ✅）。"""
        if getattr(self, "gen_mode", False):
            return self.gen_slot("iv_" + c_ident(name))
        var = "crft_iv_" + c_ident(name)
        if var not in self.int64_helpers:
            self.int64_helpers.append(var)
        return var

    def int_ib(self, name: str) -> str:
        """不装箱整数的 **tag** 变量名 ✅（1 = C 值有效 ✅）。"""
        if getattr(self, "gen_mode", False):
            return self.gen_slot("ib_" + c_ident(name))
        var = "crft_ib_" + c_ident(name)
        if var not in self.int_helpers:
            self.int_helpers.append(var)
        return var

    def new_int64_helper(self) -> str:
        name = "crft_i64_" + str(self.int64_index)
        self.int64_index += 1
        self.int64_helpers.append(name)
        return name

    def emit_int_assign(self, name: str, value_node) -> None:
        """**不装箱的整数赋值** ✅ —— C 值路径 ✅ + **溢出/不可判时**退回装箱 ✅。

        两条路都**只算一遍可能出错的部分** ✅：RHS 全是纯整数表达式 ✅（intflow 已保证 ✅），
        所以溢出时可以**安全地重算**一次装箱版本 ✅。
        """
        iv = self.int_iv(name)
        ib = self.int_ib(name)
        var = self.local_var(name)
        ok, val = self.emit_int_value(value_node)
        # **装箱回退走 `goto`，不缩进成 else 块**：缩进会让"临时量复用"的簿记失效
        # （它按行首形态识别"已置 NULL"的槽位），实测同样一份 `straight` 从 6 个槽位涨到 13 个。
        done = "crft_ia_" + str(self.label_index)
        self.label_index += 1
        self.emit("if (" + ok + ") {")
        self.emit("    " + iv + " = " + val + ";")
        self.emit("    " + ib + " = 1;")
        self.emit("    Py_CLEAR(" + var + ");")
        self.emit("    goto " + done + ";")
        self.emit("}")
        boxed = self.emit_expr(value_node)
        self.emit("Py_XSETREF(" + var + ", " + boxed + ");")
        self.emit(boxed + " = NULL;")
        self.emit(ib + " = 0;")
        self.emit(done + ": ;")
        if name in self.cell_names and self.cells_var:
            self.emit("if (PyDict_SetItemString(" + self.cells_var + ", " + c_string(name) + ", "
                      + var + " != NULL ? " + var + " : Py_None) < 0) goto crft_error;")

    def emit_int_value(self, node):
        """把 `node` 算成一个 **C 的 long long** ✅ —— 返回 `(ok_var, val_var)` ✅。

        `ok_var` 为 0 表示"**这次不能用 C 值**" ✅（操作数不在 tag 里 ✅ 或**溢出** ✅）——
        调用方必须走**装箱回退** ✅（这样语义与解释器一致 ✅）。
        只支持常量 ✅ / int-safe 名字 ✅ / 一元负号 ✅ / `+` `-` ✅（乘法有溢出歧义 ✅ 先不做 ✅）。
        """
        ok = self.new_int_helper()
        val = self.new_int64_helper()
        kind = node.kind
        if kind == "const" and isinstance(node.get("value"), int) and not isinstance(node.get("value"), bool):
            self.emit(ok + " = 1;")
            self.emit(val + " = " + str(node.get("value")) + "LL;")
            return ok, val
        if kind == "name" and self.is_int_name(node):
            self.emit(ok + " = " + self.int_ib(node.get("id")) + ";")
            self.emit(val + " = " + self.int_iv(node.get("id")) + ";")
            return ok, val
        if self._is_len_of_name(node):
            # **`len(局部名字)`** —— 精确内置类型直接拿长度（不建 PyLong）。
            # 子类 / 自定义对象 -> `crft_len_ll` 返回 0 -> 装箱回退（走真的内置 `len`）。
            arg = self.emit_expr(node.kids[1])
            self.emit("if (" + arg + " == NULL) goto crft_error;")
            self.emit(ok + " = crft_len_ll(" + arg + ", &" + val + ");")
            self.release_temp(arg)
            return ok, val
        call = self._int_builtin_call(node)
        if call is not None:
            call_name, call_args = call
            if call_name == "len":
                arg = self.emit_expr(call_args[0])
                self.emit("if (" + arg + " == NULL) goto crft_error;")
                self.emit(ok + " = crft_len_ll(" + arg + ", &" + val + ");")
                self.release_temp(arg)
                return ok, val
            if call_name == "ord":
                arg = self.emit_expr(call_args[0])
                self.emit("if (" + arg + " == NULL) goto crft_error;")
                self.emit(ok + " = crft_ord_ll(" + arg + ", &" + val + ");")
                self.release_temp(arg)
                return ok, val
            if call_name == "abs":
                tag, cval = self._int_operand(call_args[0])
                self.emit(ok + " = " + tag + ";")
                self.emit(val + " = " + cval + ";")
                self.emit("if (" + val + " == (-9223372036854775807LL - 1)) { " + ok + " = 0; }")
                self.emit("else if (" + val + " < 0) { " + val + " = -" + val + "; }")
                return ok, val
            tag1, val1 = self._int_operand(call_args[0])
            tag2, val2 = self._int_operand(call_args[1])
            self.emit(ok + " = " + tag1 + " && " + tag2 + ";")
            self.emit("if (" + ok + ") {")
            cmp_op = ">" if call_name == "max" else "<"
            self.emit("    " + val + " = (" + val1 + " " + cmp_op + " " + val2 + ") ? " + val1 + " : " + val2 + ";")
            self.emit("}")
            return ok, val
        if kind == "unaryop" and node.get("op") == "-" and node.kids:
            inner_ok, inner_val = self.emit_int_value(node.kids[0])
            self.emit(ok + " = " + inner_ok + ";")
            self.emit(val + " = -" + inner_val + ";")
            self.emit("if (" + inner_val + " == (-9223372036854775807LL - 1)) " + ok + " = 0;")
            return ok, val
        if kind == "binop" and node.get("op") == "*":
            # **乘法溢出回验** ✅：算完用 `r / b == a` 反查 ✅
            # （`b == -1` 那一支单独判 ✅ —— `LLONG_MIN / -1` 在 C 里是 UB ✅）。
            left_ok, left_val = self.emit_int_value(node.kids[0])
            right_ok, right_val = self.emit_int_value(node.kids[1])
            self.emit("if (" + left_ok + " && " + right_ok + ") {")
            self.emit("    " + val + " = " + left_val + " * " + right_val + ";")
            self.emit("    " + ok + " = 1;")
            self.emit("    if (" + left_val + " != 0 && " + right_val + " != 0) {")
            self.emit("        if (" + right_val + " == -1) {")
            self.emit("            if (" + left_val + " == (-9223372036854775807LL - 1)) " + ok + " = 0;")
            self.emit("        } else if (" + val + " / " + right_val + " != " + left_val + ") " + ok + " = 0;")
            self.emit("    }")
            self.emit("} else { " + ok + " = 0; }")
            return ok, val
        if kind == "binop" and node.get("op") in ("//", "%"):
            # **整数除法/取模**：C 是截断语义，Python 是地板语义 -> 走助手。
            # 除数为 0 或 `LLONG_MIN // -1` 时 `ok = 0`，交给装箱回退（抛 ZeroDivisionError / 任意精度）。
            left_ok, left_val = self.emit_int_value(node.kids[0])
            right_ok, right_val = self.emit_int_value(node.kids[1])
            self.emit("if (" + left_ok + " && " + right_ok + " && " + right_val + " != 0) {")
            helper = "crft_floor_div" if node.get("op") == "//" else "crft_floor_mod"
            self.emit("    " + val + " = " + helper + "(" + left_val + ", " + right_val + ");")
            self.emit("    " + ok + " = 1;")
            if node.get("op") == "//":
                self.emit("    if (" + left_val + " == (-9223372036854775807LL - 1) && " + right_val + " == -1) " + ok + " = 0;")
            self.emit("} else { " + ok + " = 0; }")
            return ok, val
        if kind == "subscript" and node.kids[0].kind == "name" \
                and node.kids[1].kind in ("name", "const"):
            # **列表元素的整数推测**（第 39 轮）：`xs[i]` 里接收者与下标都是纯名字/常量，
            # 所以"读一次取 C 值、退回时再读一次"是无害的（精确 list 的下标读没有副作用）。
            # 双守卫：`PyList_CheckExact` + `PyLong_CheckExact(元素)`，任一不符 -> ok = 0 -> 装箱路径。
            obj = self.emit_expr(node.kids[0])
            key = self.emit_expr(node.kids[1])
            self.emit("if (PyList_CheckExact(" + obj + ") && PyLong_CheckExact(" + key + ")) {")
            self.emit("    Py_ssize_t crft_si = PyLong_AsSsize_t(" + key + ");")
            self.emit("    if (crft_si == -1 && PyErr_Occurred()) { PyErr_Clear(); " + ok + " = 0; }")
            self.emit("    else {")
            self.emit("        if (crft_si < 0) crft_si += PyList_GET_SIZE(" + obj + ");")
            self.emit("        if (crft_si < 0 || crft_si >= PyList_GET_SIZE(" + obj + ")) { " + ok + " = 0; }")
            self.emit("        else {")
            self.emit("            PyObject *crft_ev = PyList_GET_ITEM(" + obj + ", crft_si);")
            self.emit("            if (crft_ev != NULL && PyLong_CheckExact(crft_ev)) {")
            self.emit("                long long crft_el = PyLong_AsLongLong(crft_ev);")
            self.emit("                if (crft_el == -1 && PyErr_Occurred()) { PyErr_Clear(); " + ok + " = 0; }")
            self.emit("                else { " + val + " = crft_el; " + ok + " = 1; }")
            self.emit("            } else { " + ok + " = 0; }")
            self.emit("        }")
            self.emit("    }")
            self.emit("} else { " + ok + " = 0; }")
            self.release_temp(obj)
            self.release_temp(key)
            return ok, val
        if kind == "call" and node.kids[0].kind == "name" and node.kids[0].get("id") == "int" \
                and not node.get("keywords") and len(node.kids) == 2:
            # **`int(x)` 的恒等**（第 38 轮）：实参已是整数表达式时，结果就是它自己（含 tag）。
            return self.emit_int_value(node.kids[1])
        if kind == "unaryop" and node.get("op") == "~":
            # **`~x`**：int64 的按位取反与 Python 一致（`~LLONG_MIN` 正好是 `LLONG_MAX` ✅）。
            operand_ok, operand_val = self.emit_int_value(node.kids[0])
            self.emit("if (" + operand_ok + ") {")
            self.emit("    " + val + " = ~" + operand_val + ";")
            self.emit("    " + ok + " = 1;")
            self.emit("} else { " + ok + " = 0; }")
            return ok, val
        if kind == "ifexp":
            # **`a if c else b`**：条件在 C 里判（零分配），两个分支各自算 C 值。
            cond = self.emit_condition(node.kids[0])
            then_ok, then_val = self.emit_int_value(node.kids[1])
            else_ok, else_val = self.emit_int_value(node.kids[2])
            self.emit("if (" + cond + ") {")
            self.emit("    " + ok + " = " + then_ok + ";")
            self.emit("    " + val + " = " + then_val + ";")
            self.emit("} else {")
            self.emit("    " + ok + " = " + else_ok + ";")
            self.emit("    " + val + " = " + else_val + ";")
            self.emit("}")
            return ok, val
        if kind == "binop" and node.get("op") in ("&", "|", "^"):
            # **位与/或/异或**：两个 int64 上的结果不会溢出（与 Python 的无限精度二进制一致 ✅）。
            left_ok, left_val = self.emit_int_value(node.kids[0])
            right_ok, right_val = self.emit_int_value(node.kids[1])
            cop = {"&": "&", "|": "|", "^": "^"}[node.get("op")]
            self.emit("if (" + left_ok + " && " + right_ok + ") {")
            self.emit("    " + val + " = " + left_val + " " + cop + " " + right_val + ";")
            self.emit("    " + ok + " = 1;")
            self.emit("} else { " + ok + " = 0; }")
            return ok, val
        if kind == "binop" and node.get("op") in ("<<", ">>"):
            # **移位**：Python 的 `>>` 是算术右移（地板）✅ 与 MSVC 的 `>>` 一致；
            # `<<` 可能溢出 int64 -> 用**无符号**算再用有符号反推校验（C 里有符号左移溢出是 UB ✅）。
            # 负数移位位数会抛 ValueError -> `ok = 0` 退回装箱路径 ✅。
            left_ok, left_val = self.emit_int_value(node.kids[0])
            right_ok, right_val = self.emit_int_value(node.kids[1])
            self.emit("if (" + left_ok + " && " + right_ok + " && " + right_val + " >= 0 && " + right_val + " < 64) {")
            if node.get("op") == "<<":
                self.emit("    " + val + " = (long long)((unsigned long long)" + left_val + " << " + right_val + ");")
                self.emit("    " + ok + " = ((" + val + " >> " + right_val + ") == " + left_val + ");")
            else:
                self.emit("    " + val + " = " + left_val + " >> " + right_val + ";")
                self.emit("    " + ok + " = 1;")
            self.emit("} else { " + ok + " = 0; }")
            return ok, val
        if kind == "binop" and node.get("op") in ("+", "-"):
            left_ok, left_val = self.emit_int_value(node.kids[0])
            right_ok, right_val = self.emit_int_value(node.kids[1])
            self.emit("if (" + left_ok + " && " + right_ok + ") {")
            if node.get("op") == "+":
                self.emit("    " + val + " = " + left_val + " + " + right_val + ";")
                self.emit("    " + ok + " = !((" + left_val + " > 0 && " + right_val + " > 0 && " + val + " < 0)"
                          + " || (" + left_val + " < 0 && " + right_val + " < 0 && " + val + " >= 0));")
            else:
                self.emit("    " + val + " = " + left_val + " - " + right_val + ";")
                self.emit("    " + ok + " = !((" + right_val + " > 0 && " + val + " > " + left_val + ")"
                          + " || (" + right_val + " < 0 && " + val + " < " + left_val + "));")
            self.emit("} else { " + ok + " = 0; }")
            return ok, val
        self.emit(ok + " = 0;")
        return ok, val

    def emit_value_into(self, dest: str, node) -> None:
        """把表达式的值放进 dest ✅（转移所有权 ✅）。"""
        t = self.emit_expr(node)
        self.emit(dest + " = " + t + ";")
        self.emit(t + " = NULL;")

    def track_local_type(self, node) -> None:
        """**乐观**记录 `name = SomeClass(...)` ✅（生成代码里仍有 type check 兜底 ✅）。

        试过扩成「`q = p` 复制传播 + 未知赋值不清空（sticky）」，**实测对真实代码是空操作**：
        10 个文件（含 `examples/notes`、dataclasses、enum、pathlib）里槽位守卫 131 -> 131、
        直调 39 -> 39，一个都没多。原因是这两个形状很少和属性读/方法直调同时出现。
        既然没有收益就没留下这段代码（合成微基准里能到 1.35x，但真实代码里触发不了）。
        """
        if len(node.get("targets", [])) != 1:
            return
        target = node.get("targets")[0]
        if target is None or target.kind != "name":
            return
        name = target.get("id")
        value = node.kids[0] if node.kids else None
        class_name = None
        if value is not None and value.kind == "call" and value.kids:
            func = value.kids[0]
            if func.kind == "name" and func.get("id") in self.known_classes:
                class_name = func.get("id")
        if class_name is None:
            self.local_types.pop(name, None)
        else:
            self.local_types[name] = class_name

    def receiver_type(self, node):
        """静态推断接收者的类名 ✅（乐观 ✅ —— 生成代码里还有 `Py_TYPE` 守卫兜底 ✅）。

        **优先读 IR 类型事实**（`ty == "cls:X"`）：那是 `optimize.annotate_types` 用不动点
        算出来的「所有赋值点都产出同一个类」，别名（`q = p`）和分支赋值都在内；
        没有事实时退回发射期的 `local_types`（只认 `x = Cls(...)` 的线性扫描）。
        """
        if node is None:
            return None
        if node.kind == "attr":
            return self.attr_owner_type(node)
        if node.kind != "name":
            return None
        name = node.get("id")
        if name == "self":
            return self.enclosing_class
        ty = node.get("ty")
        if ty and ty.startswith("cls:"):
            return ty[4:]
        return self.local_types.get(name)

    def attr_owner_type(self, node):
        """`a.b` 里的 `a.b` 是什么类型 —— 走**类属性类型事实**（`self.child = Child()`）。

        只对槽位类给出答案，而且读的时候外层仍有 `Py_TYPE` 守卫（猜错只是慢一点）。
        """
        if node is None or node.kind != "attr":
            return None
        owner = self.receiver_type(node.kids[0])
        if not owner:
            return None
        return (self.class_attr_types.get(owner) or {}).get(node.get("attr"))

    def slot_fast_path(self, receiver, attr):
        """槽位快路径的三元组 ✅（结构体名 ✅ / 字段名 ✅ / 类名 ✅）；不适用返回 None ✅。"""
        class_name = self.receiver_type(receiver)
        if not class_name:
            return None
        slots = self.known_classes.get(class_name)
        if not slots or attr not in slots:
            return None
        return (
            "crft_inst_" + c_ident(class_name),
            "s" + str(slots[attr]),
            class_name,
        )

    def attr_ref(self, node) -> str:
        """属性名的**缓存引用** ✅ —— interned 字符串 ✅（避免每次新建 ✅ ✅）。"""
        return "crft_an_" + c_ident(target_attr(node))

    def emit_attr_name(self, node) -> None:
        """登记 interned 属性名 ✅ —— **初始化统一提到函数入口** ✅（见 `attr_init_lines` ✅）。

        **为什么不能"首次用到的地方就地初始化"** ✅：那条初始化会落在**某一条分支**里 ✅ ——
        别的分支用到同一个属性名时 ✅ static 还是 NULL ✅ -> `PyObject_GetAttr(obj, NULL)` ✅ ->
        **段错误** ✅（实测 ✅：一个函数里两个 `except` 都读 `exc.code` ✅，第二个分支必崩 ✅）。
        """
        ref = self.attr_ref(node)
        self.declared_attrs.add(ref)  # **声明**（函数顶部 static ✅）
        # **每次使用前都检查一次** ✅ —— 幂等 ✅（第一次成功后就是一条可预测的分支 ✅）。
        # 以前用 `declared_attrs` 去重 ✅ -> 初始化只落在**首次使用的那条分支**里 ✅ ->
        # 别的分支用到同一个属性名时 static 还是 NULL ✅ -> `PyObject_GetAttr(obj, NULL)` ✅ -> 段错误 ✅
        # （实测 ✅：一个函数里两个 `except` 都读 `exc.code` ✅，第二个分支必崩 ✅）。
        self.emit("if (" + ref + " == NULL) {")
        self.emit("    " + ref + " = PyUnicode_InternFromString(" + c_string(target_attr(node)) + ");")
        self.emit("    if (" + ref + " == NULL) goto crft_error;")
        self.emit("}")
        self.attr_used[ref] = target_attr(node)

    def emit_cells_init(self) -> None:
        """**cell 字典** ✅ —— 被内层函数捕获的局部变量放这里 ✅（内层按名字读 ✅ 晚绑定 ✅）。"""
        if not self.cell_names:
            return
        _parent_cells = self.local_var("_crft_cells") if self.closure_names else None
        self.cells_var = self.new_tmp()
        self.emit(self.cells_var + " = PyDict_New();")
        self.emit("if (" + self.cells_var + " == NULL) goto crft_error;")
        if _parent_cells:
            # **父链** ✅：自己没存的名字沿链去父函数找 ✅（跨层捕获 ✅）。
            self.emit("if (PyDict_SetItemString(" + self.cells_var + ", \"\\001parent\", " + _parent_cells + ") < 0) goto crft_error;")
        # **只预置"参数"** ✅ —— 函数体里赋值的名字此刻还是 NULL ✅，
        # 往字典里塞 NULL 会直接崩 ✅（实测：访问违例 ✅）；它们的值由**赋值路径**镜像进去 ✅。
        for name in sorted(self.cell_names & set(self.scope.params)):
            var = self.local_var(name)
            self.emit("if (PyDict_SetItemString(" + self.cells_var + ", " + c_string(name) + ", " + var + ") < 0) goto crft_error;")

    def emit_match(self, node) -> None:
        """**match 语句** —— 每个 case 统一走"语句级检查 + 命中后绑定"。

        以前这里是三套专门 emitter（序列/映射/类）+ 表达式版 `_match_condition`；
        嵌套结构模式（`case {"items": [a, *rest]}:`）在**子模式**位置上走不通，只能回退。
        #151 起：`_match_check()` 在语句层逐层检查（失败 `goto` 下一个 case），全过才绑定 ——
        与 CPython 的"整 case 匹配成功才绑定"一致。
        """
        subject = self.emit_expr(node.kids[0])
        index = self.match_index
        self.match_index += 1
        done = "crft_match_done_" + str(index)
        end = "crft_match_end_" + str(index)
        for case_index, case in enumerate(node.get("cases", [])):
            fail = "crft_mcase_fail_" + str(index) + "_" + str(case_index)
            self._mb_reset()
            self.emit("{")
            self._match_check(case["pattern"], subject, fail)
            self._mb_flush()
            if case["guard"] is not None:
                guard = self.emit_expr(case["guard"])
                self.emit("    if (crft_truth(" + guard + ")) {")
                for stmt in case["body"]:
                    self.emit_stmt(stmt)
                self.emit("        goto " + done + ";")
                self.emit("    }")
            else:
                for stmt in case["body"]:
                    self.emit_stmt(stmt)
                self.emit("    goto " + done + ";")
            self.emit("}")
            self.emit(fail + ": ;")
        self.emit(end + ": ;")
        self.emit(done + ": ;")

    # **内置序列类**（PEP 634）：这些类的**单个**位置子模式匹配的是**主语本身**
    # （`case list(x):` 里 `x` 就是整个 list，不是第一个元素；实测 CPython 如此）。
    _SEQ_MATCH_CLASSES = frozenset((
        "bool", "bytearray", "bytes", "dict", "float", "frozenset",
        "int", "list", "set", "str", "tuple",
    ))

    def _class_seq_subject_pattern(self, pattern):
        """内置序列类的**单个位置子模式** ✅ -> 子模式；否则 None ✅。"""
        if pattern[0] != "class" or not isinstance(pattern[1], dict):
            return None
        info = pattern[1]
        cls = info.get("cls")
        # IR 是 `Node` ✅（不是 dict ✅）：kind 在属性上 ✅、字段在 data 里 ✅。
        if getattr(cls, "kind", None) != "name":
            return None
        if cls.get("id") not in self._SEQ_MATCH_CLASSES:
            return None
        pos = info.get("pos") or []
        if len(pos) == 1 and not (info.get("kw") or []):
            return pos[0]
        return None

    def _match_condition(self, pattern, subject):
        """返回一个 C 布尔表达式 ✅；通配/捕获返回 None ✅（无条件命中 ✅）。"""
        kind, payload = pattern
        if kind == "capture":
            return None
        if kind == "value":
            other = self.emit_expr(payload)
            tmp = self.new_tmp()
            self.emit(tmp + " = PyObject_RichCompare(" + subject + ", " + other + ", Py_EQ);")
            self.emit("if (" + tmp + " == NULL) goto crft_error;")
            return "crft_truth(" + tmp + ")"
        if kind == "singleton":
            # **单例** ✅：`None`/`True`/`False` 是**单例对象** ✅ -> 指针比较就是 `is` ✅
            name = {None: "Py_None", True: "Py_True", False: "Py_False"}[payload]
            return "(" + subject + " == " + name + ")"
        if kind == "or":
            parts = []
            for sub in payload:
                cond = self._match_condition(sub, subject)
                if cond is None:
                    return None
                parts.append("(" + cond + ")")
            return " || ".join(parts)
        if kind == "as":
            # **`pattern as name`** ✅：条件只看子模式 ✅（名字在命中后绑定 ✅）。
            return self._match_condition(payload[0], subject)
        if kind == "class" and isinstance(payload, dict):
            # **内置序列类的单个位置子模式** ✅：条件落在**主语本身**上 ✅
            # （`case {"completions": list(c)}` ✅ —— pdb 就这么写 ✅）。
            _seq_sub = self._class_seq_subject_pattern((kind, payload))
            if _seq_sub is not None:
                return self._match_condition(_seq_sub, subject)
            # **嵌套的类模式** ✅（`case {"kind": str()}:` ✅）—— 只支持**无子模式**的 ✅：
            # 条件就是 isinstance ✅（带子模式的类模式会去读属性 ✅，这里不展开 ✅ -> 回退 ✅）。
            if payload.get("pos") or payload.get("kw"):
                raise Unsupported("match 条件（嵌套的类模式带子模式）")
            cls_value = self.emit_expr(payload["cls"])
            # **整数要用 int helper** ✅：用 PyObject* 临时变量接 int ✅
            # 会被收尾的 `Py_XDECREF` 当成指针释放 ✅ -> 0xC0000005 ✅（实测 ✅）。
            isinstance_tmp = self.new_int_helper()
            self.emit(isinstance_tmp + " = PyObject_IsInstance(" + subject + ", " + cls_value + ");")
            self.emit("if (" + isinstance_tmp + " < 0) goto crft_error;")
            return "(" + isinstance_tmp + " == 1)"
        # **原因要能一眼看出是哪种模式** ✅（`crft explain --only fallback` 直接读它 ✅）：
        # 以前一律 `match 条件` ✅ -> 看不出到底是"嵌套序列"还是"嵌套映射" ✅（实测排查时吃过亏 ✅）。
        raise Unsupported("match 条件（嵌套的 " + str(kind) + " 模式）")

    # ---------- 语句级模式检查 ✅（支持**嵌套**的结构模式 ✅ #151 ✅）----------

    def _mb_reset(self) -> None:
        """每进入一个 case 就清空"命中后要绑的 (模式, 变量) 列表" ✅。

        为什么先只**检查**、最后才绑 ✅：Python 的语义是"整个 case 全部匹配成功才绑定" ✅ ——
        边检查边绑会在"后面的子模式失败"时留下脏绑定 ✅。
        """
        self._mbind_pairs = []

    def _mb_note(self, pattern, subject) -> None:
        if not hasattr(self, "_mbind_pairs"):
            self._mbind_pairs = []
        self._mbind_pairs.append((pattern, subject))

    def _mb_flush(self) -> None:
        pairs = getattr(self, "_mbind_pairs", [])
        self._mbind_pairs = []
        for pattern, subject in pairs:
            self._match_bind(pattern, subject)

    def _match_check(self, pattern, subject, fail: str) -> None:
        """**语句级**检查一个模式 ✅：不匹配就 `goto fail` ✅（真错误仍然 goto crft_error ✅）。

        与 `_match_condition` 的分工 ✅：那个只返回**一个表达式** ✅（值/单例/或/无子模式的类 ✅）；
        序列/映射/带子模式的类 ✅ 要读长度、取元素、读属性 ✅ -> 必须用语句 ✅，这里就是它 ✅。
        """
        kind, payload = pattern
        if kind == "capture":
            self._mb_note(pattern, subject)
            return
        if kind == "as":
            # **`pattern as name`** ✅：先检查子模式 ✅，命中后再记下"要绑 name" ✅。
            sub, name = payload
            self._match_check(sub, subject, fail)
            if name:
                self._mb_note(("capture", name), subject)
            return
        if kind == "or":
            # **`or` 分支里带捕获** ✅ -> 回退 ✅：分支失败时"哪些捕获算数"要按运行期回滚 ✅，
            # 平铺的待绑列表表达不了 ✅（宁可回退也不能绑错 ✅）。
            if any(_pattern_has_capture(_sub) for _sub in payload):
                raise Unsupported("match 条件（or 分支里带捕获）")
            ok = self.new_int_helper()
            self.emit(ok + " = 0;")
            for index, sub in enumerate(payload):
                branch_ok = self.new_int_helper()
                branch_fail = "crft_mfail_" + str(index) + "_" + str(self.tmp_counter if hasattr(self, 'tmp_counter') else 0)
                self.emit("if (!" + ok + ") {")
                self.emit("    " + branch_ok + " = 1;")
                self._match_check(sub, subject, branch_fail)
                self.emit("    " + ok + " = 1;")
                self.emit("}")
                self.emit(branch_fail + ": ;")
            self.emit("if (!" + ok + ") goto " + fail + ";")
            return
        if kind == "sequence":
            self._match_check_sequence(payload, subject, fail)
            return
        if kind == "mapping":
            self._match_check_mapping(payload, subject, fail)
            return
        if kind == "class" and isinstance(payload, dict):
            # **内置序列类的单个位置子模式**（`case {"items": list(x)}`）匹配的是**主语本身**，
            # 而不是"读 `__match_args__` 再取属性" —— 漏了这一步会去读 `list.__match_args__`，
            # 直接抛 `TypeError: class pattern without __match_args__`（门禁实测抓到）。
            _seq_sub = self._class_seq_subject_pattern((kind, payload))
            if _seq_sub is not None:
                self._match_check(_seq_sub, subject, fail)
                return
            if payload.get("pos") or payload.get("kw"):
                self._match_check_class(payload, subject, fail)
                return
        cond = self._match_condition(pattern, subject)
        if cond is None:
            self._mb_note(pattern, subject)
            return
        self.emit("if (!(" + cond + ")) goto " + fail + ";")

    def _match_check_sequence(self, subs, subject, fail: str) -> None:
        star_index = None
        for index, sub in enumerate(subs):
            if sub[0] == "star":
                star_index = index
                break
        total = self.new_int_helper()
        self.emit("if (!PyList_Check(" + subject + ") && !PyTuple_Check(" + subject + ")) goto " + fail + ";")
        self.emit(total + " = (int)PySequence_Size(" + subject + ");")
        self.emit("if (" + total + " < 0) { PyErr_Clear(); goto " + fail + "; }")
        if star_index is None:
            self.emit("if (" + total + " != " + str(len(subs)) + ") goto " + fail + ";")
            for index, sub in enumerate(subs):
                item = self.new_tmp()
                self.emit(item + " = PySequence_GetItem(" + subject + ", " + str(index) + ");")
                self.emit("if (" + item + " == NULL) { PyErr_Clear(); goto " + fail + "; }")
                self._match_check(sub, item, fail)
            return
        tail = len(subs) - star_index - 1
        self.emit("if (" + total + " < " + str(star_index + tail) + ") goto " + fail + ";")
        for index in range(star_index):
            item = self.new_tmp()
            self.emit(item + " = PySequence_GetItem(" + subject + ", " + str(index) + ");")
            self.emit("if (" + item + " == NULL) { PyErr_Clear(); goto " + fail + "; }")
            self._match_check(subs[index], item, fail)
        star_sub = subs[star_index]
        if star_sub[1]:
            rest = self.new_tmp()
            self.emit("{")
            self.emit("    PyObject *crft_mseq = PySequence_List(" + subject + ");")
            self.emit("    if (crft_mseq == NULL) goto crft_error;")
            self.emit("    " + rest + " = PyList_GetSlice(crft_mseq, " + str(star_index) + ", " + total + " - " + str(tail) + ");")
            self.emit("    Py_DECREF(crft_mseq);")
            self.emit("    if (" + rest + " == NULL) goto crft_error;")
            self.emit("}")
            self._mb_note(("capture", star_sub[1]), rest)
        for offset in range(tail):
            item = self.new_tmp()
            self.emit(item + " = PySequence_GetItem(" + subject + ", " + total + " - " + str(tail - offset) + ");")
            self.emit("if (" + item + " == NULL) { PyErr_Clear(); goto " + fail + "; }")
            self._match_check(subs[star_index + 1 + offset], item, fail)

    def _match_check_mapping(self, payload, subject, fail: str) -> None:
        keys, pats, rest_name = payload
        mis = self.new_int_helper()
        self.emit("{")
        self.emit("    PyObject *crft_mmmod = PyImport_ImportModule(\"collections.abc\");")
        self.emit("    if (crft_mmmod == NULL) goto crft_error;")
        self.emit("    PyObject *crft_mmcls = PyObject_GetAttrString(crft_mmmod, \"Mapping\");")
        self.emit("    Py_DECREF(crft_mmmod);")
        self.emit("    if (crft_mmcls == NULL) goto crft_error;")
        self.emit("    " + mis + " = PyObject_IsInstance(" + subject + ", crft_mmcls);")
        self.emit("    Py_DECREF(crft_mmcls);")
        self.emit("    if (" + mis + " < 0) goto crft_error;")
        self.emit("}")
        self.emit("if (!" + mis + ") goto " + fail + ";")
        items = []
        key_vars = []
        for key_ir, pat in zip(keys, pats):
            key_var = self.emit_expr(key_ir)
            self.emit("if (" + key_var + " == NULL) goto crft_error;")
            item = self.new_tmp()
            self.emit(item + " = PyObject_GetItem(" + subject + ", " + key_var + ");")
            self.emit("if (" + item + " == NULL) {")
            self.emit("    if (PyErr_ExceptionMatches(PyExc_KeyError)) { PyErr_Clear(); goto " + fail + "; }")
            self.emit("    goto crft_error;")
            self.emit("}")
            items.append(item)
            key_vars.append(key_var)
        for pat, item in zip(pats, items):
            self._match_check(pat, item, fail)
        if rest_name:
            rest = self.new_tmp()
            self.emit(rest + " = PyObject_CallOneArg((PyObject *)&PyDict_Type, " + subject + ");")
            self.emit("if (" + rest + " == NULL) goto crft_error;")
            for key_var in key_vars:
                self.emit("if (PyDict_DelItem(" + rest + ", " + key_var + ") < 0) PyErr_Clear();")
            self._mb_note(("capture", rest_name), rest)

    def _match_check_class(self, payload, subject, fail: str) -> None:
        cls_tmp = self.emit_expr(payload["cls"])
        is_ok = self.new_int_helper()
        self.emit("if (" + cls_tmp + " == NULL) goto crft_error;")
        self.emit(is_ok + " = PyObject_IsInstance(" + subject + ", " + cls_tmp + ");")
        self.emit("if (" + is_ok + " < 0) goto crft_error;")
        self.emit("if (!" + is_ok + ") goto " + fail + ";")
        items = []
        pos = payload.get("pos") or []
        if pos:
            ma = self.new_tmp()
            self.emit(ma + " = PyObject_GetAttrString(" + cls_tmp + ", \"__match_args__\");")
            self.emit("if (" + ma + " == NULL) {")
            self.emit("    PyErr_Clear();")
            self.emit("    PyErr_SetString(PyExc_TypeError, \"crft: class pattern without __match_args__\");")
            self.emit("    goto crft_error;")
            self.emit("}")
            self.emit("if (!PyTuple_Check(" + ma + ") || PyTuple_GET_SIZE(" + ma + ") < " + str(len(pos)) + ") {")
            self.emit("    PyErr_SetString(PyExc_TypeError, \"crft: too many positional sub-patterns\");")
            self.emit("    goto crft_error;")
            self.emit("}")
            for index in range(len(pos)):
                name = self.new_tmp()
                self.emit(name + " = PyTuple_GET_ITEM(" + ma + ", " + str(index) + ");")
                self.emit("Py_INCREF(" + name + ");")
                item = self.new_tmp()
                self.emit(item + " = PyObject_GetAttr(" + subject + ", " + name + ");")
                self.emit("if (" + item + " == NULL) goto crft_error;")
                items.append(item)
        for attr, _pat in payload.get("kw") or []:
            item = self.new_tmp()
            self.emit(item + " = PyObject_GetAttrString(" + subject + ", " + c_string(attr) + ");")
            self.emit("if (" + item + " == NULL) goto crft_error;")
            items.append(item)
        pats = list(pos) + [pat for _attr, pat in (payload.get("kw") or [])]
        for pat, item in zip(pats, items):
            self._match_check(pat, item, fail)

    def _match_bind(self, pattern, subject) -> None:
        kind, payload = pattern
        if kind == "capture" and payload:
            value = self.new_tmp()
            self.emit(value + " = " + subject + ";")
            self.emit("Py_INCREF(" + value + ");")
            self.emit_assign(_name_node(payload), value)
        elif kind == "or":
            for sub in payload:
                if sub[0] == "capture" and sub[1]:
                    self._match_bind(sub, subject)
                    break
        elif kind == "class":
            _seq_sub = self._class_seq_subject_pattern((kind, payload)) if isinstance(payload, dict) else None
            if _seq_sub is not None:
                self._match_bind(_seq_sub, subject)
        elif kind == "as":
            sub, name = payload
            self._match_bind(sub, subject)
            if name:
                value = self.new_tmp()
                self.emit(value + " = " + subject + ";")
                self.emit("Py_INCREF(" + value + ");")
                self.emit_assign(_name_node(name), value)

    def emit_inner_def(self, node) -> None:
        """**嵌套 def** ✅ —— 取模块级原生函数 ✅，有捕获就 `functools.partial(fn, cells)` ✅。"""
        site = self.inner_sites.get(node.get("key"))
        if site is None:
            raise Unsupported("嵌套定义（未登记）")
        if site.get("unsupported_reason"):
            # **登记时就已知不支持**：报**真实原因**，别让上层只看到"未登记"这个症状
            raise Unsupported(site["unsupported_reason"])
        if site.get("fallback_source"):
            # **模块级控制流里的 def** ✅：直接写模块字典 ✅（`__globals__` 就是它 ✅，与源码一致 ✅）。
            if self.func_name == "<module>":
                self.emit("/* 控制流里的回退 def：源码位置 exec */")
                self.emit("{")
                self.emit("    PyObject *crft_cfres = PyRun_String(" + c_string(site.get("fallback_source", ""))
                          + ", Py_file_input, crft_globals, crft_globals);")
                self.emit("    if (crft_cfres == NULL) goto crft_error;")
                self.emit("    Py_DECREF(crft_cfres);")
                self.emit("}")
                return
            # **函数体里的 def 回退** ✅：在**语句位置** exec 源码 ✅，再绑到目标作用域 ✅。
            # exec 的 globals 用模块字典 ✅（函数 `__globals__` 才对 ✅），locals 用临时字典 ✅
            # （`def` 语句把名字写进 locals ✅ -> 我们从那里取 ✅）。
            ns = self.new_tmp()
            self.emit(ns + " = PyDict_New();")
            self.emit("if (" + ns + " == NULL) goto crft_error;")
            src = self.new_tmp()
            self.emit(src + " = Py_CompileString(" + c_string(site.get("fallback_source", ""))
                      + ", " + c_string(site.get("fallback_filename", "<crft>")) + ", Py_file_input);")
            self.emit("if (" + src + " == NULL) { Py_DECREF(" + ns + "); " + ns + " = NULL; goto crft_error; }")
            res = self.new_tmp()
            self.emit(res + " = PyEval_EvalCode(" + src + ", crft_globals, " + ns + ");")
            self.emit("Py_DECREF(" + src + ");")
            self.emit(src + " = NULL;")
            self.emit("if (" + res + " == NULL) { Py_DECREF(" + ns + "); " + ns + " = NULL; goto crft_error; }")
            self.emit("Py_DECREF(" + res + ");")
            self.emit(res + " = NULL;")
            value = self.new_tmp()
            self.emit(value + " = PyDict_GetItemString(" + ns + ", " + c_string(site["def_name"]) + ");")
            self.emit("Py_DECREF(" + ns + ");")
            self.emit(ns + " = NULL;")
            self.emit("if (" + value + " == NULL) {")
            self.emit("    PyErr_SetString(PyExc_NameError, \"crft: fallback def missing\");")
            self.emit("    goto crft_error;")
            self.emit("}")
            self.emit("Py_INCREF(" + value + ");")
            self.bind_name(site["def_name"], value)
            if site["def_name"] in self.cell_names and self.cells_var:
                var = self.local_var(site["def_name"])
                self.emit("if (PyDict_SetItemString(" + self.cells_var + ", " + c_string(site["def_name"]) + ", " + var + ") < 0) goto crft_error;")
            return
        fn = self.new_tmp()
        self.emit(fn + " = PyDict_GetItemString(crft_helper_ns, " + c_string(site["name"]) + ");")
        self.emit("if (" + fn + " == NULL) {")
        self.emit("    PyErr_SetString(PyExc_NameError, \"crft: closure helper missing\");")
        self.emit("    goto crft_error;")
        self.emit("}")
        # **借用引用变拥有** ✅（同上 ✅）
        self.emit("Py_INCREF(" + fn + ");")

        value = self.new_tmp()
        _dflt_exprs = site.get("default_exprs") or []
        # **有装饰器的内层 def 也走工厂**（#412）：装饰器要拿到"真函数对象" ✅
        # （C 函数的 `__name__` 只读 ✅、`singledispatch.register` 也不收 ✅）。
        # **有注解的也要走工厂**：C 函数（builtin）不能设 `__annotations__` ✅（#415）。
        if site["captures"] or _dflt_exprs or site.get("decorators") or site.get("annotations"):
            # **这个 def 专属的 cell 字典**（#153）：默认值不是字面量时，CPython 在 def 语句处
            # 求值、每个函数对象各自记住；这里同样每次 def 语句执行都建一个新字典、把值塞进去，
            # 再把字典作为隐藏首参传给 helper —— 循环里的 def 才不会共享同一份默认值。
            _cells_expr = self.cells_var
            if not _cells_expr and self.closure_names:
                _cells_expr = self.local_var("_crft_cells")
            if _dflt_exprs:
                _own = self.new_tmp()
                self.emit(_own + " = PyDict_New();")
                self.emit("if (" + _own + " == NULL) goto crft_error;")
                if _cells_expr:
                    self.emit("if (PyDict_SetItemString(" + _own + ", \"\\001parent\", " + _cells_expr + ") < 0) goto crft_error;")
                for _ckey, _expr in _dflt_exprs:
                    _dv = self.emit_expr(_expr)
                    if _dv is None:
                        raise Unsupported("嵌套 def 的默认值表达式没法求值")
                    self.emit("if (" + _dv + " == NULL) goto crft_error;")
                    self.emit("if (PyDict_SetItemString(" + _own + ", " + c_string(_ckey) + ", " + _dv + ") < 0) goto crft_error;")
                _cells_expr = _own
            if not _cells_expr:
                # **没有捕获**：给一个空字典 ✅（工厂签名固定 ✅）。
                _cells_expr = self.new_tmp()
                self.emit(_cells_expr + " = PyDict_New();")
                self.emit("if (" + _cells_expr + " == NULL) goto crft_error;")
            # **用闭包工厂包成真函数对象**（#410）：`functools.partial` 不接受属性 ✅，
            # `functools.wraps` 这类装饰器就没法工作 ✅。
            fac = self.new_tmp()
            self.emit(fac + " = PyDict_GetItemString(crft_helper_ns, " + c_string("_crft_make_closure" if (site["captures"] or _dflt_exprs) else "_crft_make_closure0") + ");")
            self.emit("if (" + fac + " == NULL) { PyErr_SetString(PyExc_NameError, \"crft: closure factory missing\"); goto crft_error; }")
            self.emit("Py_INCREF(" + fac + ");")
            _nm_tmp = self.new_tmp()
            _doc_tmp = self.new_tmp()
            self.emit(_nm_tmp + " = PyUnicode_FromString(" + c_string(site["def_name"]) + ");")
            self.emit("if (" + _nm_tmp + " == NULL) goto crft_error;")
            self.emit(_doc_tmp + " = PyUnicode_FromString(" + c_string(site.get("doc") or "") + ");")
            self.emit("if (" + _doc_tmp + " == NULL) goto crft_error;")
            _pnames = site.get("argnames") or []
            _sig_ok = bool(site.get("simple_sig")) and bool(_pnames)
            _arg_t = self.new_tmp()
            self.emit(_arg_t + " = PyTuple_New(" + str(len(_pnames) if _sig_ok else 0) + ");")
            self.emit("if (" + _arg_t + " == NULL) goto crft_error;")
            if _sig_ok:
                for _ai, _pn in enumerate(_pnames):
                    self.emit("PyTuple_SET_ITEM(" + _arg_t + ", " + str(_ai) + ", PyUnicode_FromString(" + c_string(_pn) + "));")
            # **把"参数名 -> cells 键"传下去**（#459）：工厂据此把默认值放进 `__signature__` ✅。
            # 只有"有非常量默认值"的内层 def 才有这张表 ✅（常量默认值在旧路径里本来就没有签名 ✅）。
            _dflt_map = dict(site.get("default_cells") or {}) if _dflt_exprs else {}
            _dflt_tmp = None
            if _dflt_map:
                _dflt_tmp = self.new_tmp()
                self.emit(_dflt_tmp + " = PyDict_New();")
                self.emit("if (" + _dflt_tmp + " == NULL) goto crft_error;")
                for _dn, _dck in sorted(_dflt_map.items()):
                    _tk = self.new_tmp()
                    self.emit(_tk + " = PyUnicode_FromString(" + c_string(_dck) + ");")
                    self.emit("if (" + _tk + " == NULL) goto crft_error;")
                    self.emit("if (PyDict_SetItemString(" + _dflt_tmp + ", " + c_string(_dn) + ", " + _tk + ") < 0) { Py_DECREF(" + _tk + "); goto crft_error; }")
                    self.emit("Py_DECREF(" + _tk + ");")
                    self.emit(_tk + " = NULL;")
            self.emit(value + " = PyObject_CallFunctionObjArgs(" + fac + ", " + fn + ", " + (_cells_expr + ", " if (site["captures"] or _dflt_exprs) else "") + _nm_tmp + ", " + _doc_tmp + ", " + _arg_t + ", " + ((_dflt_tmp + ", ") if _dflt_tmp else "") + "NULL);")
            if _dflt_tmp:
                self.emit("Py_DECREF(" + _dflt_tmp + ");")
                self.emit(_dflt_tmp + " = NULL;")
            self.emit("Py_DECREF(" + _arg_t + ");")
            self.emit(_arg_t + " = NULL;")
            self.emit("Py_DECREF(" + _nm_tmp + ");")
            self.emit(_nm_tmp + " = NULL;")
            self.emit("Py_DECREF(" + _doc_tmp + ");")
            self.emit(_doc_tmp + " = NULL;")
            self.emit("Py_DECREF(" + fac + ");")
            self.emit(fac + " = NULL;")
            self.emit("if (" + value + " == NULL) goto crft_error;")
        else:
            self.emit(value + " = Py_NewRef(" + fn + ");")
        # **`__annotations__`**（#413 ✅）：`functools.singledispatch.register` 要读注解 ✅、
        # 没有它就报 `Invalid first argument to register()` ✅。
        _ann_specs = site.get("annotations") or []
        if _ann_specs:
            _ns2 = self.new_tmp()
            self.emit(_ns2 + " = PyDict_New();")
            self.emit("if (" + _ns2 + " == NULL) goto crft_error;")
            for _lname in sorted(self.scope.locals_):
                if _lname.startswith("_crft") or _lname in self.global_names:
                    continue
                if _lname in self.cell_names and self.cells_var:
                    self.emit("if (PyDict_GetItemString(" + self.cells_var + ", " + c_string(_lname) + ") != NULL) { if (PyDict_SetItemString(" + _ns2 + ", " + c_string(_lname) + ", PyDict_GetItemString(" + self.cells_var + ", " + c_string(_lname) + ")) < 0) goto crft_error; }")
                else:
                    _lv3 = self.local_var(_lname)
                    self.emit("if (" + _lv3 + " != NULL) { if (PyDict_SetItemString(" + _ns2 + ", " + c_string(_lname) + ", " + _lv3 + ") < 0) goto crft_error; }")
            _annd = self.new_tmp()
            self.emit(_annd + " = PyDict_New();")
            self.emit("if (" + _annd + " == NULL) goto crft_error;")
            for _pname, _ann_src in _ann_specs:
                _av = self.new_tmp()
                self.emit(_av + " = PyRun_String(" + c_string(_ann_src) + ", Py_eval_input, crft_globals, " + _ns2 + ");")
                self.emit("if (" + _av + " == NULL) goto crft_error;")
                self.emit("if (PyDict_SetItemString(" + _annd + ", " + c_string(_pname) + ", " + _av + ") < 0) goto crft_error;")
                self.emit("Py_DECREF(" + _av + ");")
                self.emit(_av + " = NULL;")
            self.emit("if (PyObject_SetAttrString(" + value + ", \"__annotations__\", " + _annd + ") < 0) goto crft_error;")
            # **内层不再设 `__annotate__`**（#477）：装上它之后 ✅，内层带注解的函数被**第二次**调用会
            # **访问违例**（6 行最小复现 ✅：第一次正常 ✅、第二次 0xC0000005 ✅）。
            # 宁可"注解读不到"也不崩 ✅ —— 模块级那条路（#460）保留 ✅（每次模块只走一遍 ✅）。
            self.emit("Py_DECREF(" + _annd + ");")
            self.emit(_annd + " = NULL;")
            self.emit("Py_DECREF(" + _ns2 + ");")
            self.emit(_ns2 + " = NULL;")
        # **内层 def 的装饰器**（#409 ✅ 以前整个被丢掉 ✅）：按**逆序**应用 ✅；
        # 装饰器表达式只支持"**单个标识符**" ✅（局部 / cell / 全局都能取 ✅）——
        # 更复杂的表达式就回退 ✅（宁可回退，不要算错 ✅）。
        for _dec_repr in reversed(site.get("decorators") or ()):
            _dec_name = _dec_repr.strip()
            _dec = self.new_tmp()
            if not _dec_name.isidentifier():
                # **表达式装饰器**（#412）：把当前作用域的局部 + cell 造成一个字典 ✅、
                # 用它当 locals 求值装饰器表达式 ✅（`functools.wraps(fn)` / `abc.register` 都能用 ✅）。
                _ns = self.new_tmp()
                self.emit(_ns + " = PyDict_New();")
                self.emit("if (" + _ns + " == NULL) goto crft_error;")
                for _lname in sorted(self.scope.locals_):
                    if _lname.startswith("_crft") or _lname in self.global_names:
                        continue
                    if _lname in self.cell_names and self.cells_var:
                        self.emit("if (PyDict_GetItemString(" + self.cells_var + ", " + c_string(_lname) + ") != NULL) { if (PyDict_SetItemString(" + _ns + ", " + c_string(_lname) + ", PyDict_GetItemString(" + self.cells_var + ", " + c_string(_lname) + ")) < 0) goto crft_error; }")
                    else:
                        _lv2 = self.local_var(_lname)
                        self.emit("if (" + _lv2 + " != NULL) { if (PyDict_SetItemString(" + _ns + ", " + c_string(_lname) + ", " + _lv2 + ") < 0) goto crft_error; }")
                _src_tmp = self.new_tmp()
                self.emit(_src_tmp + " = PyRun_String(" + c_string(_dec_name) + ", Py_eval_input, crft_globals, " + _ns + ");")
                self.emit("Py_DECREF(" + _ns + ");")
                self.emit(_ns + " = NULL;")
                self.emit("if (" + _src_tmp + " == NULL) goto crft_error;")
                self.emit(_dec + " = " + _src_tmp + ";")
                self.emit(_src_tmp + " = NULL;")
            elif _dec_name in self.scope.locals_ and _dec_name not in self.global_names:
                if _dec_name in self.cell_names and self.cells_var:
                    self.emit("if (PyDict_GetItemString(" + self.cells_var + ", " + c_string(_dec_name) + ") == NULL) { PyErr_SetString(PyExc_NameError, " + c_string("crft: decorator missing") + "); goto crft_error; }")
                    self.emit(_dec + " = Py_NewRef(PyDict_GetItemString(" + self.cells_var + ", " + c_string(_dec_name) + "));")
                else:
                    _lv = self.local_var(_dec_name)
                    self.emit("if (" + _lv + " == NULL) { PyErr_SetString(PyExc_NameError, " + c_string("crft: decorator未绑定: " + _dec_name) + "); goto crft_error; }")
                    self.emit(_dec + " = Py_NewRef(" + _lv + ");")
            else:
                self.global_names.add(_dec_name)
                self.emit(_dec + " = crft_load_key(crft_globals, crft_builtins, crft_key_" + c_ident(_dec_name) + ", " + c_string(_dec_name) + ");")
                self.emit("if (" + _dec + " == NULL) goto crft_error;")
            _next = self.new_tmp()
            self.emit(_next + " = PyObject_CallOneArg(" + _dec + ", " + value + ");")
            self.emit("Py_DECREF(" + _dec + ");")
            self.emit(_dec + " = NULL;")
            self.emit("if (" + _next + " == NULL) goto crft_error;")
            self.emit("Py_DECREF(" + value + ");")
            self.emit(value + " = " + _next + ";")
            self.emit(_next + " = NULL;")
        # **借用的引用** ✅ -> 之后不会再用了 ✅ -> 置 NULL ✅（出口清理会 DECREF 临时变量 ✅）
        self.emit(fn + " = NULL;")
        var = self.local_var(site["def_name"])
        self.emit("Py_XDECREF(" + var + ");")
        self.emit(var + " = " + value + ";")
        self.emit(value + " = NULL;")
        # **被更内层捕获** ✅ -> 也要镜像进 cell 字典 ✅
        # （嵌套 def 的"赋值"没走 emit_assign ✅ -> 以前漏了 ✅ -> 内层 KeyError ✅ 实测 ✅）
        if site["def_name"] in self.cell_names and self.cells_var:
            self.emit("if (PyDict_SetItemString(" + self.cells_var + ", " + c_string(site["def_name"]) + ", " + var + ") < 0) goto crft_error;")

    def _super_first_arg(self):
        """零参 `super()` 用的“第一个参数” ✅（self / cls / mcls ✅）。"""
        names = list((self.params or {}).get("names") or [])
        if not names:
            return None
        first = names[0]
        if first not in self.scope.locals_:
            return None
        if first in ("self", "cls"):
            return first
        if str(getattr(self, "func_name", "")).endswith(".__new__"):
            return first
        return None

    def bind_name(self, name: str, value_var: str) -> None:
        """把 value_var（**所有权转移** ✅）绑到名字上 ✅ —— 局部写局部 ✅，否则写模块全局 ✅。

        **函数里的 import 必须绑定局部** ✅ —— 以前一律写 globals ✅ ->
        局部变量永远是 NULL ✅ -> 用到就崩 ✅（实测：访问违例 ✅）。
        """
        if name in self.cells_only and self.cells_var:
            # **只住 cell 字典** ✅ —— 内层 `nonlocal` 写回后外层也要看见新值 ✅
            self.emit("if (PyDict_SetItemString(" + self.cells_var + ", " + c_string(name) + ", " + value_var + ") < 0) goto crft_error;")
            return
        if name in self.scope.locals_ and name not in self.global_names:
            var = self.local_var(name)
            self.emit("Py_XDECREF(" + var + ");")
            self.emit(var + " = " + value_var + ";")
            self.emit(value_var + " = NULL;")
            return
        self.emit("if (PyDict_SetItemString(crft_globals, " + c_string(name) + ", " + value_var + ") < 0) goto crft_error;")
        self.emit("Py_DECREF(" + value_var + ");")
        self.emit(value_var + " = NULL;")

    def emit_try(self, node) -> None:
        """try/except ✅ —— 通过**每函数的 try 栈** + 错误处的 handler 分派 ✅ ✅。

        机制 ✅：
        - 每个 try 块压栈 ✅（记录它的编号 ✅ 与 handler 类型 ✅）；
        - 函数体出错 ✅ → 跳到 crft_error ✅ → 取栈顶 ✅ → 按编号分派 ✅；
        - handler 体**内联** ✅（这样能看见外层局部变量 ✅ ✅）；
        - handler 跑完 ✅ → 跳到该 try 的结束标签 ✅ ✅（继续执行 ✅）；
        - 没有 handler 匹配 ✅ → 弹栈 ✅ → 继续外层 try ✅ ✅ → 都没有 ✅ → 真错误 ✅ ✅。
        """
        if node.get("finalbody"):
            # **try/.../finally** ✅：先处理内层（body + handlers + else ✅），再包一层 finally ✅
            inner = _TryBody(node)
            self.emit_finally(node.get("finalbody", []), inner)
            return
        handlers = node.get("handlers", [])
        if not handlers:
            raise Unsupported("没有 handler 的 try")
        if len(handlers) > MAX_TRY_HANDLERS:
            raise Unsupported("try 的 handler 过多")
        try_id = len(self.try_blocks)
        label_id = self.try_label_index
        self.try_label_index += 1
        # **先占位、再生成 handler 体**（#407 ✅ —— #405 的真正根因 ✅）：
        # `try_id` 是 `len(self.try_blocks)` ✅。以前**先**生成 handler 体、**后**才把自己 append 进去 ✅；
        # handler 体里若有嵌套 `try` ✅，那个嵌套 try 会先 append ✅ -> 它拿到**自己的** id ✅、
        # 而外层拿到 id+1 ✅ -> `switch` 的 `case` 顺序按列表顺序 ✅ -> **两个 case 的内容错位** ✅
        # （实测：外层 handler 的语句跑到了嵌套 try 的 case 里 ✅ -> 局部变量读到 NULL ✅）。
        # 修法 ✅：**先 append 占位** ✅（id 按源码顺序发号 ✅），handler 体生成完再回填 ✅。
        _block = {"handlers": handlers, "bodies": None, "label_id": label_id}
        self.try_blocks.append(_block)
        # **handler 体单独生成** ✅ —— 放在错误处的分派里 ✅（handler 需要看见外层局部变量 ✅ ✅）；
        # 临时变量 ✅ 此时登记 ✅ → 函数级声明 ✅ ✅ 才会包含它们 ✅ ✅。
        handler_bodies = []
        for handler in handlers:
            saved = self.lines
            self.lines = []
            for stmt in handler.kids:
                self.emit_stmt(stmt)
            handler_bodies.append(self.lines)
            self.lines = saved
        # **必须记住 `label_id`** ✅ —— 分派里"跑完 handler 跳到结束标签"用的是**标签编号** ✅，
        # 不是分派编号 `try_id` ✅（两者在嵌套/多次生成时会不同 ✅ -> 跳到不存在的标签 ✅ 实测 ✅）。
        _block["bodies"] = handler_bodies
        self.emit("{")
        self.emit("    if (crft_try_n >= " + str(MAX_TRY_DEPTH) + ") {")
        self.emit("        PyErr_SetString(PyExc_RuntimeError, \"crft: try/with nesting too deep\");")
        self.emit("        goto crft_error;")
        self.emit("    }")
        self.emit("    int crft_ti = crft_try_n++;")
        self.emit("    crft_try_idx[crft_ti] = " + str(try_id) + ";")
        self.emit("    crft_try_nh[crft_ti] = " + str(len(handlers)) + ";")
        for j, handler in enumerate(handlers):
            htype = handler.get("type")
            if htype is None:
                # **借用引用** ✅ -> 自己拿一份 ✅（弹栈时要 DECREF ✅ ✅）
                self.emit("    Py_INCREF(PyExc_Exception);")
                self.emit("    crft_try_types[crft_ti][" + str(j) + "] = PyExc_Exception;")
            else:
                hv = self.emit_expr(htype)
                # **所有权转移给帧** ✅ -> 临时变量置 NULL ✅（否则二次释放 ✅ ✅）
                self.emit("    crft_try_types[crft_ti][" + str(j) + "] = " + hv + ";")
                self.emit("    " + hv + " = NULL;")
        for stmt in node.get("body", []):
            self.emit_stmt(stmt)
        if getattr(self, "gen_mode", False):
            # **生成器**（第 46 轮）：恢复点是 `goto` 到循环体/try 体里的标签，
            # 会**跳过** `int crft_ti = crft_try_n++;` —— `crft_ti` 是未初始化的。
            # 所以这里用一个**紧跟标签之后声明**的索引（`crft_try_n - 1`），值与原 `crft_ti` 相同。
            self.emit("    { int crft_tk = crft_try_n - 1;")
            self.emit("      crft_try_n--;")
            for j in range(len(handlers)):
                self.emit("      Py_XDECREF(crft_try_types[crft_tk][" + str(j) + "]);")
                self.emit("      crft_try_types[crft_tk][" + str(j) + "] = NULL;")
            self.emit("    }")
        else:
            self.emit("    crft_try_n--;")
            for j in range(len(handlers)):
                self.emit("    Py_XDECREF(crft_try_types[crft_ti][" + str(j) + "]);")
                self.emit("    crft_try_types[crft_ti][" + str(j) + "] = NULL;")
        # **else 只在这条"正常完成"的路上跑** ✅（handler 直接跳到结束标签 ✅ -> 不跑 else ✅）
        for stmt in node.get("orelse", []):
            self.emit_stmt(stmt)
        self.emit("    goto crft_try_end_" + str(label_id) + ";")
        self.emit("}")
        # **结束标签** ✅ —— handler 跑完后跳到这里 ✅（继续执行 ✅ ✅）
        self.emit("crft_try_end_" + str(label_id) + ": ;")

    def inline_finally(self, lines, seq: int) -> None:
        """**内联一份 finally 体** —— 标签加副本编号（#197）。

        finally 体会被复制多份（正常 / 异常 / 每个 return-break-continue），
        而标签是生成时固定的文本 -> 复制几份就有几个同名标签 -> C2045。
        每份换成 ..._<seq>_<n> 就互不冲突。
        """
        # **名字里可能有下划线** ✅（`crft_try_end_0` ✅ `crft_finally_end_2000` ✅）——
        # 原来的 `crft_([A-Za-z]+)_(\d+)` 只认**单段**名字 ✅ -> 一个都没匹配上 ✅
        # -> 标签压根没被重写 ✅（实测：三段全是 `crft_try_end_0` ✅）。
        # **finally 体里的 try 必须连分派一起复制**（#202）——
        # 标签会随副本改写，但 case 块只发一份 -> 分派 goto 指向被改写的标签（未定义）。
        # 做法：给每份副本里的 try 分配新编号 + 新标签，并把 handler 体克隆成新的分派项。
        clones = {}
        joined = "\n".join(lines)
        for _m in sorted({int(x) for x in re.findall(r"crft_try_end_(\d+)\b", joined)}):
            _src = None
            for _i, _b in enumerate(self.try_blocks):
                if _b.get("label_id") == _m:
                    _src = (_i, _b)
                    break
            if _src is None:
                continue
            _old_id, _b = _src
            _new_id = len(self.try_blocks)
            # 副本里的标签会被重写成 crft_try_end_<seq>_<m>，所以新标签就用同样的形式
            _new_label = str(seq) + "_" + str(_m)
            self.try_blocks.append({"handlers": _b["handlers"], "bodies": _b["bodies"], "label_id": _new_label})
            # 原块的标签只出现在**副本里**（已被改写）-> 原块不能再发分派，否则 goto 指向不存在的标签
            _b["retired"] = True
            clones[_m] = (_old_id, _new_id, _new_label)
        pattern = re.compile(r"crft_([A-Za-z_]+?)_(\d+)\b")
        for line in lines:
            out_line = pattern.sub(lambda m: "crft_" + m.group(1) + "_" + str(seq) + "_" + m.group(2), line)
            for _m, (_old_id, _new_id, _new_label) in clones.items():
                # 标签已由上面的 sub 写成 <seq>_<m>，与 dispatch 用的一致，无需再改
                out_line = out_line.replace("crft_try_idx[crft_ti] = " + str(_old_id) + ";",
                                            "crft_try_idx[crft_ti] = " + str(_new_id) + ";")
            self.emit(out_line)

    def emit_finally(self, finalbody, inner) -> None:
        """**finally** ✅ —— 四条路都要跑 ✅（正常 ✅ / 异常 ✅ / return-break-continue ✅）。

        做法 ✅：finally 体先生成一份**行列表** ✅ ->
        - 正常路径：body 之后直接内联 ✅；
        - 异常路径：分派里跑它 ✅ 然后**继续抛** ✅；
        - return/break/continue：跳之前把它们（由内向外 ✅）内联 ✅。
        代价是 finally 体被复制几份 ✅ —— 但正确性最好懂 ✅。
        """
        fid = FINALLY_FRAME_BASE + len(self.finally_blocks)
        saved = self.lines
        self.lines = []
        for stmt in finalbody:
            self.emit_stmt(stmt)
        body_lines = self.lines
        self.lines = saved
        self.emit("{")
        self.emit("    if (crft_try_n >= " + str(MAX_TRY_DEPTH) + ") {")
        self.emit("        PyErr_SetString(PyExc_RuntimeError, \"crft: try/with nesting too deep\");")
        self.emit("        goto crft_error;")
        self.emit("    }")
        self.emit("    int crft_ti = crft_try_n++;")
        self.emit("    crft_try_idx[crft_ti] = " + str(fid) + ";")
        self.finally_blocks.append({"id": fid, "lines": body_lines})
        self.finally_all.append({"id": fid, "lines": body_lines})
        for stmt in inner.statements():
            self.emit_stmt(stmt)
        self.finally_blocks.pop()
        self.emit("    crft_try_n--;")
        self.finally_copy_seq += 1
        self.inline_finally(body_lines, self.finally_copy_seq)
        self.emit("}")
        self.emit("crft_finally_end_" + str(fid) + ": ;")

    def emit_finally_runaways(self, since_depth: int = 0) -> None:
        """return / break / continue 之前 ✅：把**还在栈上的 finally 体**由内向外跑掉 ✅。"""
        for block in reversed(self.finally_blocks[since_depth:]):
            self.finally_copy_seq += 1
            self.inline_finally(block["lines"], self.finally_copy_seq)


    def emit_try_handlers(self) -> list:
        """错误处的 handler 分派 ✅（switch ✅ —— handler 体需要看见外层局部变量 ✅ ✅）。

        **必须返回行列表** ✅ —— 直接 self.emit ✅ 会追加到 gen.lines ✅，
        而函数体早已 join ✅ ✅ → 分派代码会**丢失** ✅ ✅（实测 ✅）。
        """
        # **纯 try/finally 也要分派**（#155 差分 fuzz 逮到）：以前这里只看 try_blocks / with_blocks，
        # 于是 `try: ... finally: ...` 在**异常路径**上根本没有分派 -> finally 被跳过。
        if not self.try_blocks and not self.with_blocks and not self.finally_all:
            return []
        start = len(self.lines)
        self.emit("    if (crft_try_n > 0) {")
        self.emit("        int crft_ti = crft_try_n - 1;")
        self.emit("        PyObject *crft_et = NULL, *crft_ev = NULL, *crft_etb = NULL;")
        self.emit("        int crft_m = -1;")
        self.emit("        PyErr_Fetch(&crft_et, &crft_ev, &crft_etb);")
        self.emit("        PyErr_NormalizeException(&crft_et, &crft_ev, &crft_etb);")
        if self.needs_cur_exc:
            # **"当前异常"= 这次捕获到的异常** ✅（裸 raise 要重抛它 ✅）
            self.emit("        PyObject *crft_prev_exc = crft_cur_exc;")
            self.emit("        crft_cur_exc = crft_ev != NULL ? Py_NewRef(crft_ev) : NULL;")
        self.emit("        switch (crft_try_idx[crft_ti]) {")
        for try_id, block in enumerate(self.try_blocks):
            if block.get("retired"):
                continue
            handlers = block["handlers"]
            self.emit("            case " + str(try_id) + ": {")
            self.emit("                for (int j = 0; j < " + str(len(handlers)) + "; j++) {")
            self.emit("                    if (crft_try_types[crft_ti][j] != NULL && PyErr_GivenExceptionMatches(crft_ev, crft_try_types[crft_ti][j])) { crft_m = j; break; }")
            self.emit("                }")
            self.emit("                if (crft_m < 0) {")
            self.emit("                    goto crft_no_match;")
            self.emit("                }")
            # **命中** ✅ -> 先弹栈 ✅ + 释放类型 ✅（原来漏了 ✅ -> 栈越积越多 ✅ ✅）
            self.emit("                crft_try_n--;")
            for j in range(len(handlers)):
                self.emit("                Py_XDECREF(crft_try_types[crft_ti][" + str(j) + "]);")
                self.emit("                crft_try_types[crft_ti][" + str(j) + "] = NULL;")
            for j, handler in enumerate(handlers):
                name = handler.get("name")
                if name:
                    self.emit("                if (crft_m == " + str(j) + ") {")
                    self.emit("                    Py_INCREF(crft_ev);")
                    self.emit("                    " + self.local_var(name) + " = crft_ev;")
                    self.emit("                }")
            # **把异常状态交给解释器**（#392 ✅ 已用最小 C 扩展验证 ✅）：
            # `PyErr_SetExcInfo` 设**完整三元组** ✅ -> `sys.exc_info()` 正常 ✅、
            # 之后 `PyErr_SetObject` 会**自动**给新异常补 `__context__` ✅（只设 value 的 `SetHandledException` 不够 ✅）。
            self.emit("                PyErr_GetExcInfo(&crft_prev_et, &crft_prev_ev, &crft_prev_etb);")
            self.emit("                PyErr_SetExcInfo(Py_NewRef((PyObject *)Py_TYPE(crft_ev)), Py_NewRef(crft_ev), crft_etb != NULL ? Py_NewRef(crft_etb) : Py_NewRef(Py_None));")
            # **释放三元组** ✅（名字已 INCREF ✅ 不会悬空 ✅）
            self.emit("                Py_XDECREF(crft_et); Py_XDECREF(crft_ev); Py_XDECREF(crft_etb);")
            self.emit("                crft_et = NULL; crft_ev = NULL; crft_etb = NULL;")
            for j in range(len(handlers)):
                self.emit("                if (crft_m == " + str(j) + ") {")
                # **裸 raise 要用"当前异常"** ✅ —— 进 handler 前保存 ✅、出 handler 后恢复 ✅
                # **"当前异常"在分派开始时设好** ✅（见下 ✅ —— 这里不用再设 ✅）
                for line in block["bodies"][j]:
                    self.emit(line)
                # **恢复上一层异常状态**（与上面的 Get 成对 ✅；Set 会偷引用 ✅）
                self.emit("                    PyErr_SetExcInfo(crft_prev_et, crft_prev_ev, crft_prev_etb);")
                self.emit("                    crft_prev_et = NULL; crft_prev_ev = NULL; crft_prev_etb = NULL;")
                if self.needs_cur_exc:
                    self.emit("                    Py_XDECREF(crft_cur_exc);")
                    self.emit("                    crft_cur_exc = crft_prev_exc;")
                self.emit("                    goto crft_try_end_" + str(block.get("label_id", try_id)) + ";")
                self.emit("                }")
            self.emit("                break;")
            self.emit("            }")
        for block in self.finally_all:
            fid = block["id"]
            self.emit("            case " + str(fid) + ": {")
            self.emit("                crft_try_n--;")
            self.finally_copy_seq += 1
            self.inline_finally(block["lines"], self.finally_copy_seq)
            # **跑完 finally 继续抛** ✅（finally 里的 return 会自己跳走 ✅）
            self.emit("                PyErr_Restore(crft_et, crft_ev, crft_etb);")
            self.emit("                crft_et = NULL; crft_ev = NULL; crft_etb = NULL;")
            self.emit("                goto crft_error;")
            self.emit("                break;")
            self.emit("            }")
        for wid in self.with_blocks:
            self.emit("            case " + str(wid) + ": {")
            self.emit("                if (crft_with_mgr[crft_ti] == NULL) { goto crft_no_match; }")
            # **NULL 不能直接传给 Py_BuildValue** ✅ —— traceback 常常是 NULL ✅
            # （实测：SystemError: NULL object passed to Py_BuildValue ✅）
            self.emit("                PyObject *crft_ea = crft_et != NULL ? crft_et : Py_None;")
            self.emit("                PyObject *crft_eb = crft_ev != NULL ? crft_ev : Py_None;")
            self.emit("                PyObject *crft_ec = crft_etb != NULL ? crft_etb : Py_None;")
            self.emit("                PyObject *crft_wr = PyObject_CallMethod(crft_with_mgr[crft_ti], \"__exit__\", \"OOO\", crft_ea, crft_eb, crft_ec);")
            self.emit("                crft_try_n--;")
            self.emit("                if (crft_wr == NULL) {")
            self.emit("                    Py_XDECREF(crft_et); Py_XDECREF(crft_ev); Py_XDECREF(crft_etb);")
            self.emit("                    crft_et = NULL; crft_ev = NULL; crft_etb = NULL;")
            self.emit("                    goto crft_error;")
            self.emit("                }")
            self.emit("                crft_m = PyObject_IsTrue(crft_wr);")
            self.emit("                Py_DECREF(crft_wr);")
            self.emit("                if (crft_m < 0) {")
            self.emit("                    Py_XDECREF(crft_et); Py_XDECREF(crft_ev); Py_XDECREF(crft_etb);")
            self.emit("                    crft_et = NULL; crft_ev = NULL; crft_etb = NULL;")
            self.emit("                    goto crft_error;")
            self.emit("                }")
            self.emit("                if (crft_m > 0) {")
            self.emit("                    Py_XDECREF(crft_et); Py_XDECREF(crft_ev); Py_XDECREF(crft_etb);")
            self.emit("                    crft_et = NULL; crft_ev = NULL; crft_etb = NULL;")
            self.emit("                    goto crft_with_end_" + str(wid) + ";")
            self.emit("                }")
            # **不抑制** ✅ -> 帧已弹 ✅ -> 直接把异常交给外层 ✅
            # （原来走 crft_no_match ✅ -> 又弹一次 ✅ -> 把外层 try 帧也弹掉了 ✅ ✅）
            self.emit("                PyErr_Restore(crft_et, crft_ev, crft_etb);")
            self.emit("                crft_et = NULL; crft_ev = NULL; crft_etb = NULL;")
            self.emit("                goto crft_error;")
            self.emit("                break;")
            self.emit("            }")
        self.emit("        }")
        self.emit("crft_no_match:")
        self.emit("        crft_try_n--;")
        self.emit("        PyErr_Restore(crft_et, crft_ev, crft_etb);")
        self.emit("        crft_et = NULL; crft_ev = NULL; crft_etb = NULL;")
        self.emit("        goto crft_error;")
        self.emit("    }")
        return self.lines[start:]

    def emit_assign(self, target, value_var: str) -> None:
        """赋值到目标 ✅（value_var 的所有权转移给目标 ✅）。"""
        kind = target.kind
        if kind == "name":
            name = target.get("id")
            # **推导式目标** ✅ -> 写推导式的临时变量 ✅（不是函数局部 ✅）
            comp_var = self.comp_var(name)
            if comp_var is not None:
                self.emit("Py_XSETREF(" + comp_var + ", " + value_var + ");")
                self.emit(value_var + " = NULL;")
                return
            if name in self.scope.locals_:
                var = self.local_var(name)
                self.emit("Py_XDECREF(" + var + ");")
                self.emit(var + " = " + value_var + ";")
                if name in self.cell_names and self.cells_var:
                    # **被内层捕获** ✅ -> 同步进 cell 字典 ✅
                    self.emit("if (PyDict_SetItemString(" + self.cells_var + ", " + c_string(name) + ", " + var + ") < 0) goto crft_error;")
            else:
                self.emit("if (PyDict_SetItemString(crft_globals, " + c_string(name) + ", " + value_var + ") < 0) goto crft_error;")
                self.emit("Py_DECREF(" + value_var + ");")
            self.emit(value_var + " = NULL;")
            return
        if kind == "attr":
            obj = self.emit_expr(target.kids[0])
            self.emit_attr_name(target)
            fast = self.slot_fast_path(target.kids[0], target.get("attr"))
            if fast is None:
                self.emit("if (PyObject_SetAttr(" + obj + ", " + self.attr_ref(target) + ", " + value_var + ") < 0) goto crft_error;")
                self.emit("Py_DECREF(" + value_var + ");")
                self.emit(value_var + " = NULL;")
                return
            struct_name, field, class_name = fast
            # **槽位写入快路径** ✅（类型对得上就按偏移直接写 ✅；否则退回通用路径 ✅）
            self.emit("if (Py_TYPE(" + obj + ") == (PyTypeObject *)crft_type_" + c_ident(class_name) + ") {")
            self.emit("    PyObject *crft_old = ((" + struct_name + " *)" + obj + ")->" + field + ";")
            self.emit("    ((" + struct_name + " *)" + obj + ")->" + field + " = " + value_var + ";")
            self.emit("    " + value_var + " = NULL;")
            self.emit("    Py_XDECREF(crft_old);")
            self.emit("} else {")
            self.emit("    if (PyObject_SetAttr(" + obj + ", " + self.attr_ref(target) + ", " + value_var + ") < 0) goto crft_error;")
            self.emit("    Py_DECREF(" + value_var + ");")
            self.emit("    " + value_var + " = NULL;")
            self.emit("}")
            return
        if kind == "subscript":
            obj = self.emit_expr(target.kids[0])
            key = self.emit_expr(target.kids[1])
            # **字典直连存** ✅（对应 `STORE_SUBSCR_DICT` ✅）
            self.emit("if (PyDict_CheckExact(" + obj + ")) {")
            self.emit("    if (PyDict_SetItem(" + obj + ", " + key + ", " + value_var + ") < 0) goto crft_error;")
            # **精确 list + 精确 int 下标**（对应 `STORE_SUBSCR_LIST_INT`；第 29 轮 A/B 实测 1.079×）：
            # 负索引按 Python 语义折算，越界自己抛 `IndexError`；值引用先 INCREF 再交给 `PyList_SET_ITEM`
            # （宏只写槽位、不动引用计数 —— 旧值自己 DECREF，语义与 `PyList_SetItem` 一致但更显式）。
            self.emit("} else if (PyList_CheckExact(" + obj + ") && PyLong_CheckExact(" + key + ")) {")
            self.emit("    Py_ssize_t crft_ix = PyLong_AsSsize_t(" + key + ");")
            self.emit("    if (crft_ix == -1 && PyErr_Occurred()) goto crft_error;")
            self.emit("    if (crft_ix < 0) crft_ix += PyList_GET_SIZE(" + obj + ");")
            self.emit("    if (crft_ix < 0 || crft_ix >= PyList_GET_SIZE(" + obj + ")) {")
            self.emit("        PyErr_SetString(PyExc_IndexError, \"list assignment index out of range\");")
            self.emit("        goto crft_error;")
            self.emit("    }")
            self.emit("    { PyObject *crft_old = PyList_GET_ITEM(" + obj + ", crft_ix);")
            self.emit("      Py_INCREF(" + value_var + ");")
            self.emit("      PyList_SET_ITEM(" + obj + ", crft_ix, " + value_var + ");")
            self.emit("      Py_DECREF(crft_old); }")
            self.emit("} else {")
            self.emit("    if (PyObject_SetItem(" + obj + ", " + key + ", " + value_var + ") < 0) goto crft_error;")
            self.emit("}")
            self.emit("Py_DECREF(" + value_var + ");")
            self.emit(value_var + " = NULL;")
            return
        if kind in ("tuple", "list"):
            self.emit_unpack(target, value_var)
            return
        raise Unsupported("赋值目标：" + kind)

    def emit_unpack(self, target, value_var: str) -> None:
        """序列解包 ✅ —— 含**星号解包** ✅（`first, *rest = items` ✅）。

        语义 ✅：星号拿到的**一定是 list** ✅（与 CPython 一致 ✅）；
        元素不够 ✅ -> ValueError ✅（"not enough values" ✅）。
        """
        kids = list(target.kids)
        star_index = next((i for i, kid in enumerate(kids) if kid.kind == "starred"), None)
        if star_index is not None:
            self.emit_unpack_starred(target, kids, star_index, value_var)
            return
        seq = self.new_tmp()
        self.emit(seq + " = PySequence_Fast(" + value_var + ", NULL);")
        self.emit("if (" + seq + " == NULL) goto crft_error;")
        # **必须用 PySequence_Fast_* 宏** ✅ —— `PySequence_Fast` 对 list 输入返回的是**list** ✅，
        # 用 PyTuple_GET_ITEM 会触发 CPython 的断言 ✅（实测：`Assertion failed: PyTuple_Check(op)` ✅）。
        self.emit("if (PySequence_Fast_GET_SIZE(" + seq + ") != " + str(len(kids)) + ") {")
        # **错误消息与 CPython 对齐**（差分 fuzz 逮到：这条文本用户看得见）：
        self.emit("    if (PySequence_Fast_GET_SIZE(" + seq + ") < " + str(len(kids)) + ") {")
        self.emit("        PyErr_Format(PyExc_ValueError, \"not enough values to unpack (expected %d, got %zd)\", " + str(len(kids)) + ", PySequence_Fast_GET_SIZE(" + seq + "));")
        self.emit("    } else {")
        # **CPython 3.14 的文案带实际个数**（#428 ✅）：`too many values to unpack (expected 2, got 3)` ✅
        self.emit("        PyErr_Format(PyExc_ValueError, \"too many values to unpack (expected %d, got %zd)\", " + str(len(kids)) + ", PySequence_Fast_GET_SIZE(" + seq + "));")
        self.emit("    }")
        self.emit("    goto crft_error;")
        self.emit("}")
        for i, kid in enumerate(kids):
            item = self.new_tmp()
            self.emit(item + " = PySequence_Fast_GET_ITEM(" + seq + ", " + str(i) + ");")
            self.emit("Py_INCREF(" + item + ");")
            self.emit_assign(kid, item)
        self.emit("Py_DECREF(" + seq + ");")
        self.emit(seq + " = NULL;")

    def emit_unpack_starred(self, target, kids, star_index: int, value_var: str) -> None:
        """`a, *b, c = seq` ✅ —— 用列表做 ✅（星号就是切片 ✅）。"""
        seq = self.new_tmp()
        self.emit(seq + " = PySequence_List(" + value_var + ");")
        self.emit("if (" + seq + " == NULL) goto crft_error;")
        prefix = star_index
        suffix = len(kids) - star_index - 1
        # **尺寸必须在 DECREF 之前取**（实测：DECREF 后再 PyList_GET_SIZE 会访问违例）。
        _usize = self.new_int_helper()
        self.emit(_usize + " = (int)PyList_GET_SIZE(" + seq + ");")
        self.emit("if (" + _usize + " < " + str(prefix + suffix) + ") {")
        self.emit("    Py_DECREF(" + seq + ");")
        self.emit("    " + seq + " = NULL;")
        self.emit("    PyErr_Format(PyExc_ValueError, \"not enough values to unpack (expected %d, got %d)\", " + str(prefix + suffix) + ", " + _usize + ");")
        self.emit("    goto crft_error;")
        self.emit("}")
        for i in range(prefix):
            item = self.new_tmp()
            self.emit(item + " = PyList_GET_ITEM(" + seq + ", " + str(i) + ");")
            self.emit("Py_INCREF(" + item + ");")
            self.emit_assign(kids[i], item)
        star_kid = kids[star_index]
        inner = star_kid.kids[0] if star_kid.kids else None
        rest = self.new_tmp()
        self.emit(rest + " = PyList_GetSlice(" + seq + ", " + str(prefix) + ", PyList_GET_SIZE(" + seq + ") - " + str(suffix) + ");")
        self.emit("if (" + rest + " == NULL) { Py_DECREF(" + seq + "); " + seq + " = NULL; goto crft_error; }")
        if inner is not None:
            self.emit_assign(inner, rest)
        else:
            self.emit("Py_DECREF(" + rest + ");")
            self.emit(rest + " = NULL;")
        for i in range(suffix):
            index = "PyList_GET_SIZE(" + seq + ") - " + str(suffix - i)
            item = self.new_tmp()
            self.emit(item + " = PyList_GET_ITEM(" + seq + ", " + index + ");")
            self.emit("Py_INCREF(" + item + ");")
            self.emit_assign(kids[star_index + 1 + i], item)
        self.emit("Py_DECREF(" + seq + ");")
        self.emit(seq + " = NULL;")

    # ---------- 循环 ✅ ----------
    def _range_args(self, node):
        """`range(...)` 的实参 IR 节点 ✅（1~3 个 ✅ 无关键字 ✅）；否则 None ✅。"""
        if node.kind != "call" or node.get("keywords"):
            return None
        head = node.kids[0]
        if head.kind != "name" or head.get("id") != "range":
            return None
        # 同名局部/参数/模块绑定遮蔽了 range -> 不是内建
        if not self.node_is_builtin(head):
            return None
        args = list(node.kids[1:])
        if not 1 <= len(args) <= 3:
            return None
        # **`range(*t)` 不能走快路径**：starred 的发射只是"取内层值"，
        # 以前这里不判 -> 生成 `range(t)` -> 运行期 "tuple cannot be interpreted as an integer"。
        if any(arg is not None and arg.kind == "starred" for arg in args):
            return None
        return args

    def emit_range_loop(self, node, rng_args) -> None:
        """**`for i in range(...)` 的快路径** ✅ —— 免掉迭代器协议 ✅。

        语义**完全等价** ✅（保守判定 ✅）：
        - 三个参数先走 `PyNumber_Index` ✅（与 `range` 一致 ✅ —— 非整数会抛 TypeError ✅）；
        - 转成 `long long` ✅，**溢出就退回**通用迭代器路径 ✅（大范围仍然正确 ✅）；
        - 每轮自己造一个 PyLong 给 `i` ✅ —— 与迭代器给的那个**对象语义相同** ✅。
        所以**没有任何可观察差异** ✅：`i` 还是真的 int 对象 ✅、`range` 的边界/步长语义照旧 ✅。
        """
        # **迭代器/range 对象要在 begin_loop 之前申请** ✅ ——
        # 循环体末尾的清理会释放"begin_loop 之后新建的临时变量/辅助变量" ✅，
        # 把 rng/it 放在之后 ✅ -> 第一轮结束就被释放 ✅ -> 崩溃 ✅（实测 ✅）。
        it = self.new_helper()
        rng = self.new_tmp()
        item = self.new_tmp()
        depth_var, broke_var = self.begin_loop()
        srcs = [self.emit_expr(arg) for arg in rng_args]
        idx = [self.new_int_helper() for _ in range(3)]
        cur = "crft_rcur_" + str(self.loop_index)
        stop = "crft_rstop_" + str(self.loop_index)
        step = "crft_rstep_" + str(self.loop_index)
        for name in (cur, stop, step):
            if name not in self.int64_helpers:
                self.int64_helpers.append(name)
        fast = "crft_rfast_" + str(self.loop_index)
        if fast not in self.int_helpers:
            self.int_helpers.append(fast)
        # **构造真正的 range 对象** ✅ —— 慢路径直接用它 ✅（也保住异常语义 ✅）
        self.emit(rng + " = PyObject_CallFunctionObjArgs((PyObject *)&PyRange_Type, "
                  + ", ".join(srcs) + ", NULL);" if len(srcs) == 1 else
                  rng + " = PyObject_CallFunctionObjArgs((PyObject *)&PyRange_Type, "
                  + ", ".join(srcs) + ", NULL);")
        self.emit("if (" + rng + " == NULL) goto crft_error;")

        # **快路径判定** ✅：三个参数都是精确 int ✅ 且都能装进 int64 ✅
        def _conv(pos: int, arg_src: str, var: str, fallback: str) -> None:
            self.emit("    " + idx[pos] + " = PyLong_AsLongLong(" + arg_src + ");")

        self.emit(fast + " = 1;")
        self.emit("if (!(PyLong_CheckExact(" + srcs[0] + "))) " + fast + " = 0;")
        if len(srcs) >= 2:
            self.emit("if (!(PyLong_CheckExact(" + srcs[1] + "))) " + fast + " = 0;")
        if len(srcs) >= 3:
            self.emit("if (!(PyLong_CheckExact(" + srcs[2] + "))) " + fast + " = 0;")
        self.emit("if (" + fast + ") {")
        self.emit("    PyErr_Clear();")
        self.emit("    " + cur + " = PyLong_AsLongLong(" + srcs[0] + ");")
        self.emit("    if (" + cur + " == -1 && PyErr_Occurred()) { PyErr_Clear(); " + fast + " = 0; }")
        if len(srcs) >= 2:
            self.emit("    if (" + fast + ") {")
            self.emit("        " + stop + " = PyLong_AsLongLong(" + srcs[1] + ");")
            self.emit("        if (" + stop + " == -1 && PyErr_Occurred()) { PyErr_Clear(); " + fast + " = 0; }")
            self.emit("    }")
        else:
            self.emit("    " + stop + " = " + cur + ";")
            self.emit("    " + cur + " = 0;")
        if len(srcs) >= 3:
            self.emit("    if (" + fast + ") {")
            self.emit("        " + step + " = PyLong_AsLongLong(" + srcs[2] + ");")
            self.emit("        if (" + step + " == -1 && PyErr_Occurred()) { PyErr_Clear(); " + fast + " = 0; }")
            self.emit("    }")
        else:
            self.emit("    " + step + " = 1;")
        self.emit("}")
        self.emit("if (!" + fast + ") {")
        self.emit("    " + it + " = PyObject_GetIter(" + rng + ");")
        self.emit("    if (" + it + " == NULL) goto crft_error;")
        self.emit("}")

        self.emit("while (1) {")
        self.emit("    if (" + fast + ") {")
        self.emit("        if (" + step + " > 0 ? " + cur + " >= " + stop + " : " + cur + " <= " + stop + ") break;")
        # **本轮的计数值** ✅ —— 先存一份 ✅ 再自增 ✅（不装箱路径要用它 ✅）
        ival = self.new_int64_helper()
        self.emit("        " + ival + " = " + cur + ";")
        self.emit("        " + item + " = PyLong_FromLongLong(" + ival + ");")
        self.emit("        if (" + item + " == NULL) goto crft_error;")
        self.emit("        " + cur + " += " + step + ";")
        self.emit("    } else {")
        self.emit("        " + item + " = PyIter_Next(" + it + ");")
        self.emit("        if (" + item + " == NULL) { if (PyErr_Occurred()) goto crft_error; break; }")
        self.emit("    }")
        self.emit_assign(node.kids[0], item)
        target = node.kids[0]
        if target.kind == "name" and self.is_int_name(target):
            # **循环变量也走 tag** ✅ —— 快路径直接拿 C 值 ✅（省掉每轮一次装箱 ✅）；
            # 慢路径把对象解回 int64 ✅（解不出来就标成装箱 ✅）。
            nm = target.get("id")
            iv, ib = self.int_iv(nm), self.int_ib(nm)
            self.emit("    if (" + fast + ") { " + iv + " = " + ival + "; " + ib + " = 1; }")
            self.emit("    else { " + iv + " = PyLong_AsLongLong(" + self.local_var(nm) + "); "
                      + ib + " = !(" + iv + " == -1 && PyErr_Occurred()); if (!" + ib + ") PyErr_Clear(); }")
        for stmt in node.get("body", []):
            self.emit_stmt(stmt)
        self.emit("    ")
        self.end_loop_body()
        self.emit("}")
        self.emit("Py_XDECREF(" + it + ");")
        self.emit(it + " = NULL;")
        self.emit("Py_DECREF(" + rng + ");")
        self.emit(rng + " = NULL;")
        self.end_loop(broke_var, node.get("orelse", []))

    def begin_loop(self):
        """开一个循环 ✅ —— 记录**栈深度** ✅ 与 **break 标志** ✅。

        - 深度 ✅：break / continue 时要退掉循环里压的 with 帧 ✅；
        - break 标志 ✅：Python 的 `for ... else` ✅ 只在**没有 break** 时跑 else ✅ ✅。
        """
        idx = self.loop_index
        self.loop_index += 1
        depth_var = "crft_ldepth_" + str(idx)
        broke_var = "crft_lbroke_" + str(idx)
        self.emit("{")
        for _name in (depth_var, broke_var):
            if _name not in self.int_helpers:
                self.int_helpers.append(_name)  # 声明提到函数顶部，handler 体也看得见
        self.emit("    " + depth_var + " = crft_try_n;")
        self.emit("    " + broke_var + " = 0;")
        self.loop_stack.append({
            "depth": depth_var,
            "broke": broke_var,
            "tmp": self.tmp_index,
            "helpers": len(self.helper_names),
            # **循环开始时已有的 finally 块数** ✅（break/continue 只跑"循环体内"的 ✅）
            "finally": len(self.finally_blocks),
            # **循环体内有没有压过帧**（try / with / finally）—— 没有就不用发退栈代码
            "frames": (self.try_label_index, len(self.with_blocks), len(self.finally_all)),
            "body_start": self.tmp_index,
            # **本循环的跳转标签** ✅ —— break/continue 一律用 goto ✅（handler 体在函数级 ✅ 不能写 C 的 continue）
            "label": "crft_lp_" + str(idx),
        })
        return depth_var, broke_var

    def emit_tmp_cleanup(self, mark: int, indent: str = "    ") -> None:
        """释放**循环体/推导式内**产生的临时变量 ✅（每次迭代都要放 ✅）。

        不这么做 ✅：临时变量是**函数级复用**的 C 变量 ✅ ——
        每轮直接覆盖 ✅ -> **每轮泄漏一个引用** ✅（实测：长循环内存线性增长 ✅ + 分配器压力 ✅）。
        """
        for name in self.tmp_names[mark:]:
            self.emit(indent + "Py_XDECREF(" + name + ");")
            self.emit(indent + name + " = NULL;")

    def emit_helper_cleanup(self, mark: int, indent: str = "    ") -> None:
        """释放**循环体内**产生的辅助变量 ✅（with 的管理器等 ✅）。

        for 的迭代器在进入循环**之前**创建 ✅ -> 不在范围内 ✅（不能每轮释放 ✅）。
        """
        for name in self.helper_names[mark:]:
            self.emit(indent + "Py_XDECREF(" + name + ");")
            self.emit(indent + name + " = NULL;")

    def end_loop_body(self) -> None:
        """**循环体末尾** ✅：放掉本轮临时变量 ✅（每次迭代都跑 ✅）。"""
        if not self.loop_stack:
            return
        frame = self.loop_stack[-1]
        self.emit(str(frame.get("label", "crft_lp_x")) + "_cont: ;")
        self.emit_tmp_cleanup(frame["tmp"], "    ")
        self.emit_helper_cleanup(frame["helpers"], "    ")

    def end_loop(self, broke_var, orelse) -> None:
        """收尾循环 ✅ —— else 分支只在**没有 break** 时执行 ✅（CPython 语义 ✅）。"""
        self.emit(str(self.loop_stack[-1].get("label", "crft_lp_x")) + "_brk: ;")
        self.loop_stack.pop()
        if orelse:
            self.emit("    if (!" + broke_var + ") {")
            for stmt in orelse:
                self.emit_stmt(stmt)
            self.emit("    }")
        self.emit("}")

    def _maybe_unwind(self, frame) -> None:
        """循环体的 break/continue 要不要退栈 —— **静态就能回答**。

        循环体里没压过帧（没有 try / with / finally），`crft_try_n` 必然等于进入循环时的深度，
        那段 `while (crft_try_n > depth)` 只是一次白判 + 8 行 C。
        """
        if frame.get("frames") == (self.try_label_index, len(self.with_blocks), len(self.finally_all)):
            return
        self.emit_unwind_to(frame["depth"])

    @property
    def needs_unwind(self) -> bool:
        """这个函数有没有可能压过帧（没有就**不需要**函数级退栈段）。"""
        return bool(self.try_label_index or self.with_blocks or self.finally_all)

    def emit_unwind_to(self, depth_var: str) -> None:
        """退栈到指定深度 ✅（break / continue ✅ —— 只跑 with 的 __exit__ ✅ 不跑 handler ✅）。"""
        self.emit("while (crft_try_n > " + depth_var + ") {")
        self.emit("    int crft_ui = crft_try_n - 1;")
        self.emit("    int crft_uk = crft_try_idx[crft_ui];")
        self.emit("    crft_try_n--;")
        self.emit("    if (crft_uk >= " + str(WITH_FRAME_BASE) + ") {")
        # **crft_with_mgr 是借用引用** ✅（所有权在 mgr 临时变量 ✅ -> 出口统一 DECREF ✅）
        self.emit("        if (crft_with_mgr[crft_ui] != NULL) {")
        self.emit("            PyObject *crft_ur = PyObject_CallMethod(crft_with_mgr[crft_ui], \"__exit__\", \"OOO\", Py_None, Py_None, Py_None);")
        self.emit("            if (crft_ur == NULL) { result = NULL; goto crft_error; }")
        self.emit("            Py_DECREF(crft_ur);")
        self.emit("        }")
        self.emit("    }")
        self.emit("}")

    def emit_unwind_code(self) -> list:
        """**退栈段** ✅（return ✅ —— 把所有 with 帧的 __exit__ 跑完 ✅）。"""
        return [
            "    while (crft_try_n > 0) {",
            "        int crft_ui = crft_try_n - 1;",
            "        int crft_uk = crft_try_idx[crft_ui];",
            "        crft_try_n--;",
            "        if (crft_uk >= " + str(WITH_FRAME_BASE) + ") {",
            "            if (crft_with_mgr[crft_ui] != NULL) {",
            "                PyObject *crft_ur = PyObject_CallMethod(crft_with_mgr[crft_ui], \"__exit__\", \"OOO\", Py_None, Py_None, Py_None);",
            "                if (crft_ur == NULL) { result = NULL; goto crft_error; }",
            "                Py_DECREF(crft_ur);",
            "            }",
            "        }",
            "    }",
        ]

    # ---------- with ✅ ----------
    def emit_with(self, node) -> None:
        """with 语句 ✅ —— 走**帧栈** ✅（与 try 共用一套栈 ✅）。

        机制 ✅：
        - 进入 ✅：求值上下文 → 调 `__enter__` ✅ → 绑定目标 ✅；
        - 压帧 ✅：帧类型 = with ✅（记录管理器对象 ✅）；
        - 正常退出 ✅：调 `__exit__(None, None, None)` ✅（返回值忽略 ✅ —— 与 CPython 一致 ✅）；
        - 异常退出 ✅：错误分派处 ✅ 调 `__exit__(异常三元组)` ✅
          → 返回真 ✅ → **抑制异常** ✅ → 跳到 with 结束 ✅；
          → 返回假 ✅ → **继续向外传播** ✅ ✅。
        """
        kids = list(node.kids)
        if not kids or len(kids) % 2 != 0:
            raise Unsupported("with 结构异常")
        pairs = [(kids[i], kids[i + 1]) for i in range(0, len(kids), 2)]
        self.emit_with_chain(pairs, 0, node.get("body", []))

    def emit_with_chain(self, pairs, index: int, body) -> None:
        """多上下文管理器 ✅ —— 嵌套 ✅（第一个在最外层 ✅ —— 与 CPython 一致 ✅）。"""
        ctx, var = pairs[index]
        mgr = self.new_helper()
        enter = self.new_tmp()
        src = self.emit_expr(ctx)
        self.emit(mgr + " = " + src + ";")
        self.emit(src + " = NULL;")
        self.emit("if (" + mgr + " == NULL) goto crft_error;")
        self.emit(enter + " = PyObject_CallMethod(" + mgr + ", \"__enter__\", NULL);")
        self.emit("if (" + enter + " == NULL) {")
        self.emit("    Py_DECREF(" + mgr + ");")
        self.emit("    " + mgr + " = NULL;")
        self.emit("    goto crft_error;")
        self.emit("}")
        if var is not None:
            self.emit_assign(var, enter)  # 转移所有权 ✅
        else:
            self.emit("Py_DECREF(" + enter + ");")
            self.emit(enter + " = NULL;")
        wid = WITH_FRAME_BASE + len(self.with_blocks)
        self.with_blocks.append(wid)
        self.emit("{")
        self.emit("    if (crft_try_n >= " + str(MAX_TRY_DEPTH) + ") {")
        self.emit("        PyErr_SetString(PyExc_RuntimeError, \"crft: try/with nesting too deep\");")
        self.emit("        goto crft_error;")
        self.emit("    }")
        self.emit("    int crft_ti = crft_try_n++;")
        self.emit("    crft_try_idx[crft_ti] = " + str(wid) + ";")
        self.emit("    crft_with_mgr[crft_ti] = " + mgr + ";")
        if index + 1 < len(pairs):
            self.emit_with_chain(pairs, index + 1, body)
        else:
            for stmt in body:
                self.emit_stmt(stmt)
        if getattr(self, "gen_mode", False):
            # **生成器**（第 46 轮）：恢复点会跳过 `int crft_ti = crft_try_n++;` —— 用标签之后声明的索引
            self.emit("    { int crft_wk = crft_try_n - 1;")
            self.emit("      crft_try_n--;")
            self.emit("      crft_with_mgr[crft_wk] = NULL;")
            self.emit("    }")
        else:
            self.emit("    crft_try_n--;")
            self.emit("    crft_with_mgr[crft_ti] = NULL;")
        res = self.new_tmp()
        self.emit("    " + res + " = PyObject_CallMethod(" + mgr + ", \"__exit__\", \"OOO\", Py_None, Py_None, Py_None);")
        self.emit("    if (" + res + " == NULL) {")
        self.emit("        Py_DECREF(" + mgr + ");")
        self.emit("        " + mgr + " = NULL;")
        self.emit("        goto crft_error;")
        self.emit("    }")
        self.emit("    Py_DECREF(" + res + ");")
        self.emit("    Py_DECREF(" + mgr + ");")
        self.emit("    " + mgr + " = NULL;")
        self.emit("}")
        self.emit("crft_with_end_" + str(wid) + ": ;")

    # ---------- 语句 ----------
    def emit_stmt(self, node) -> None:
        kind = node.kind
        # **`yield` 语句**（第 41 轮）：`yield x` 在 Python 语法里是"表达式语句包一层 yield"，
        # 所以要在通用表达式语句之前单独接住，否则会掉进 `emit_expr` 的"yield 不能作表达式"分支。
        if kind == "yield" and getattr(self, "gen_mode", False):
            self.emit_yield(node)
            return
        if kind == "yieldfrom" and getattr(self, "gen_mode", False):
            self.emit_yield_from(node)
            return
        if kind == "return" and getattr(self, "gen_mode", False):
            # `return await x`：先 await 到值，再按"带值返回"处理（第 52 轮）
            if node.kids and getattr(node.kids[0], "kind", "") == "await":
                value_tmp = self.new_tmp()
                self.emit_await(node.kids[0], value_tmp)
                self.emit("Py_XSETREF(gen->retval, " + value_tmp + ");")
                self.emit(value_tmp + " = NULL;")
                self.emit("if (crft_gen_exit() == NULL) goto crft_error;")
                self.emit("PyErr_SetObject(crft_gen_exit(), Py_None);")
                self.emit("goto crft_error;")
                return
            self.emit_generator_return(node)
            return
        # **`await` 语句**（第 52 轮）：`await f()` 单独一句 / `x = await f()` 两种形状
        if getattr(self, "gen_mode", False) and getattr(self, "is_async", False):
            if kind == "expr_stmt" and node.kids and getattr(node.kids[0], "kind", "") == "await":
                scratch = self.new_tmp()
                self.emit_await(node.kids[0], scratch)
                self.emit("Py_CLEAR(" + scratch + ");")
                return
            if kind == "assign" and getattr(node, "get", None) is not None:
                targets = node.get("targets") or []
                value = node.kids[0] if node.kids else None
                if (len(targets) == 1 and targets[0].kind == "name" and value is not None
                        and getattr(value, "kind", "") == "await"):
                    scratch = self.new_tmp()
                    self.emit_await(value, scratch)
                    self.emit_assign(targets[0], scratch)
                    return
        if kind == "expr_stmt" and getattr(self, "gen_mode", False) and node.kids \
                and getattr(node.kids[0], "kind", "") == "yieldfrom":
            self.emit_yield_from(node.kids[0])
            return
        if kind == "expr_stmt" and getattr(self, "gen_mode", False) and node.kids \
                and getattr(node.kids[0], "kind", "") == "yield":
            self.emit_yield(node.kids[0])
            return
        if kind == "exec_stmt":
            # **模块级语句回退** ✅：模块级语句的语义就是“在模块字典里执行” ✅ ——
            # `type X = int` / 模块级 `match` / `async for` 这类直接按源码执行 ✅。
            self.emit("/* 模块级语句（回退）按源码执行 */")
            self.emit("{")
            self.emit("    PyObject *crft_esres = PyRun_String(" + c_string(node.get("source", ""))
                      + ", Py_file_input, crft_globals, crft_globals);")
            self.emit("    if (crft_esres == NULL) goto crft_error;")
            self.emit("    Py_DECREF(crft_esres);")
            self.emit("}")
            return
        if kind == "fallback_def":
            # **顶层 def 在源码位置安装** ✅：模块体里可以调用它 ✅（以前回退函数在模块体之后才
            # exec ✅ -> 模块级 `VALUES = list(gen())` 报 NameError ✅ 实测）。
            # 源码片段 = 原 `def`（含装饰器）✅ -> `__globals__` 就是模块字典 ✅（与源码语义一致 ✅）。
            self.emit("/* 顶层 def（回退）在源码位置安装 */")
            self.emit("{")
            self.emit("    PyObject *crft_fbcode = Py_CompileString(" + c_string(node.get("source", ""))
                      + ", " + c_string(node.get("filename", "<crft>")) + ", Py_file_input);")
            self.emit("    if (crft_fbcode == NULL) goto crft_error;")
            self.emit("    PyObject *crft_fbres = PyEval_EvalCode(crft_fbcode, crft_globals, crft_globals);")
            self.emit("    Py_DECREF(crft_fbcode);")
            self.emit("    if (crft_fbres == NULL) goto crft_error;")
            self.emit("    Py_DECREF(crft_fbres);")
            self.emit("}")
            return
        if kind == "expr_stmt":
            t = self.emit_expr(node.kids[0])
            self.emit("Py_XDECREF(" + t + ");")
            self.emit(t + " = NULL;")
            return
        if kind == "assign":
            targets = node.get("targets", [])
            # **`s = s + t`（自拼接）** ✅ -> **原地追加** ✅（#165 ✅）
            # 对应 CPython 的 `BINARY_OP_INPLACE_ADD_UNICODE`：引用计数为 1 时**不复制** ✅。
            # `PyUnicode_Append` 对**非 unicode** 会自动退回 `PyNumber_Add` ✅，语义一致 ✅。
            value_node = node.kids[0]
            if (
                len(targets) == 1
                and targets[0].kind == "name"
                and value_node.kind == "binop"
                and value_node.get("op") == "+"
                and value_node.kids[0].kind == "name"
                and value_node.kids[0].get("id") == targets[0].get("id")
                and targets[0].get("id") in self.scope.locals_
                and self.is_str_name(targets[0])
                and targets[0].get("id") not in self.int_safe
                and targets[0].get("id") not in self.cells_only
                and self.comp_var(targets[0].get("id")) is None
            ):
                name = targets[0].get("id")
                var = self.local_var(name)
                rhs = self.emit_expr(value_node.kids[1])
                # **未绑定要报 UnboundLocalError**（以前这里悄悄把 rhs 当成结果 —— 值错了）：
                # 类型事实是"每次赋值产出 str"，不等于"执行到这里一定赋过值"
                # （`if flag: s = "a"` 之后 `s = s + t` 在 flag 为假时必须抛异常）。
                self.emit("if (" + var + " == NULL) {")
                self.emit("    PyErr_Format(PyExc_UnboundLocalError, \"cannot access local variable '%s' where it is not associated with a value\", " + c_string(name) + ");")
                self.emit("    goto crft_error;")
                self.emit("}")
                self.emit("{")
                # **`PyUnicode_Append` 在新版 CPython 里是 `void`** ✅（3.14 ✅）——
                # 不能接返回值 ✅（实测：`error C2186: 操作数不能具有类型 void` ✅），改成查 `PyErr_Occurred` ✅。
                self.emit("    PyUnicode_Append(&" + var + ", " + rhs + ");")
                self.emit("    if (PyErr_Occurred()) { Py_DECREF(" + rhs + "); goto crft_error; }")
                self.emit("    Py_DECREF(" + rhs + ");")
                self.emit("    " + rhs + " = NULL;")
                self.emit("}")
                if name in self.cell_names and self.cells_var:
                    self.emit("if (PyDict_SetItemString(" + self.cells_var + ", " + c_string(name) + ", " + var + ") < 0) goto crft_error;")
                return
            if (len(targets) == 1 and targets[0].kind == "name"
                    and targets[0].get("id") in self.int_safe):
                self.emit_int_assign(targets[0].get("id"), node.kids[0])
                return
            value = self.emit_expr(node.kids[0])
            self.track_local_type(node)
            if len(targets) == 1:
                self.emit_assign(targets[0], value)
                return
            # **链式赋值**（`a = b = v` ✅ #435 实测访问违例 ✅）：
            # `emit_assign` 会**接管** value 的所有权并把它置 NULL ✅ ——
            # 直接循环赋值时第二个目标拿到的是 NULL ✅ -> 后面按装箱读就崩 ✅。
            # 这里给每个目标各 INCREF 一次 ✅，最后再放掉 value 自己那一份 ✅。
            for target in targets:
                # **每个目标拿自己的一份引用**：`emit_assign` 会吃掉传入的变量 ✅
                self.emit("Py_INCREF(" + value + ");")
                part = self.new_tmp()
                self.emit(part + " = " + value + ";")
                self.emit_assign(target, part)
            self.emit("Py_DECREF(" + value + ");")
            self.emit(value + " = NULL;")
            return
        if kind == "augassign":
            target = node.get("target")
            rhs = self.emit_expr(node.kids[0])
            fn = AUG_FUNCS.get(node.get("op"))
            if fn is None:
                raise Unsupported("复合赋值：" + str(node.get("op")))
            if target.kind == "name" and target.get("id") in self.scope.locals_:
                _aname = target.get("id")
                var = self.local_var(_aname)
                # **整数优化变量不能直接读对象槽**（#431 根因 ✅）：
                # `count += 1` 以前直接 `PyNumber_InPlaceAdd(v_count, ...)` ✅，
                # 而 `v_count` 在"只住 C 值"时是 **NULL** ✅ -> 访问违例 ✅（实测 ✅）。
                # 这里先**物化**成对象 ✅（与读路径同一口径 ✅），算完再写回对象槽并清 tag ✅。
                if _aname in self.int_safe:
                    _iv = self.int_iv(_aname)
                    _ib = self.int_ib(_aname)
                    # **C 值路径**（第 24 轮）：`x += 1` 以前只能"物化 + PyNumber_InPlace*"，
                    # 每轮多一次装箱。这里把 `x op rhs` 当成普通整数表达式算一遍：
                    # tag 都在时直接算 C 值（含溢出/除零守卫），否则走下面那条物化路径。
                    # 复用 `emit_int_value` 是**故意**的 —— 溢出检查、负数地板除法、除零回退
                    # 全在它里面，不重复实现一遍。
                    _fast = None
                    if node.get("op") in ("+", "-", "*", "//", "%") and self.comp_var(_aname) is None:
                        _saved = self.lines
                        self.lines = []
                        _synth = ir.node("binop", ir.node("name", id=_aname, ctx="load"), node.kids[0], op=node.get("op"))
                        _fast = self.emit_int_value(_synth)
                        _fast_lines = self.lines
                        self.lines = _saved
                    _cur = self.new_tmp()
                    _body = self.lines
                    self.lines = []
                    self.emit("if (" + _ib + ") { " + _cur + " = PyLong_FromLongLong(" + _iv + "); if (" + _cur + " == NULL) goto crft_error; }")
                    # **`else` 也要查 NULL**（#451 ✅）：`value += 1` 里 `value` 从没赋过值 ✅ ->
                    # 对象槽是 NULL ✅ -> `Py_INCREF(NULL)` 访问违例 ✅。CPython 这里是 `UnboundLocalError` ✅。
                    self.emit("else { if (" + var + " == NULL) {")
                    self.emit("    PyErr_Format(PyExc_UnboundLocalError, \"cannot access local variable '%s' where it is not associated with a value\", " + c_string(_aname) + ");")
                    self.emit("    goto crft_error;")
                    self.emit("} " + _cur + " = " + var + "; Py_INCREF(" + _cur + "); }")
                    tmp = self.new_tmp()
                    if fn == "PyNumber_InPlacePower":
                        # **`**=` 是三参 API**（#433 ✅）：`PyNumber_InPlacePower(base, exp, mod)` ✅
                        # —— 以前按两个参数生成 ✅ -> C2198 编译失败 ✅（实测 ✅）✅。
                        self.emit(tmp + " = " + fn + "(" + _cur + ", " + rhs + ", Py_None);")
                    else:
                        self.emit(tmp + " = " + fn + "(" + _cur + ", " + rhs + ");")
                    self.emit("if (" + tmp + " == NULL) goto crft_error;")
                    self.emit("Py_XDECREF(" + _cur + ");")
                    self.emit(_cur + " = NULL;")
                    self.emit("Py_XDECREF(" + rhs + ");")
                    self.emit(rhs + " = NULL;")
                    self.emit("Py_XSETREF(" + var + ", " + tmp + ");")
                    self.emit(tmp + " = NULL;")
                    self.emit(_ib + " = 0; /* 之后按装箱读 */")
                    _boxed_lines = self.lines
                    self.lines = _body
                    if _fast is not None:
                        # 快路径走 `goto` 跳出，**不**把物化路径缩进成 else 块 ——
                        # 缩进会破坏临时量复用的簿记（它按行首形态找"已置 NULL"的槽位）。
                        for _line in _fast_lines:
                            self.emit(_line)
                        _done = "crft_aug_" + str(self.label_index)
                        self.label_index += 1
                        self.emit("if (" + _fast[0] + ") {")
                        self.emit("    " + _iv + " = " + _fast[1] + ";")
                        self.emit("    " + _ib + " = 1;")
                        self.emit("    Py_CLEAR(" + var + ");")
                        self.emit("    goto " + _done + ";")
                        self.emit("}")
                    for _line in _boxed_lines:
                        self.emit(_line)
                    if _fast is not None:
                        self.emit(_done + ": ;")
                    return
                # **`s += t`（确定是 str）-> 原地追加**：与 `s = s + t` 同一套语义
                # （str 没有 `__iadd__`，`+=` 就是 `+`），省掉一次整串复制。
                if node.get("op") == "+" and _aname not in self.cell_names and self.is_str_name(target):
                    self.emit("if (" + var + " == NULL) {")
                    self.emit("    PyErr_Format(PyExc_UnboundLocalError, \"cannot access local variable '%s' where it is not associated with a value\", " + c_string(_aname) + ");")
                    self.emit("    goto crft_error;")
                    self.emit("}")
                    self.emit("PyUnicode_Append(&" + var + ", " + rhs + ");")
                    self.emit("if (PyErr_Occurred()) { Py_DECREF(" + rhs + "); goto crft_error; }")
                    self.emit("Py_DECREF(" + rhs + ");")
                    self.emit(rhs + " = NULL;")
                    return
                # **结果必须是和** ✅（旧口径把 RHS 赋给了目标 ✅ —— 值错了 ✅）
                # **结果必须是和 ✅**（旧口径把 RHS 赋给了目标 ✅ —— 值错了 ✅）
                # PyNumber_InPlaceAdd 可能**原地返回同一个对象** ✅（list ✅）
                # → 用 Py_XSETREF ✅（先 DECREF 旧值 ✅ 再接管新引用 ✅）
                tmp = self.new_tmp()
                # **装箱局部也要查"未绑定"**（#454 ✅）：`count += 1` 里 `count` 从没赋过值 ✅ ->
                # `PyNumber_InPlaceAdd(NULL, ...)` 访问违例 ✅。CPython 这里是 `UnboundLocalError` ✅。
                if _aname in self.deleted_locals or self.maybe_unbound is None or _aname in self.maybe_unbound:
                    self.emit("if (" + var + " == NULL) {")
                    self.emit("    PyErr_Format(PyExc_UnboundLocalError, \"cannot access local variable '%s' where it is not associated with a value\", " + c_string(_aname) + ");")
                    self.emit("    goto crft_error;")
                    self.emit("}")
                if fn == "PyNumber_InPlacePower":
                    # **`**=` 是三参 API**（#433）：PyNumber_InPlacePower(base, exp, mod)
                    self.emit(tmp + " = " + fn + "(" + var + ", " + rhs + ", Py_None);")
                else:
                    self.emit(tmp + " = " + fn + "(" + var + ", " + rhs + ");")
                self.emit("if (" + tmp + " == NULL) goto crft_error;")
                self.emit("Py_XDECREF(" + rhs + ");")
                self.emit(rhs + " = NULL;")
                self.emit("Py_XSETREF(" + var + ", " + tmp + ");")
                self.emit(tmp + " = NULL;")
            else:
                # **非局部目标** ✅（`obj.attr += x` / `d[k] += v` ✅）：
                # 直接展开成「读 + 算 + 写」✅ —— 与 Python 语义一致 ✅（读/写各一次 ✅）。
                fn = AUG_FUNCS.get(node.get("op"))
                if fn is None:
                    raise Unsupported("复合赋值：未知运算符")
                current = self.emit_expr(target)
                other = self.new_tmp()
                if fn == "PyNumber_InPlacePower":
                    # **`**=` 是三参 API**（#433）：PyNumber_InPlacePower(base, exp, mod)
                    self.emit(other + " = " + fn + "(" + current + ", " + rhs + ", Py_None);")
                else:
                    self.emit(other + " = " + fn + "(" + current + ", " + rhs + ");")
                self.emit("if (" + other + " == NULL) goto crft_error;")
                self.emit_assign(target, other)
                return
            return
        if kind == "return":
            if node.kids:
                t = self.emit_expr(node.kids[0])
                self.emit("result = " + t + ";")
                self.emit(t + " = NULL;")
            else:
                self.emit("result = Py_NewRef(Py_None);")
            # **return 先跑 finally** ✅ 再退栈（里面的 with 必须跑 __exit__ ✅ ✅）
            self.emit_finally_runaways()
            self.emit("goto crft_unwind;")
            return
        if kind == "if":
            # **条件上下文**：比较/短路/常量不必物化成 bool 对象
            cond = self.emit_condition(node.kids[0])
            orelse = node.get("orelse") or []
            self.emit("if (" + cond + ") {")
            for stmt in node.get("body", []):
                self.emit_stmt(stmt)
            if orelse:
                self.emit("} else {")
                for stmt in orelse:
                    self.emit_stmt(stmt)
            # **没有 else 就不发空块**（每个 if 省 2 行 C，且不产生空作用域）
            self.emit("}")
            return
        if kind == "while":
            depth_var, broke_var = self.begin_loop()
            self.emit("while (1) {")
            test_node = node.kids[0] if node.kids else None
            # **常量真值条件不需要每轮再判一次**（`while True:`）—— 求值它只是
            # 一次池引用 + INCREF/DECREF；判真值也是白判。
            # 常量**假**条件不能这样省（可能是模块体里没经过 optimize 的 `while 0:`）。
            always = (test_node is not None and test_node.kind == "const"
                      and bool(test_node.get("value")))
            if not always:
                cond = self.emit_condition(test_node)
                self.emit("    if (!(" + cond + ")) break;")
            for stmt in node.get("body", []):
                self.emit_stmt(stmt)
            self.emit("    ")
            self.end_loop_body()
            self.emit("}")
            self.end_loop(broke_var, node.get("orelse", []))
            return
        if kind == "asyncfor":
            self.emit_async_for(node)
            return
        if kind == "for":
            # **迭代器在进入循环前建好** ✅ —— 这样"循环体内"的辅助变量集合是干净的 ✅
            # （每轮结束要释放体内辅助变量 ✅；迭代器本身不能释放 ✅）
            # **生成器里禁用循环快路径**（第 43 轮）：`range` / `enumerate` / `dict.items` 的快路径会
            # 复制循环体、或用 `for (long long ...)` 的 C 循环 —— 而 resume 是 `goto` 到循环体里的标签，
            # 跳进 C 的 `for` 会绕过循环变量初始化（实测：崩溃）。通用迭代器路径是 `while (1)` +
            # `PyIter_Next`，resume 落在体内后自然回到循环头 ✅。
            _gen_mode = getattr(self, "gen_mode", False)
            rng_args = None if _gen_mode else self._range_args(node.kids[1])
            if rng_args is not None:
                self.emit_range_loop(node, rng_args)
                return
            enum_args = None if _gen_mode else self._enumerate_args(node.kids[1])
            if enum_args is not None and self.emit_enumerate_loop(node, enum_args):
                return
            if not _gen_mode and self.emit_dict_items_loop(node):
                return
            iter_expr = self.emit_expr(node.kids[1])
            it = self.new_helper()
            depth_var, broke_var = self.begin_loop()
            self.emit(it + " = PyObject_GetIter(" + iter_expr + ");")
            self.emit("if (" + it + " == NULL) goto crft_error;")
            self.emit("while (1) {")
            item = self.new_tmp()
            self.emit("    " + item + " = PyIter_Next(" + it + ");")
            self.emit("    if (" + item + " == NULL) {")
            self.emit("        if (PyErr_Occurred()) goto crft_error;")
            self.emit("        break;")
            self.emit("    }")
            self.emit_assign(node.kids[0], item)
            for stmt in node.get("body", []):
                self.emit_stmt(stmt)
            self.emit("    ")
            self.end_loop_body()
            self.emit("}")
            self.emit("Py_DECREF(" + it + ");")
            self.emit(it + " = NULL;")
            self.end_loop(broke_var, node.get("orelse", []))
            return
        if kind == "break":
            if not self.loop_stack:
                raise Unsupported("break 不在循环里")
            frame = self.loop_stack[-1]
            self.emit(frame["broke"] + " = 1;")
            # **循环体内的 finally 先跑** ✅（Python 语义 ✅）
            self.emit_finally_runaways(frame["finally"])
            self._maybe_unwind(frame)
            # **跳之前也要放** ✅（否则这条路径上的引用会留到函数出口 ✅）
            self.emit_tmp_cleanup(frame["tmp"])
            self.emit_helper_cleanup(frame["helpers"])
            # **用 goto** ✅ —— handler 体是函数级生成的 ✅，C 的 `break` 在那里非法 ✅
            self.emit("goto " + frame["label"] + "_brk;")
            return
        if kind == "continue":
            if not self.loop_stack:
                raise Unsupported("continue 不在循环里")
            frame = self.loop_stack[-1]
            self.emit_finally_runaways(frame["finally"])
            self._maybe_unwind(frame)
            self.emit_tmp_cleanup(frame["tmp"])
            self.emit_helper_cleanup(frame["helpers"])
            self.emit("goto " + frame["label"] + "_cont;")
            return
        if kind == "pass" or kind == "noop":
            return
        if kind == "match":
            self.emit_match(node)
            return
        if kind == "delete":
            # **`del name`** ✅ —— 只支持**模块全局** ✅（局部删除要 UnboundLocal 语义 ✅ —— 暂不支持 ✅）
            for name in node.get("names", []):
                if name in self.scope.locals_:
                    # **`del 局部变量`** ✅ —— 清空 + 之后读到就 UnboundLocalError ✅
                    var = self.local_var(name)
                    self.emit("Py_CLEAR(" + var + ");")
                    continue
                self.emit("if (PyDict_DelItemString(crft_globals, " + c_string(name) + ") < 0) goto crft_error;")
            # **`del obj.attr`** ✅ / **`del d[k]`** ✅
            for target in node.get("targets", []):
                if target.kind == "attr":
                    obj = self.emit_expr(target.kids[0])
                    self.emit_attr_name(target)
                    self.emit("if (PyObject_DelAttr(" + obj + ", " + self.attr_ref(target) + ") < 0) goto crft_error;")
                elif target.kind == "subscript":
                    obj = self.emit_expr(target.kids[0])
                    key = self.emit_expr(target.kids[1])
                    self.emit("if (PyObject_DelItem(" + obj + ", " + key + ") < 0) goto crft_error;")
                else:
                    raise Unsupported("del 目标：" + target.kind)
            return
        if kind == "classdef":
            factory = (self.class_factories or {}).get(node.get("key"))
            if factory:
                # **类工厂** ✅ —— 带实参调用 ✅ -> 方法拿到**真闭包** ✅
                fn = self.new_tmp()
                self.emit(fn + " = PyDict_GetItemString(crft_helper_ns, " + c_string(factory["name"]) + ");")
                self.emit("if (" + fn + " == NULL) { PyErr_SetString(PyExc_NameError, \"crft: class factory missing\"); goto crft_error; }")
                fn_copy = self.new_tmp()
                self.emit(fn_copy + " = Py_NewRef(" + fn + ");")
                # **借用的引用不能留在临时变量里** ✅ —— 出口清理会 DECREF 它 ✅ -> 过度释放 ✅
                self.emit(fn + " = NULL;")
                args = self.new_tmp()
                if factory.get("cells"):
                    # **晚绑定** ✅ —— 只传 cell 字典 ✅（方法调用时才取值 ✅）
                    if not self.cells_var:
                        self.emit("{ PyErr_SetString(PyExc_NameError, \"crft: 类工厂缺 cell 字典\"); goto crft_error; }")
                        return
                    self.emit(args + " = PyTuple_Pack(1, " + self.cells_var + ");")
                    self.emit("if (" + args + " == NULL) { Py_DECREF(" + fn_copy + "); goto crft_error; }")
                    result_tmp = self.new_tmp()
                    self.emit(result_tmp + " = PyObject_Call(" + fn_copy + ", " + args + ", NULL);")
                    self.emit("Py_DECREF(" + args + ");")
                    self.emit(args + " = NULL;")
                    self.emit("Py_DECREF(" + fn_copy + ");")
                    self.emit(fn_copy + " = NULL;")
                    self.emit("if (" + result_tmp + " == NULL) goto crft_error;")
                    _cls_name = factory["class_name"]
                    var = self.local_var(_cls_name)
                    self.emit("Py_XDECREF(" + var + ");")
                    self.emit(var + " = " + result_tmp + ";")
                    self.emit(result_tmp + " = NULL;")
                    # **类名自己也要进 cell 字典**（#154 差分 fuzz 逮到）：工厂的晚绑定路径
                    # 会在**调用时**读 `_crft_cells["Local"]`（方法里写 `Local.tag`）—— 没人写就 KeyError。
                    if _cls_name in self.cell_names and self.cells_var:
                        self.emit("if (PyDict_SetItemString(" + self.cells_var + ", " + c_string(_cls_name) + ", " + var + ") < 0) goto crft_error;")
                    return
                self.emit(args + " = PyTuple_New(" + str(len(factory["captured"])) + ");")
                self.emit("if (" + args + " == NULL) { Py_DECREF(" + fn_copy + "); goto crft_error; }")
                for index, cap in enumerate(factory["captured"]):
                    value = self.local_var(cap)
                    self.emit("Py_XINCREF(" + value + ");")
                    self.emit("PyTuple_SET_ITEM(" + args + ", " + str(index) + ", " + value + ");")
                result_tmp = self.new_tmp()
                self.emit(result_tmp + " = PyObject_Call(" + fn_copy + ", " + args + ", NULL);")
                # **手工 DECREF 之后必须置 NULL** ✅ —— 否则函数出口的清理会**再 DECREF 一次** ✅
                # （实测：模块析构时访问违例 ✅ —— 双重释放 ✅）
                self.emit("Py_DECREF(" + args + ");")
                self.emit(args + " = NULL;")
                self.emit("Py_DECREF(" + fn_copy + ");")
                self.emit(fn_copy + " = NULL;")
                self.emit("if (" + result_tmp + " == NULL) goto crft_error;")
                _cls_name = factory["class_name"]
                var = self.local_var(_cls_name)
                self.emit("Py_XDECREF(" + var + ");")
                self.emit(var + " = " + result_tmp + ";")
                self.emit(result_tmp + " = NULL;")
                return
            # **就地 exec 的类** ✅（模块体控制流里 / 函数体里 ✅）——
            # exec 到模块字典会绑定**全局** ✅ -> 在函数里必须再搬进**局部**并删掉全局 ✅（语义一致 ✅）
            source_text = (self.inline_class_sources or {}).get(node.get("key"))
            if not source_text:
                raise Unsupported("类定义（就地 exec，取不到源码）")
            self.emit("if (PyRun_String(" + c_string(source_text) + ", Py_file_input, crft_globals, crft_globals) == NULL) goto crft_error;")
            cls_name = node.get("name")
            if self.func_name != "<module>" and cls_name in self.scope.locals_:
                tmp = self.new_tmp()
                self.emit(tmp + " = PyDict_GetItemString(crft_globals, " + c_string(cls_name) + ");")
                self.emit("if (" + tmp + " == NULL) { PyErr_SetString(PyExc_NameError, \"crft: class exec missing\"); goto crft_error; }")
                self.emit("Py_INCREF(" + tmp + ");")
                self.emit("if (PyDict_DelItemString(crft_globals, " + c_string(cls_name) + ") < 0) { Py_DECREF(" + tmp + "); goto crft_error; }")
                var = self.local_var(cls_name)
                self.emit("Py_XDECREF(" + var + ");")
                self.emit(var + " = " + tmp + ";")
                self.emit(tmp + " = NULL;")
            return
        if kind == "funcdef":
            # **模块级控制流里的 def** ✅ —— 原生函数在 helper ns 里 ✅，
            # 这里把**公开名**绑到模块字典 ✅（条件分支要不要执行由 C 结构决定 ✅）。
            mdef = (self.mdef_names or {}).get(node.get("key"))
            if mdef:
                tmp = self.new_tmp()
                self.emit(tmp + " = PyDict_GetItemString(crft_helper_ns, " + c_string(mdef["name"]) + ");")
                self.emit("if (" + tmp + " == NULL) { PyErr_SetString(PyExc_NameError, \"crft: module def missing\"); goto crft_error; }")
                self.emit("if (PyDict_SetItemString(crft_globals, " + c_string(mdef["public"]) + ", " + tmp + ") < 0) goto crft_error;")
                return
            # **函数体里的嵌套 def** ✅（模块级/类方法的 def 不进这里 ✅）
            self.emit_inner_def(node)
            return
        if kind == "raise":
            # **裸 `raise`（重抛当前异常）** ✅ —— 用每函数一个"当前异常"变量 ✅
            if not node.kids or node.kids[0] is None:
                self.needs_cur_exc = True
                self.emit("if (crft_cur_exc == NULL) {")
                self.emit("    PyErr_SetString(PyExc_RuntimeError, \"No active exception to reraise\");")
                self.emit("    goto crft_error;")
                self.emit("}")
                self.emit("PyErr_SetRaisedException(Py_NewRef(crft_cur_exc));")
                self.emit("goto crft_error;")
                return
            t = self.emit_expr(node.kids[0])
            # **`raise X from Y`** ✅：第二个 kid 是 cause ✅ —— 必须设 `__cause__` ✅（#146 ✅）。
            if len(node.kids) > 1 and node.kids[1] is not None:
                cause = self.emit_expr(node.kids[1])
                self.emit("crft_raise_from(" + t + ", " + cause + ");")
            else:
                self.emit("crft_raise(" + t + ");")
            self.emit("goto crft_error;")
            return
        if kind == "assert":
            cond = self.emit_condition(node.kids[0])
            self.emit("if (!(" + cond + ")) {")
            if len(node.kids) > 1 and node.kids[1] is not None:
                msg = self.emit_expr(node.kids[1])
                # **别把 PyObject* 当 %s 传**（#155 实测：断言消息变成 '\x03'）：
                self.emit("    PyErr_SetObject(PyExc_AssertionError, " + msg + ");")
            else:
                self.emit("    PyErr_SetString(PyExc_AssertionError, \"\");")
            self.emit("    goto crft_error;")
            self.emit("}")
            return
        if kind == "importfrom":
            module_src = node.get("module") or ""
            level = int(node.get("level") or 0)
            if level == 0:
                # **绝对导入** ✅（level=0 ✅ —— 不要加包名前缀 ✅）
                absolute = module_src
            else:
                base = self.package
                for _ in range(level - 1):
                    base = base.rpartition(".")[0]
                absolute = (base + "." + module_src) if module_src else base
            if absolute == "__future__":
                # **`__future__` 里的名字也要绑定** ✅ —— Python 3.14 里
                # `from __future__ import annotations` 会**真的绑定一个 `annotations` 名字** ✅
                # （一个 `_Feature` 对象 ✅）；以前我们直接 return ✅ -> 模块少了这个名字 ✅
                # （实测：探针报 `pip._internal.exceptions 缺少 annotations` ✅）。
                # 编译指令部分对我们没有运行期含义 ✅，但**名字绑定**必须照做 ✅。
                pass
            if not absolute:
                raise Unsupported("相对导入没有包上下文")
            key = self.new_tmp()
            self.emit(key + " = " + const_expr(absolute) + ";")
            self.emit("if (" + key + " == NULL) goto crft_error;")
            mod = self.new_tmp()
            self.emit(mod + " = PyImport_Import(" + key + ");")
            self.emit("if (" + mod + " == NULL) goto crft_error;")
            if node.get("star"):
                # **`from m import *`** ✅
                self.emit("if (crft_import_star(" + mod + ", crft_globals) < 0) goto crft_error;")
                self.emit("Py_DECREF(" + mod + ");")
                self.emit(mod + " = NULL;")
                return
            for name, asname in node.get("names", []):
                bind = asname or name
                val = self.new_tmp()
                self.emit(val + " = PyObject_GetAttrString(" + mod + ", " + c_string(name) + ");")
                self.emit("if (" + val + " == NULL) {")
                # **`from pkg import 子模块`** ✅ —— CPython 的 fromlist 会顺手导入子模块 ✅，
                # 光取属性找不到 ✅（实测：`from pk2 import sub` -> `no attribute 'sub'` ✅）。
                self.emit("    PyErr_Clear();")
                sub_key = self.new_tmp()
                self.emit("    " + sub_key + " = " + const_expr(absolute + "." + name) + ";")
                self.emit("    if (" + sub_key + " != NULL) {")
                self.emit("        " + val + " = PyImport_Import(" + sub_key + ");")
                self.emit("    }")
                self.emit("    if (" + val + " == NULL) {")
                self.emit("        Py_DECREF(" + mod + ");")
                self.emit("        " + mod + " = NULL;")
                self.emit("        goto crft_error;")
                self.emit("    }")
                self.emit("}")
                self.bind_name(bind, val)
            # **子模块也能被找到** ✅（CPython 的 import fromlist 会顺手导入子模块 ✅）
            self.emit("Py_DECREF(" + mod + ");")
            self.emit(mod + " = NULL;")
            return
        if kind == "import":
            # **import 语句** ✅ —— 绑定到模块字典 ✅（= 模块全局 ✅）
            # "import a.b" 不带 asname 时绑定**顶层包** a ✅（与 CPython 一致 ✅）。
            for module_name, asname in node.get("names", []):
                top = module_name.split(".")[0]
                key = self.new_tmp()
                self.emit(key + " = " + const_expr(module_name) + ";")
                self.emit("if (" + key + " == NULL) goto crft_error;")
                mod = self.new_tmp()
                # **PyImport_Import** ✅（收 PyObject* ✅ —— 完整 API ✅）——
                # `PyImport_ImportModule` 收的是 **char*** ✅ → 传 PyObject* 会把指针当字符串 ✅
                # → 导入名变成垃圾 ✅ → "No module named '\x01'" ✅（实测 ✅）。
                # `PyImport_ImportModuleObject` 在 3.14 **没有导出** ✅ → 用 PyImport_Import ✅。
                self.emit(mod + " = PyImport_Import(" + key + ");")
                self.emit("if (" + mod + " == NULL) goto crft_error;")
                if asname:
                    bind_name = asname
                    bind_val = mod
                elif top == module_name:
                    bind_name = module_name
                    bind_val = mod
                else:
                    bind_name = top
                    top_key = self.new_tmp()
                    self.emit(top_key + " = " + const_expr(top) + ";")
                    self.emit("if (" + top_key + " == NULL) goto crft_error;")
                    bind_val = self.new_tmp()
                    self.emit(bind_val + " = PyImport_Import(" + top_key + ");")
                    self.emit("if (" + bind_val + " == NULL) goto crft_error;")
                self.bind_name(bind_name, bind_val)
            return
        if kind == "try":
            self.emit_try(node)
            return
        if kind == "with":
            self.emit_with(node)
            return
        if kind == "yield":
            self.emit_yield(node)
            return
        raise Unsupported("语句：" + kind)

    def emit_yield(self, node) -> None:
        """生成器 `yield`（第 41 轮）：**保存恢复点、返回值、留恢复标签**。

        与 CPython 字节码等价：`gen->state = N; return <值>;` + `crft_rs_N:` 标签。
        返回值是**新引用**（所有权交给调用方 `next()`）；`yield` 后没写值时返回 `None`。
        """
        if not getattr(self, "gen_mode", False):
            raise Unsupported("生成器（`yield` 出现在非生成器路径）")
        value = node.kids[0] if node.kids else None
        if value is None:
            payload = self.new_tmp()
            self.emit(payload + " = Py_NewRef(Py_None);")
        else:
            payload = self.emit_expr(value)
        self.emit_suspend(payload)

    def emit_suspend(self, payload: str) -> None:
        """**挂起**（第 48 轮）：关闭检查 + 保存 try 帧栈 + 记恢复点 + 返回值 + 恢复标签。

        `yield` 与 `yield from` 共用这一段；恢复标签就落在"返回值之后"，
        于是恢复时从标签继续（`for`/`while` 里则会自然回到循环头）。
        """
        # **关闭中又挂起** -> CPython 抛 RuntimeError（不无限挂起）
        self.emit("if (gen->closing) {")
        self.emit("    Py_DECREF(" + payload + ");")
        self.emit("    " + payload + " = NULL;")
        self.emit("    PyErr_SetString(PyExc_RuntimeError, \"generator ignored GeneratorExit\");")
        self.emit("    goto crft_error;")
        self.emit("}")
        slot = len(self.resume_labels) + 1
        label = "crft_rs_" + str(slot)
        self.resume_labels.append(label)
        self.emit("gen->try_n = crft_try_n;")
        self.emit("memcpy(gen->try_idx, crft_try_idx, sizeof(gen->try_idx));")
        self.emit("memcpy(gen->try_types, crft_try_types, sizeof(gen->try_types));")
        self.emit("memcpy(gen->try_nh, crft_try_nh, sizeof(gen->try_nh));")
        self.emit("memcpy(gen->with_mgr, crft_with_mgr, sizeof(gen->with_mgr));")
        self.emit("gen->state = " + str(slot) + ";")
        self.emit("return " + payload + ";")
        self.emit(label + ": ;")

    def emit_await(self, node, result_slot) -> None:
        """`await x`（第 52 轮）：驱动 `x.__await__()` 的迭代器，把它的产出**原样透传**给驱动方。

        与 `yield from` 同构，但用 `PyIter_Send` 而不是 `PyIter_Next` —— 这样子迭代器结束时
        能拿到 `StopIteration.value`（就是 `await` 的值），也支持驱动方 `send(v)` 把值喂回去。
        结果写进 `result_slot`（一个 C 左值表达式）。
        """
        if not getattr(self, "gen_mode", False) or not getattr(self, "is_async", False):
            raise Unsupported("await 只能出现在协程里")
        value = node.kids[0] if node.kids else None
        if value is None:
            raise Unsupported("await 缺少被等待对象")
        src = self.emit_expr(value)
        aw = self.new_tmp()
        self.emit(aw + " = PyObject_CallMethod(" + src + ", \"__await__\", NULL);")
        self.emit("Py_DECREF(" + src + ");")
        self.emit(src + " = NULL;")
        self.emit("if (" + aw + " == NULL) goto crft_error;")
        it = self.new_helper()
        self.emit(it + " = PyObject_GetIter(" + aw + ");")
        self.emit("Py_DECREF(" + aw + ");")
        self.emit(aw + " = NULL;")
        self.emit("if (" + it + " == NULL) goto crft_error;")
        self.emit("gen->deleg = " + it + ";")
        self.emit("while (1) {")
        item = self.new_tmp()
        # **把驱动方送进来的值喂给子迭代器**（首轮是 None）
        self.emit("    int crft_st = PyIter_Send(" + it + ", gen->sendval != NULL ? gen->sendval : Py_None, "
                  + "&" + item + ");")
        self.emit("    Py_CLEAR(gen->sendval);")
        self.emit("    if (crft_st == PYGEN_ERROR) goto crft_error;")
        self.emit("    if (crft_st == PYGEN_RETURN) {")
        self.emit("        " + result_slot + " = Py_NewRef(" + item + " != NULL ? " + item + " : Py_None);")
        self.emit("        Py_XDECREF(" + item + ");")
        self.emit("        " + item + " = NULL;")
        self.emit("        break;")
        self.emit("    }")
        self.emit_suspend(item)
        self.emit("}")
        self.emit("gen->deleg = NULL;")
        self.emit("Py_DECREF(" + it + ");")
        self.emit(it + " = NULL;")

    def emit_await_c(self, src: str, result_slot: str, break_on_stop: bool = False) -> str:
        """驱动 `src.__await__()` 直到结束，值写进 `result_slot`（第 53 轮抽出复用）。

        用 `PyIter_Send`：能区分"子迭代器又产出一步"（透传给驱动方）与"子迭代器结束"（拿到值），
        也能把驱动方 `send(v)` 送进来的值喂回去（`gen->sendval`）。

        `break_on_stop=True`：`StopAsyncIteration` 不当错误，而是把 `result_slot` 置 NULL 并跳出 ——
        `async for` 据此结束循环。
        """
        aw = self.new_tmp()
        self.emit(aw + " = PyObject_CallMethod(" + src + ", \"__await__\", NULL);")
        self.emit("Py_DECREF(" + src + ");")
        self.emit(src + " = NULL;")
        self.emit("if (" + aw + " == NULL) goto crft_error;")
        it = self.new_helper()
        self.emit(it + " = PyObject_GetIter(" + aw + ");")
        self.emit("Py_DECREF(" + aw + ");")
        self.emit(aw + " = NULL;")
        self.emit("if (" + it + " == NULL) goto crft_error;")
        self.emit("gen->deleg = " + it + ";")
        item = self.new_tmp()
        self.emit("while (1) {")
        self.emit("    int crft_st = PyIter_Send(" + it + ", gen->sendval != NULL ? gen->sendval : Py_None, &" + item + ");")
        self.emit("    Py_CLEAR(gen->sendval);")
        self.emit("    if (crft_st == PYGEN_ERROR) {")
        if break_on_stop:
            self.emit("        if (PyErr_ExceptionMatches(PyExc_StopAsyncIteration)) {")
            self.emit("            PyErr_Clear();")
            self.emit("            " + result_slot + " = NULL;")
            self.emit("            break;")
            self.emit("        }")
        self.emit("        goto crft_error;")
        self.emit("    }")
        self.emit("    if (crft_st == PYGEN_RETURN) {")
        self.emit("        " + result_slot + " = " + item + ";")
        self.emit("        " + item + " = NULL;")
        self.emit("        break;")
        self.emit("    }")
        self.emit_suspend(item)
        self.emit("}")
        self.emit("gen->deleg = NULL;")
        self.emit("Py_DECREF(" + it + ");")
        self.emit(it + " = NULL;")
        return result_slot

    def emit_async_for(self, node) -> None:
        """`async for`（第 53 轮）：`aiter = x.__aiter__()`，循环里 `await aiter.__anext__()`。

        两层循环：外层取下一项 + 跑循环体，内层是 `await` 的驱动循环（`emit_await_c` 发的）。
        `StopAsyncIteration` 结束外层循环（其它异常照常往外抛）。
        """
        if not (getattr(self, "gen_mode", False) and getattr(self, "is_async", False)):
            raise Unsupported("async for 只能出现在协程里")
        if node.get("orelse"):
            raise Unsupported("async for 的 else 分支暂不支持")
        src = self.emit_expr(node.kids[1])
        it = self.new_helper()
        self.emit(it + " = PyObject_CallMethod(" + src + ", \"__aiter__\", NULL);")
        self.emit("Py_DECREF(" + src + ");")
        self.emit(src + " = NULL;")
        self.emit("if (" + it + " == NULL) goto crft_error;")
        depth_var, broke_var = self.begin_loop()
        self.emit("while (1) {")
        anext = self.new_tmp()
        self.emit("    " + anext + " = PyObject_CallMethod(" + it + ", \"__anext__\", NULL);")
        self.emit("    if (" + anext + " == NULL) goto crft_error;")
        item = self.new_tmp()
        self.emit_await_c(anext, item, break_on_stop=True)
        self.emit("    if (" + item + " == NULL) break;   /* StopAsyncIteration -> 结束循环 */")
        self.emit_assign(node.kids[0], item)
        for stmt in node.get("body", []):
            self.emit_stmt(stmt)
        self.emit("    ")
        self.end_loop_body()
        self.emit("}")
        self.emit("Py_DECREF(" + it + ");")
        self.emit(it + " = NULL;")
        self.end_loop(broke_var, [])
    def emit_generator_return(self, node) -> None:
        """生成器里的 `return x`（第 49 轮）：等价于 `raise StopIteration(x)`。

        做法：把值存进 `gen->retval`，再抛一个**内部哨兵异常**走正常分派 ——
        这样 `finally` / `with.__exit__` 会真的被执行，最后在 resume 出口把哨兵翻译成"正常结束"，
        由 `_next` 翻成 `StopIteration(value)`。
        """
        value = node.kids[0] if node.kids else None
        if value is None:
            self.emit("Py_CLEAR(gen->retval);")
        else:
            payload = self.emit_expr(value)
            self.emit("Py_XSETREF(gen->retval, " + payload + ");")
            self.emit(payload + " = NULL;")
        self.emit("if (crft_gen_exit() == NULL) goto crft_error;")
        self.emit("PyErr_SetObject(crft_gen_exit(), Py_None);")
        self.emit("goto crft_error;")

    def emit_yield_from(self, node) -> None:
        """`yield from`（第 48 轮）：委托迭代 —— 每个子项**原样透传**给调用方。

        结构就是"迭代器 + `while (1)` + `PyIter_Next`"，挂起点落在循环体内：
        恢复后控制流回到循环头接着取下一项（与 `for` 循环同一套办法）。
        迭代器放在**结构体槽位**里，所以跨 `yield` 存活；`close()` 会顺手关掉它（`finally` 才会跑）。
        """
        if not getattr(self, "gen_mode", False):
            raise Unsupported("`yield from` 只能在生成器里用")
        value = node.kids[0] if node.kids else None
        if value is None:
            raise Unsupported("`yield from` 缺少被委托对象")
        src = self.emit_expr(value)
        it = self.new_helper()
        self.emit(it + " = PyObject_GetIter(" + src + ");")
        self.emit(src + " = NULL;")
        self.emit("if (" + it + " == NULL) goto crft_error;")
        self.emit("gen->deleg = " + it + ";")
        self.emit("while (1) {")
        item = self.new_tmp()
        self.emit("    " + item + " = PyIter_Next(" + it + ");")
        self.emit("    if (" + item + " == NULL) {")
        self.emit("        if (PyErr_Occurred()) goto crft_error;")
        self.emit("        break;")
        self.emit("    }")
        self.emit_suspend(item)
        self.emit("}")
        self.emit("gen->deleg = NULL;")
        self.emit("Py_DECREF(" + it + ");")
        self.emit(it + " = NULL;")

    # ---------- 表达式 ----------
    def emit_fast_builtin(self, node, t) -> bool:
        """内建函数**直译** ✅ —— 绕开通用调用开销 ✅。

        CPython 3.14 的解释器有专门化快路径 ✅；我们走通用 C-API ✅ 会慢 ✅ ——
        把最常见的内建换成直接的 C 调用 ✅ 就能明显改善 ✅ ✅。
        """
        target = node.kids[0]
        if target.kind != "name" or node.get("keywords"):
            return False
        name = target.get("id")
        # **同名局部/参数/闭包/模块绑定 -> 不是内建**（否则静默错值：def f(len, xs): len(xs)）
        if not self.node_is_builtin(target):
            return False
        args = node.kids[1:]
        if name == "len" and len(args) == 1:
            v = self.emit_expr(args[0])
            self.emit(t + " = PyLong_FromSsize_t(PyObject_Length(" + v + "));")
            self.emit("if (PyErr_Occurred()) goto crft_error;")
            return True
        if name in ("str", "repr") and len(args) == 1:
            v = self.emit_expr(args[0])
            fn = "PyObject_Str" if name == "str" else "PyObject_Repr"
            self.emit(t + " = " + fn + "(" + v + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        if name == "int" and len(args) == 1:
            v = self.emit_expr(args[0])
            self.emit(t + " = PyNumber_Long(" + v + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        if name == "float" and len(args) == 1:
            v = self.emit_expr(args[0])
            self.emit(t + " = PyNumber_Float(" + v + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        if name == "sorted" and len(args) == 1:
            # **`sorted(iterable)` 直译** ✅：`PySequence_List` + `PyList_Sort` ✅
            # （与内建一致：返回**新列表** ✅、不改原对象 ✅；只认单个位置参数 ✅）。
            v = self.emit_expr(args[0])
            self.emit(t + " = PySequence_List(" + v + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            self.emit("if (PyList_Sort(" + t + ") < 0) goto crft_error;")
            return True
        if name == "abs" and len(args) == 1:
            v = self.emit_expr(args[0])
            self.emit(t + " = PyNumber_Absolute(" + v + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        if name == "type" and len(args) == 1:
            v = self.emit_expr(args[0])
            self.emit(t + " = PyObject_Type(" + v + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        if name == "list" and len(args) == 1:
            v = self.emit_expr(args[0])
            self.emit(t + " = PySequence_List(" + v + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        if name == "tuple" and len(args) == 1:
            v = self.emit_expr(args[0])
            self.emit(t + " = PySequence_Tuple(" + v + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        if name == "isinstance" and len(args) == 2:
            # **`PyObject_IsInstance` 返回 int** ✅（1/0/-1 ✅）—— 直接存进 `PyObject*` 是**指针错误** ✅
            # （与 `hasattr` 同一个坑 ✅ 实测：`isinstance(x, list)` 直接段错误 ✅）
            a = self.emit_expr(args[0])
            b = self.emit_expr(args[1])
            self.emit("{")
            self.emit("    int crft_isinst = PyObject_IsInstance(" + a + ", " + b + ");")
            self.emit("    if (crft_isinst < 0) goto crft_error;")
            self.emit("    " + t + " = Py_NewRef(crft_isinst ? Py_True : Py_False);")
            self.emit("}")
            return True
        if name == "hasattr" and len(args) == 2:
            # **`PyObject_HasAttrString` 返回 int** ✅（0/1 ✅）—— 直接存进 PyObject* 是**指针错误** ✅
            # （实测：返回 (1) 当对象 ✅ -> 元组里放着非法指针 ✅ -> "returned NULL without setting an exception" ✅）
            a = self.emit_expr(args[0])
            b = self.emit_expr(args[1])
            self.emit("{")
            self.emit("    const char *crft_hname = PyUnicode_AsUTF8(" + b + ");")
            self.emit("    if (crft_hname == NULL) goto crft_error;")
            self.emit("    int crft_has = PyObject_HasAttrString(" + a + ", crft_hname);")
            self.emit("    " + t + " = Py_NewRef(crft_has ? Py_True : Py_False);")
            self.emit("}")
            return True
        return False

    def emit_expr(self, node) -> str:
        """表达式 -> C 语句序列 ✅；返回持有结果的临时变量名 ✅。"""
        kind = node.kind
        t = self.new_tmp()
        if kind == "const":
            if self.use_pool:
                # **走常量池** ✅ —— 只 INCREF ✅，不再每次新建 ✅
                name = self.consts.ref(node.get("value"))
                self.emit(t + " = " + name + ";")
                self.emit("Py_INCREF(" + t + ");")
            else:
                self.emit(t + " = " + const_expr(node.get("value")) + ";")
            return t
        if kind == "name":
            name = node.get("id")
            # **推导式局部优先** ✅ —— 由内向外找 ✅（内层遮蔽外层 ✅）
            comp_var = self.comp_var(name)
            if comp_var is not None:
                self.emit(t + " = " + comp_var + ";")
                self.emit("Py_XINCREF(" + t + ");")
                return t
            if name in self.int_safe:
                # **不装箱的整数** ✅：tag 为真时从 C 值现造 ✅，否则用装箱副本 ✅
                _iv = self.int_iv(name)
                _ib = self.int_ib(name)
                self.emit("if (" + _ib + ") { " + t + " = PyLong_FromLongLong(" + _iv + "); }")
                # **整数优化的变量也要查"未绑定"**（#454 ✅）：tag 与对象槽**都空** = 从没赋过值 ✅。
                # 以前只查对象槽 ✅ -> 可能未绑定的整数优化变量会读到 `iv` 的初值 `0` ✅ 而不是抛异常 ✅
                # （#453 试过"把这类名字排除出整数优化" ✅ -> 引出一串访问违例 ✅ 已回滚 ✅；
                #  这里**只补读路径** ✅，不动优化集 ✅）。
                # 只有"可能未绑定"的名字才付这个分支的代价 ✅（与装箱读同一条件 ✅）。
                if name in self.deleted_locals or self.maybe_unbound is None or name in self.maybe_unbound:
                    self.emit("else { if (" + self.local_var(name) + " == NULL) {")
                    self.emit("    PyErr_Format(PyExc_UnboundLocalError, \"cannot access local variable '%s' where it is not associated with a value\", " + c_string(name) + ");")
                    self.emit("    goto crft_error;")
                    self.emit("} " + t + " = " + self.local_var(name) + "; Py_INCREF(" + t + "); }")
                else:
                    self.emit("else { " + t + " = " + self.local_var(name) + "; Py_INCREF(" + t + "); }")
                return t
            if name in self.closure_names or name in self.cells_only:
                # **闭包自由变量** ✅ —— 从 cell 字典读 ✅（晚绑定 ✅）
                cells = self.local_var("_crft_cells")
                self.emit(t + " = crft_cells_get(" + cells + ", " + c_string(name) + ");")
                self.emit("if (" + t + " == NULL) {")
                self.emit("    PyErr_SetString(PyExc_NameError, \"crft: free variable not bound\");")
                self.emit("    goto crft_error;")
                self.emit("}")
                self.emit("Py_INCREF(" + t + ");")
                return t
            if name in self.scope.locals_:
                var = self.local_var(name)
                # **读局部变量前查 NULL**（#451 正确性 / #452 性能）：
                # 只有「**可能未绑定**」的名字才查（`del` 过的 + 数据流判定可能未绑定的 ✅），
                # 形参等"入口就绑定"的名字走快路径 ✅ —— 等价于 #451 的行为，但热路径不多一个分支 ✅。
                if name in self.deleted_locals or self.maybe_unbound is None or name in self.maybe_unbound:
                    self.emit("if (" + var + " == NULL) {")
                    self.emit("    PyErr_Format(PyExc_UnboundLocalError, \"cannot access local variable '%s' where it is not associated with a value\", " + c_string(name) + ");")
                    self.emit("    goto crft_error;")
                    self.emit("}")
                self.emit(t + " = " + var + ";")
                self.emit("Py_INCREF(" + t + ");")
            else:
                # **走静态键** ✅（模块 init 里 intern 一次 ✅）
                self.global_names.add(name)
                self.emit(
                    t + " = crft_load_key(crft_globals, crft_builtins, crft_key_"
                    + c_ident(name) + ", " + c_string(name) + ");"
                )
                self.emit("if (" + t + " == NULL) goto crft_error;")
            return t
        if kind == "attr":
            obj = self.emit_expr(node.kids[0])
            self.emit_attr_name(node)
            fast = self.slot_fast_path(node.kids[0], node.get("attr"))
            if fast is None:
                self.emit(t + " = PyObject_GetAttr(" + obj + ", " + self.attr_ref(node) + ");")
                self.emit("if (" + t + " == NULL) goto crft_error;")
                return t
            struct_name, field, class_name = fast
            # **槽位快路径** ✅：类型对得上就按偏移直接读 ✅（省掉属性协议 ✅）；
            # 对不上就退回通用查找 ✅ —— 所以这个快路径**永远安全** ✅。
            self.emit("if (Py_TYPE(" + obj + ") == (PyTypeObject *)crft_type_" + c_ident(class_name) + ") {")
            self.emit("    " + t + " = ((" + struct_name + " *)" + obj + ")->" + field + ";")
            self.emit("    if (" + t + " == NULL) {")
            # **槽位没赋值就回到属性协议**（#386）：`@dataclass` 这类“类上还留着默认值”的字段，
            # 实例槽可能是空的，但 Python 语义是**继续找类属性**（`ln = -1`），而不是立刻 AttributeError。
            self.emit("        " + t + " = PyObject_GetAttr(" + obj + ", " + self.attr_ref(node) + ");")
            self.emit("        if (" + t + " == NULL) goto crft_error;")
            self.emit("    } else {")
            self.emit("        Py_INCREF(" + t + ");")
            self.emit("    }")
            self.emit("} else {")
            self.emit("    " + t + " = PyObject_GetAttr(" + obj + ", " + self.attr_ref(node) + ");")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return t
        if kind == "subscript":
            obj = self.emit_expr(node.kids[0])
            key_ir = node.kids[1]
            # **精确 str + 常量切片** ✅ -> `PyUnicode_Substring` ✅（省掉订阅协议 + 切片对象 ✅）。
            _slice = self._const_slice(key_ir)
            if _slice is not None:
                start, stop = _slice
                self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
                self.emit("    Py_ssize_t crft_n = PyUnicode_GET_LENGTH(" + obj + ");")
                self.emit("    Py_ssize_t crft_a = " + str(start) + ";")
                self.emit("    Py_ssize_t crft_b = " + str(stop) + ";")
                self.emit("    if (crft_a < 0) crft_a += crft_n;")
                self.emit("    if (crft_a < 0) crft_a = 0;")
                self.emit("    if (crft_a > crft_n) crft_a = crft_n;")
                self.emit("    if (crft_b < 0) crft_b += crft_n;")
                self.emit("    if (crft_b < 0) crft_b = 0;")
                self.emit("    if (crft_b > crft_n) crft_b = crft_n;")
                self.emit("    if (crft_b < crft_a) crft_b = crft_a;")
                self.emit("    " + t + " = PyUnicode_Substring(" + obj + ", crft_a, crft_b);")
                self.emit("    if (" + t + " == NULL) goto crft_error;")
                # **精确 list + 常量切片** -> `PyList_GetSlice`** ✅（第 30 轮）：
                # 省掉切片对象分配 + 订阅协议；边界钳制语义与 `lst[a:b]` 完全一致（C API 自己 clamp）。
                # ⚠️ `PyList_GetSlice` **不做负数折算**（它把负数直接钳到 0），所以负边界必须自己折算：
                # Python 语义是 `i += n; if (i < 0) i = 0`。两个边界都非负时才直接调（常见形态走这条）。
                self.emit("} else if (PyList_CheckExact(" + obj + ")) {")
                if start < 0 or stop < 0:
                    self.emit("    Py_ssize_t crft_a = " + str(start) + ";")
                    self.emit("    Py_ssize_t crft_b = " + str(stop) + ";")
                    if start < 0:
                        self.emit("    crft_a += PyList_GET_SIZE(" + obj + ");")
                        self.emit("    if (crft_a < 0) crft_a = 0;")
                    if stop < 0:
                        self.emit("    crft_b += PyList_GET_SIZE(" + obj + ");")
                        self.emit("    if (crft_b < 0) crft_b = 0;")
                    self.emit("    " + t + " = PyList_GetSlice(" + obj + ", crft_a, crft_b);")
                else:
                    self.emit("    " + t + " = PyList_GetSlice(" + obj + ", " + str(start) + ", " + str(stop) + ");")
                self.emit("    if (" + t + " == NULL) goto crft_error;")
                # **精确 tuple + 常量切片** -> `PyTuple_GetSlice`**（同一个语义坑：它也**不折算负数**）。
                self.emit("} else if (PyTuple_CheckExact(" + obj + ")) {")
                if start < 0 or stop < 0:
                    self.emit("    Py_ssize_t crft_a = " + str(start) + ";")
                    self.emit("    Py_ssize_t crft_b = " + str(stop) + ";")
                    if start < 0:
                        self.emit("    crft_a += PyTuple_GET_SIZE(" + obj + ");")
                        self.emit("    if (crft_a < 0) crft_a = 0;")
                    if stop < 0:
                        self.emit("    crft_b += PyTuple_GET_SIZE(" + obj + ");")
                        self.emit("    if (crft_b < 0) crft_b = 0;")
                    self.emit("    " + t + " = PyTuple_GetSlice(" + obj + ", crft_a, crft_b);")
                else:
                    self.emit("    " + t + " = PyTuple_GetSlice(" + obj + ", " + str(start) + ", " + str(stop) + ");")
                self.emit("    if (" + t + " == NULL) goto crft_error;")
                self.emit("} else {")
                self.emit("    " + t + " = PyObject_GetItem(" + obj + ", " + self.emit_expr(key_ir) + ");")
                self.emit("    if (" + t + " == NULL) goto crft_error;")
                self.emit("}")
                return t
            key = self.emit_expr(key_ir)
            # **精确 list + 精确 int** ✅ -> 直接按索引取 ✅（负索引按 Python 语义折算 ✅）。
            self.emit("if (PyList_CheckExact(" + obj + ") && PyLong_CheckExact(" + key + ")) {")
            self.emit("    Py_ssize_t crft_idx = PyLong_AsSsize_t(" + key + ");")
            self.emit("    if (crft_idx == -1 && PyErr_Occurred()) goto crft_error;")
            self.emit("    if (crft_idx < 0) crft_idx += PyList_GET_SIZE(" + obj + ");")
            self.emit("    if (crft_idx < 0 || crft_idx >= PyList_GET_SIZE(" + obj + ")) {")
            self.emit("        PyErr_SetString(PyExc_IndexError, \"list index out of range\");")
            self.emit("        goto crft_error;")
            self.emit("    }")
            self.emit("    " + t + " = Py_NewRef(PyList_GET_ITEM(" + obj + ", crft_idx));")
            self.emit("} else {")
            # **字典直连** ✅（对应 CPython 的 `BINARY_SUBSCR_DICT` ✅）——
            # `PyObject_GetItem` 要先走类型分派 ✅；精确 dict 时直接 `PyDict_GetItemWithError` 更快 ✅。
            self.emit("if (PyDict_CheckExact(" + obj + ")) {")
            self.emit("    " + t + " = PyDict_GetItemWithError(" + obj + ", " + key + ");")
            self.emit("    if (" + t + " == NULL) {")
            self.emit("        if (!PyErr_Occurred()) { PyErr_SetObject(PyExc_KeyError, " + key + "); }")
            self.emit("        goto crft_error;")
            self.emit("    }")
            # **从字典取到的是借用引用** ✅ -> 必须 INCREF ✅（临时变量会被 DECREF ✅）
            self.emit("    Py_INCREF(" + t + ");")
            self.emit("} else {")
            self.emit("    " + t + " = PyObject_GetItem(" + obj + ", " + key + ");")
            self.emit("}")
            # **关掉 `list` 快路径的 if/else** ✅（少这一层就是缺右大括号 ✅ -> C2143 连环错 ✅）。
            self.emit("}")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return t
        if kind == "binop":
            left = self.emit_expr(node.kids[0])
            right = self.emit_expr(node.kids[1])
            fn = BINOP_FUNCS.get(node.get("op"))
            if fn is None:
                raise Unsupported("二元运算符：" + str(node.get("op")))
            # **`x % k` / `x // k`（k 是正字面量 ✅、x 非负 ✅）-> C 算术** ✅（#156 ✅）
            # 语义等价 ✅：x >= 0 且 k > 0 时，Python 的地板除/取模与 C 的截断版**完全一致** ✅；
            # 任何可疑情况（非精确 int ✅ / 负数 ✅ / 溢出 ✅）都退回 `PyNumber_*` ✅。
            _op = node.get("op")
            # **`"..." % x`（格式串是字面量）-> 直接 `PyUnicode_Format`** ✅（第 32 轮）：
            # `PyNumber_Remainder` 要过一遍槽位分派才到 `unicode_mod`；这里在**编译期**就判定
            # （字面量一定是精确 str ✅），运行时零分支 —— 符合"C API 整个跳过 Python 层"的原则。
            _fmt = node.kids[0]
            if _op == "%" and _fmt.kind == "const" and isinstance(_fmt.get("value"), str):
                self.emit(t + " = PyUnicode_Format(" + left + ", " + right + ");")
                self.emit("if (" + t + " == NULL) goto crft_error;")
                return t
            _lit = node.kids[1]
            _k = _lit.get("value") if _lit.kind == "const" else None
            if _op in ("%", "//") and isinstance(_k, int) and not isinstance(_k, bool) and 0 < _k <= (1 << 30):
                _fn = fn
                self.emit("if (PyLong_CheckExact(" + left + ")) {")
                self.emit("    long long crft_ln = PyLong_AsLongLong(" + left + ");")
                self.emit("    if (crft_ln >= 0 && !(crft_ln == -1 && PyErr_Occurred())) {")
                # **必须写成 C 的 `/`** ✅ —— `//` 在 C 里是**注释** ✅（实测：整行被吃掉 ✅）
                _cop = "/" if _op == "//" else "%"
                self.emit("        " + t + " = PyLong_FromLongLong(crft_ln " + _cop + " " + str(_k) + "LL);")
                self.emit("    } else {")
                self.emit("        PyErr_Clear();")
                self.emit("        " + t + " = " + _fn + "(" + left + ", " + right + ");")
                self.emit("    }")
                self.emit("} else {")
                self.emit("    " + t + " = " + _fn + "(" + left + ", " + right + ");")
                self.emit("}")
                self.emit("if (" + t + " == NULL) goto crft_error;")
                return t
            if node.get("op") == "**":
                # **`PyNumber_Power` 是三元函数** ✅（第三个参数是取模用的 ✅ 传 `Py_None` ✅）。
                # 以前只传两个 ✅ -> **C2198 编译失败** ✅（没有语料用过 `**` ✅ 一直没被发现 ✅）。
                self.emit(t + " = " + fn + "(" + left + ", " + right + ", Py_None);")
            else:
                self.emit(t + " = " + fn + "(" + left + ", " + right + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            # **操作数用完即放**（`PyNumber_*` 不持有它们）—— 顺带把槽位还回复用池
            self.release_temp(left)
            self.release_temp(right)
            return t
        if kind == "unaryop":
            operand = self.emit_expr(node.kids[0])
            op = node.get("op")
            if op == "not":
                self.emit(t + " = crft_truth(" + operand + ") ? Py_NewRef(Py_False) : Py_NewRef(Py_True);")
            elif op == "-":
                self.emit(t + " = PyNumber_Negative(" + operand + ");")
                self.emit("if (" + t + " == NULL) goto crft_error;")
            elif op == "+":
                self.emit(t + " = PyNumber_Positive(" + operand + ");")
                self.emit("if (" + t + " == NULL) goto crft_error;")
            elif op == "~":
                self.emit(t + " = PyNumber_Invert(" + operand + ");")
                self.emit("if (" + t + " == NULL) goto crft_error;")
            else:
                raise Unsupported("一元运算符：" + str(op))
            # **操作数用完即放**（四条分支都一样：结果已经拿到手）
            self.release_temp(operand)
            return t
        if kind == "compare":
            self.emit_compare(node, t)
            return t
        if kind == "boolop":
            self.emit_boolop(node, t)
            return t
        if kind == "call":
            # **零参 `super()`** ✅ —— 它依赖 `__class__` cell ✅（我们编译出来没有 ✅）-> 
            # 直接改写成 `super(本类, self)` ✅（单继承语义完全一致 ✅）。
            super_node = node.kids[0] if node.kids else None
            if (
                super_node is not None
                and super_node.kind == "name"
                and super_node.get("id") == "super"
                # 同名参数/局部/模块绑定遮蔽了 super -> 那是用户的对象，不能改写
                and self.node_is_builtin(super_node)
                and len(node.kids) == 1
                and not node.get("keywords")
                and self.enclosing_class
                and self._super_first_arg() is not None
            ):
                cls_ref = "crft_type_" + c_ident(self.enclosing_class)
                self_obj = self.local_var(self._super_first_arg())
                sup = self.new_tmp()
                self.emit(sup + " = PyObject_CallFunctionObjArgs((PyObject *)&PySuper_Type, " + cls_ref + ", " + self_obj + ", NULL);")
                self.emit("if (" + sup + " == NULL) goto crft_error;")
                self.emit(t + " = " + sup + ";")
                self.emit(sup + " = NULL;")
                return t
            if self.emit_fast_builtin(node, t):
                return t
            if self.emit_method_call(node, t):
                return t
            self.emit_call(node, t)
            return t
        if kind == "ifexp":
            cond = self.emit_condition(node.kids[0])
            self.emit("if (" + cond + ") {")
            body_var = self.emit_expr(node.kids[1])
            self.emit("} else {")
            else_var = self.emit_expr(node.kids[2])
            self.emit("}")
            self.emit("if (" + body_var + " == NULL && " + else_var + " == NULL) goto crft_error;")
            self.emit("if (" + body_var + " != NULL) { " + t + " = " + body_var + "; " + body_var + " = NULL; }")
            self.emit("else { " + t + " = " + else_var + "; " + else_var + " = NULL; }")
            return t
        if kind in ("list", "tuple"):
            self.emit_sequence(node, t, kind)
            return t
        if kind == "set":
            self.emit_set(node, t)
            return t
        if kind == "dict":
            self.emit_dict(node, t)
            return t
        if kind == "slice":
            lower = self.emit_expr(node.kids[0]) if node.kids[0] is not None else "Py_None"
            upper = self.emit_expr(node.kids[1]) if node.kids[1] is not None else "Py_None"
            step = self.emit_expr(node.kids[2]) if node.kids[2] is not None else "Py_None"
            self.emit(t + " = PySlice_New(" + lower + ", " + upper + ", " + step + ");")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return t
        if kind == "joinedstr":
            self.emit_joinedstr(node, t)
            return t
        if kind == "formattedvalue":
            self.emit_formatted(node, t)
            return t
        if kind == "starred":
            return self.emit_expr(node.kids[0])
        if kind in ("listcomp", "setcomp", "dictcomp"):
            self.emit_comprehension(node, t, kind)
            return t
        if kind == "namedexpr":
            # **海象运算符** ✅ —— 先把值算出来 ✅，再绑到名字上 ✅，返回同一个对象 ✅
            value = self.emit_expr(node.kids[0])
            self.emit(t + " = " + value + ";")
            self.emit("Py_INCREF(" + t + ");")
            self.emit_assign(_name_node(node.get("name")), value)
            return t
        if kind == "lambda":
            # **lambda 的值 = 那个原生函数对象** ✅（模块级 ✅，从模块字典里取 ✅）
            name = self.lambda_names.get(node.get("key"))
            if not name:
                raise Unsupported("lambda（未登记）")
            fn = self.new_tmp()
            self.emit(fn + " = PyDict_GetItemString(crft_helper_ns, " + c_string(name) + ");")
            self.emit("if (" + fn + " == NULL) {")
            self.emit("    PyErr_SetString(PyExc_NameError, \"crft: lambda helper missing\");")
            self.emit("    goto crft_error;")
            self.emit("}")
            # **借用引用变拥有** ✅ —— `PyDict_GetItemString` 返回的是**借用** ✅，
            # 而临时变量会在出口/每轮被 DECREF ✅ -> 不 INCREF 就**每调用一次少一个引用** ✅
            # （实测：同一函数第二次 `sorted(x, key=lambda ...)` 抛 `sort() takes no positional arguments` ✅）
            self.emit("Py_INCREF(" + fn + ");")
            captures = set((self.lambda_captures or {}).get(node.get("key")) or ())
            if captures:
                # **捕获外层局部** ✅ -> `functools.partial(fn, cells)` ✅（与嵌套 def 一致 ✅）
                if not self.cells_var:
                    raise Unsupported("lambda 捕获了变量但没有 cell 字典")
                fmod = self.new_tmp()
                part = self.new_tmp()
                self.emit(fmod + " = PyImport_ImportModule(\"functools\");")
                self.emit("if (" + fmod + " == NULL) goto crft_error;")
                self.emit(part + " = PyObject_GetAttrString(" + fmod + ", \"partial\");")
                self.emit("Py_DECREF(" + fmod + ");")
                self.emit(fmod + " = NULL;")
                self.emit("if (" + part + " == NULL) goto crft_error;")
                self.emit(t + " = PyObject_CallFunctionObjArgs(" + part + ", " + fn + ", " + self.cells_var + ", NULL);")
                self.emit("Py_DECREF(" + part + ");")
                self.emit(part + " = NULL;")
                self.emit("if (" + t + " == NULL) goto crft_error;")
                return t
            self.emit(t + " = Py_NewRef(" + fn + ");")
            return t
        if kind == "genexp":
            self.emit_genexp(node, t)
            return t
        if kind == "yield":
            raise Unsupported("生成器（`yield` 只能作语句用）")
        raise Unsupported("表达式：" + kind)
    # ---------- 条件上下文 ----------
    def emit_condition(self, node) -> str:
        """把条件表达式发射成 **C 的 0/1**，不物化 True/False 对象。

        IR 没有"值上下文 / 条件上下文"之分，所以以前 `if a < b:` 会先建一个 bool 对象
        （`Py_NewRef(True/False)`）再 `crft_truth` 问它真不真。条件里只需要"真不真"：

            const      -> "1" / "0"（连临时变量都不建，`while True:` 因此变成 `while (1)`）
            not x      -> !(<条件 x>)
            and / or   -> 短路嵌套 if，各操作数仍走条件上下文
            单比较      -> RichCompareBool 的 int（`is` / `is not` 走指针比较）
            其它        -> emit_expr + crft_truth（与以前完全一致）

        返回的是**已经求值好的 C 表达式**，调用方只负责 `if (…)`。
        """
        if node is None:
            return "1"
        kind = node.kind
        if kind == "const":
            return "1" if node.get("value") else "0"
        if kind == "unaryop" and node.get("op") == "not":
            return "!(" + self.emit_condition(node.kids[0]) + ")"
        if kind == "boolop":
            return self._emit_condition_boolop(node)
        if kind == "compare":
            ops = node.get("ops") or []
            if ops:
                return self._emit_condition_compare(node, ops)
        if self.is_int_name(node):
            # **整数局部当条件**：tag 为真直接比 C 值，不建 PyLong。
            # tag 为假（没走整数路径 / 未绑定）就退回装箱读 + 真值判断（异常语义不变）。
            name = node.get("id")
            if name in self.scope.locals_:
                result = self.new_int_helper()
                self.emit("if (" + self.int_ib(name) + ") { " + result + " = (" + self.int_iv(name) + " != 0); } else {")
                boxed = self.emit_expr(node)
                self.emit("    " + result + " = crft_truth(" + boxed + ");")
                self.release_temp(boxed)
                self.emit("}")
                return result
        t = self.emit_expr(node)
        return "crft_truth(" + t + ")"

    def _emit_condition_compare(self, node, ops) -> str:
        """条件上下文里的比较 —— **单比较走最短形态**（不建 failed 标志、不多包一层 if）。

        为什么单列：`failed` 那套是给**链式**比较用的（要短路后续对），
        单个比较套上它只会让 C 变大（实测 +5 KB/模块级）。
        """
        if len(ops) != 1:
            return "!" + self._emit_compare_failed(node)
        op = ops[0]
        fast = self._int_compare_condition(node.kids[0], node.kids[1], op)
        if fast is not None:
            return fast
        left = self.emit_expr(node.kids[0])
        right = self.emit_expr(node.kids[1])
        if op in ("is", "is not"):
            return "(" + left + (" == " if op == "is" else " != ") + right + ")"
        if op in ("in", "not in"):
            found = self.new_int_helper()
            self.emit(found + " = PySequence_Contains(" + right + ", " + left + ");")
            self.emit("if (" + found + " < 0) goto crft_error;")
            return found if op == "in" else "!" + found
        code = CMP_CODES.get(op)
        if code is None:
            raise Unsupported("比较运算符：" + str(op))
        result = self.new_int_helper()
        self.emit(result + " = PyObject_RichCompareBool(" + left + ", " + right + ", " + code + ");")
        self.emit("if (" + result + " < 0) goto crft_error;")
        return result

    def _int_operand(self, node):
        """把一个操作数翻译成「tag 表达式 + C 值表达式」；不是整数事实就返回 None。

        - int-safe 名字 -> (`crft_ib_x`, `crft_iv_x`)
        - int 字面量 -> (`1`, `123LL`)
        """
        if self.is_int_name(node):
            name = node.get("id")
            if name not in self.scope.locals_:
                return None
            return self.int_ib(name), self.int_iv(name)
        if node is not None and node.kind == "const":
            value = node.get("value")
            if isinstance(value, int) and not isinstance(value, bool) and -(1 << 63) <= value < (1 << 63):
                return "1", str(value) + "LL"
        return None

    def _int_compare_condition(self, left_node, right_node, op: str):
        """条件上下文里的整数比较 —— **直接比 C 的 long long**，不建 PyLong。

        为什么值得：`while i < n:`（两个整数局部）以前每轮要**造两个 PyLong** 再调
        `PyObject_RichCompareBool`；tag 为真时这里只是一次 C 比较。

        安全性：tag 为真 <=> 变量当前值是**精确 int 且装得进 int64**（赋值路径只在这时置 tag），
        所以 C 比较与 Python 比较结果一致。tag 为假就退回通用路径（可能抛 UnboundLocalError ✅），
        而且**只有走 k 通用路径才分配对象**。
        """
        cop = _INT_CMP_C.get(op)
        if cop is None:
            return None
        left = self._int_operand(left_node)
        right = self._int_operand(right_node)
        if left is None or right is None:
            return None
        if left[1].endswith("LL") and right[1].endswith("LL"):
            return None    # 两边都是字面量 —— 常量折叠早就该折掉了
        code = CMP_CODES.get(op)
        if code is None:
            return None
        result = self.new_int_helper()
        self.emit("if (" + left[0] + " && " + right[0] + ") {")
        self.emit("    " + result + " = (" + left[1] + " " + cop + " " + right[1] + ");")
        self.emit("} else {")
        a = self.emit_expr(left_node)
        b = self.emit_expr(right_node)
        self.emit("    " + result + " = PyObject_RichCompareBool(" + a + ", " + b + ", " + code + ");")
        self.emit("    if (" + result + " < 0) goto crft_error;")
        self.release_temp(a)
        self.release_temp(b)
        self.emit("}")
        return result

    def _emit_condition_boolop(self, node) -> str:
        """短路条件：`if a and b:` 的每个操作数都按**条件**求值（不建 bool 对象）。"""
        op = node.get("op")
        result = self.new_int_helper()
        self.emit(result + " = 0;")
        kids = list(node.kids)

        def step(index: int) -> None:
            if index >= len(kids):
                # **`and` 走到底 = 全真**；`or` 走到底 = 全假（结果保持 0）
                if op == "and":
                    self.emit(result + " = 1;")
                return
            cond = self.emit_condition(kids[index])
            if op == "and":
                self.emit("if (" + cond + ") {")
                step(index + 1)
                self.emit("}")
            else:
                self.emit("if (" + cond + ") { " + result + " = 1; } else {")
                step(index + 1)
                self.emit("}")

        step(0)
        return result

    def emit_compare(self, node, t) -> None:
        """值上下文：比较链的结果**物化成 bool 对象**（`return a < b` 要返回 True/False）。"""
        failed = self._emit_compare_failed(node)
        self.emit(t + " = " + failed + " ? Py_NewRef(Py_False) : Py_NewRef(Py_True);")

    def _emit_compare_failed(self, node) -> str:
        """比较链（含链式 / `in` / `not in` / `is`）-> **"不成立"标志**的 int 变量。

        值上下文与条件上下文共用这一份：值上下文把标志物化成 bool，
        条件上下文直接 `!标志` —— 少一次 bool 对象的建/拆。
        """
        ops = node.get("ops", [])
        cur = self.emit_expr(node.kids[0])
        failed = self.new_int_helper()
        self.emit(failed + " = 0;")
        for i, op in enumerate(ops):
            right = self.emit_expr(node.kids[i + 1])
            self.emit("if (!" + failed + ") {")
            if op in ("is", "is not"):
                # **指针比较** ✅ —— "is" 成立条件是**相等** ✅；
                # "is not" 成立条件是**不等** ✅（旧口径极性反了 ✅）。
                if op == "is":
                    self.emit("    if (" + cur + " != " + right + ") " + failed + " = 1;")
                else:
                    self.emit("    if (" + cur + " == " + right + ") " + failed + " = 1;")
            elif op in ("in", "not in"):
                r = self.new_int_helper()
                self.emit("    " + r + " = PySequence_Contains(" + right + ", " + cur + ");")
                self.emit("    if (" + r + " < 0) goto crft_error;")
                # **极性** ✅：`failed` 表示"这条比较**不成立**" ✅ ->
                # `in` 不成立 = **没找到**（r == 0）✅；`not in` 不成立 = **找到了**（r != 0）✅。
                # 旧实现两个都反了 ✅（实测：`item in CATS` 恒为 False ✅）✅
                neg = "" if op == "not in" else "!"
                self.emit("    if (" + neg + r + ") " + failed + " = 1;")
            else:
                code = CMP_CODES.get(op)
                if code is None:
                    raise Unsupported("比较运算符：" + str(op))
                r = self.new_int_helper()
                self.emit("    " + r + " = PyObject_RichCompareBool(" + cur + ", " + right + ", " + code + ");")
                self.emit("    if (" + r + " < 0) goto crft_error;")
                self.emit("    if (!" + r + ") " + failed + " = 1;")
            self.emit("}")
            cur = right
        return failed

    def emit_boolop(self, node, t) -> None:
        """and / or ✅（短路 ✅ —— 返回决定结果的那个值 ✅）。"""
        op = node.get("op")
        cur = self.emit_expr(node.kids[0])
        for value in node.kids[1:]:
            nxt = self.new_tmp()
            if op == "and":
                cond = "crft_truth(" + cur + ")"
            else:
                cond = "!crft_truth(" + cur + ")"
            self.emit("if (" + cond + ") {")
            nxt = self.emit_expr(value)
            self.emit("}")
            self.emit("if (" + nxt + " != NULL) {")
            self.emit("    Py_XDECREF(" + cur + ");")
            self.emit("    " + cur + " = " + nxt + ";")
            self.emit("    " + nxt + " = NULL;")
            self.emit("}")
        self.emit(t + " = " + cur + ";")
        self.emit(cur + " = NULL;")

    def emit_builtin_method_fast(self, node, t) -> bool:
        """**内建类型的常见方法直译** ✅ —— 省掉属性查找 + 绑定方法 ✅。

        只在**类型精确匹配**时才走快路径 ✅（否则退回通用 VectorcallMethod ✅ —— 永远安全 ✅）。
        """
        target = node.kids[0]
        if target.kind != "attr" or node.get("keywords"):
            return False
        attr = target.get("attr")
        positional = node.kids[1:]
        receiver = target.kids[0]
        # **无参 str 方法** ✅（`s.lower()` / `ch.isalnum()` / `s.strip()` ✅）：
        # 缓存的**方法描述符**直接调 ✅ -> 省掉"绑定方法对象"的分配 ✅（逐字符扫描热点 ✅）。
        if attr in _STR0_METHODS and not positional:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            idx = _STR0_METHODS.index(attr)
            self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
            self.emit("    " + t + " = crft_str_call0(" + obj + ", " + str(idx) + ");")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("} else {")
            self.emit("    PyObject *crft_sm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_sm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallNoArgs(crft_sm);")
            self.emit("    Py_DECREF(crft_sm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        if attr == "append" and len(positional) == 1:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            value = self.emit_expr(positional[0])
            self.emit("if (PyList_CheckExact(" + obj + ")) {")
            self.emit("    if (PyList_Append(" + obj + ", " + value + ") < 0) goto crft_error;")
            self.emit("    " + t + " = Py_NewRef(Py_None);")
            self.emit("} else {")
            self.emit("    PyObject *crft_am = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_am == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallOneArg(crft_am, " + value + ");")
            self.emit("    Py_DECREF(crft_am);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        if attr == "get" and len(positional) == 2:
            # **`d.get(k, default)`** ✅ —— 精确 dict 时直接查表 ✅（省掉属性查找 + 绑定方法 ✅）。
            # 语义要点 ✅：**命中返回真值 ✅、未命中返回 default ✅、键不可哈希要抛 TypeError** ✅
            # （`PyDict_GetItemWithError` 会把异常设好 ✅ -> 不能吞 ✅）。
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            key = self.emit_expr(positional[0])
            dflt = self.emit_expr(positional[1])
            self.emit("if (PyDict_CheckExact(" + obj + ")) {")
            self.emit("    PyObject *crft_gv = PyDict_GetItemWithError(" + obj + ", " + key + ");")
            self.emit("    if (crft_gv != NULL) { " + t + " = Py_NewRef(crft_gv); }")
            self.emit("    else if (PyErr_Occurred()) { goto crft_error; }")
            self.emit("    else { " + t + " = Py_NewRef(" + dflt + "); }")
            self.emit("} else {")
            self.emit("    PyObject *crft_gm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_gm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallFunctionObjArgs(crft_gm, " + key + ", " + dflt + ", NULL);")
            self.emit("    Py_DECREF(crft_gm);")
            self.emit("}")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        # **`s.replace(old, new)`（两参 ✅）** -> `PyUnicode_Replace` ✅（等价于不限次数替换 ✅）。
        if attr == "replace" and len(positional) == 2:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            old = self.emit_expr(positional[0])
            new = self.emit_expr(positional[1])
            self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
            self.emit("    " + t + " = PyUnicode_Replace(" + obj + ", " + old + ", " + new + ", -1);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("} else {")
            self.emit("    PyObject *crft_sm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_sm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallFunctionObjArgs(crft_sm, " + old + ", " + new + ", NULL);")
            self.emit("    Py_DECREF(crft_sm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        # **`s.find(sub)` / `s.index(sub)` / `s.count(sub)`（单参 ✅）**：
        # `PyUnicode_Find` 返回 `Py_ssize_t` ✅（-1 未找到 ✅，1 表示从头找 ✅）。
        if attr in ("find", "index", "count", "rfind", "rindex") and len(positional) == 1:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            sub = self.emit_expr(positional[0])
            self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
            self.emit("    Py_ssize_t crft_len = PyUnicode_GET_LENGTH(" + obj + ");")
            if attr == "count":
                self.emit("    Py_ssize_t crft_n = PyUnicode_Count(" + obj + ", " + sub + ", 0, crft_len);")
                self.emit("    if (crft_n < 0) goto crft_error;")
                self.emit("    " + t + " = PyLong_FromSsize_t(crft_n);")
                self.emit("    if (" + t + " == NULL) goto crft_error;")
            else:
                _dir = "-1" if attr in ("rfind", "rindex") else "1"
                self.emit("    Py_ssize_t crft_n = PyUnicode_Find(" + obj + ", " + sub + ", 0, crft_len, " + _dir + ");")
                self.emit("    if (crft_n < -1) goto crft_error;")
                if attr in ("index", "rindex"):
                    self.emit("    if (crft_n < 0) { PyErr_SetString(PyExc_ValueError, \"substring not found\"); goto crft_error; }")
                self.emit("    " + t + " = PyLong_FromSsize_t(crft_n);")
                self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("} else {")
            self.emit("    PyObject *crft_sm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_sm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallOneArg(crft_sm, " + sub + ");")
            self.emit("    Py_DECREF(crft_sm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        # **`list.sort()` / `list.reverse()`（无参 ✅）**：精确 list 直接排 ✅（返回 None ✅）。
        if attr in ("sort", "reverse") and not positional:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            fn = "PyList_Sort" if attr == "sort" else "PyList_Reverse"
            self.emit("if (PyList_CheckExact(" + obj + ")) {")
            self.emit("    if (" + fn + "(" + obj + ") < 0) goto crft_error;")
            self.emit("    " + t + " = Py_NewRef(Py_None);")
            self.emit("} else {")
            self.emit("    PyObject *crft_sm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_sm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallNoArgs(crft_sm);")
            self.emit("    Py_DECREF(crft_sm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        # **`s.split()` / `s.rsplit()` / `s.splitlines()`（无参 ✅）：
        # `PyUnicode_Split(obj, NULL, -1)` 等价于按空白切分 ✅（与内建一致 ✅，含丢弃空串 ✅）。
        if attr in ("split", "rsplit") and not positional:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            fn = "PyUnicode_Split" if attr == "split" else "PyUnicode_RSplit"
            self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
            self.emit("    " + t + " = " + fn + "(" + obj + ", NULL, -1);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("} else {")
            self.emit("    PyObject *crft_sm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_sm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallNoArgs(crft_sm);")
            self.emit("    Py_DECREF(crft_sm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        if attr == "splitlines" and not positional:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
            self.emit("    " + t + " = PyUnicode_Splitlines(" + obj + ", 0);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("} else {")
            self.emit("    PyObject *crft_sm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_sm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallNoArgs(crft_sm);")
            self.emit("    Py_DECREF(crft_sm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        if attr in ("startswith", "endswith") and len(positional) == 1:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            sub = self.emit_expr(positional[0])
            # **`PyUnicode_Tailmatch` 的方向** ✅：`-1` = startswith ✅、`1` = endswith ✅（CPython 同名实现 ✅）。
            direction = "-1" if attr == "startswith" else "1"
            self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
            self.emit("    int crft_tm = PyUnicode_Tailmatch(" + obj + ", " + sub + ", 0, PY_SSIZE_T_MAX, " + direction + ");")
            self.emit("    if (crft_tm < 0) goto crft_error;")
            self.emit("    " + t + " = crft_tm ? Py_NewRef(Py_True) : Py_NewRef(Py_False);")
            self.emit("} else {")
            self.emit("    PyObject *crft_sm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_sm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallOneArg(crft_sm, " + sub + ");")
            self.emit("    Py_DECREF(crft_sm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        if attr == "split" and len(positional) == 1:
            # `s.split(sep)` ✅ -> `PyUnicode_Split` ✅（省掉属性查找 + 绑定方法 ✅）
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            sep = self.emit_expr(positional[0])
            self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
            self.emit("    " + t + " = PyUnicode_Split(" + obj + ", " + sep + ", -1);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("} else {")
            self.emit("    PyObject *crft_sm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_sm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallOneArg(crft_sm, " + sep + ");")
            self.emit("    Py_DECREF(crft_sm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        if attr == "join" and len(positional) == 1:
            # `sep.join(seq)` ✅ -> `PyUnicode_Join` ✅
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            seq = self.emit_expr(positional[0])
            self.emit("if (PyUnicode_CheckExact(" + obj + ")) {")
            self.emit("    " + t + " = PyUnicode_Join(" + obj + ", " + seq + ");")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("} else {")
            self.emit("    PyObject *crft_jm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_jm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallOneArg(crft_jm, " + seq + ");")
            self.emit("    Py_DECREF(crft_jm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        if attr == "get" and len(positional) == 1:
            self.emit_attr_name(target)
            obj = self.emit_expr(receiver)
            key = self.emit_expr(positional[0])
            self.emit("if (PyDict_CheckExact(" + obj + ")) {")
            self.emit("    " + t + " = PyDict_GetItemWithError(" + obj + ", " + key + ");")
            self.emit("    if (" + t + " == NULL && PyErr_Occurred()) goto crft_error;")
            self.emit("    if (" + t + " == NULL) { " + t + " = Py_NewRef(Py_None); } else { Py_INCREF(" + t + "); }")
            self.emit("} else {")
            self.emit("    PyObject *crft_gm = PyObject_GetAttr(" + obj + ", " + self.attr_ref(target) + ");")
            self.emit("    if (crft_gm == NULL) goto crft_error;")
            self.emit("    " + t + " = PyObject_CallOneArg(crft_gm, " + key + ");")
            self.emit("    Py_DECREF(crft_gm);")
            self.emit("    if (" + t + " == NULL) goto crft_error;")
            self.emit("}")
            return True
        return False

    def emit_method_call(self, node, t) -> bool:
        """方法调用 ✅ —— 走 `PyObject_VectorcallMethod` ✅。

        **这是 CPython 3.14 解释器的 LOAD_METHOD 专门化路径** ✅ ——
        它绕过**属性查找** ✅（直接用类型的方法槽 ✅ ✅）—— 通用路径最大的开销 ✅ ✅。
        """
        target = node.kids[0]
        if target.kind != "attr":
            return False
        positional = []
        keywords = []
        for child in node.kids[1:]:
            if child.kind == "starred":
                return False
            positional.append(child)
        for name, child in node.get("keywords", []):
            if name is None:
                return False
            keywords.append((name, child))
        n_pos = len(positional)
        n_kw = len(keywords)
        n = n_pos + n_kw
        if n + 1 > MAX_VECTORCALL_ARGS:
            return False
        if n_kw:
            # **带关键字的方法调用走通用路径** ✅ —— `PyObject_VectorcallMethod` + kwnames 这条路上
            # 我们喂给"方法描述符"的参数布局不对 ✅（实测：`tag("x", prefix="[")` 报
            # `crft: unexpected keyword argument` ✅ —— 关键字被同时当成位置参数 ✅）。
            # 通用路径（`PyObject_GetAttr` + `PyObject_Call`）**一定正确** ✅ —— 先保正确 ✅。
            return False
        # **内建类型的常见方法** ✅（list.append / dict.get ✅ —— 类型对得上才走快路径 ✅）
        if self.emit_builtin_method_fast(node, t):
            return True
        # **直调本类方法** ✅ —— `self.foo(...)` ✅、foo 已 AOT ✅、且没被实例属性覆盖 ✅、无关键字/解包 ✅
        direct = self.class_methods.get(target.get("attr"))
        if (
            direct
            and target.kids[0].kind == "name"
            and target.kids[0].get("id") == "self"
            and target.get("attr") not in self.self_attr_writes
            and not keywords
        ):
            receiver = self.emit_expr(target.kids[0])
            arg_vals = [self.emit_expr(child) for child in positional]
            # **零参直调** ✅：共享空元组 ✅（不分配 ✅）。
            if not arg_vals:
                self.emit(t + " = " + direct + "(" + receiver + ", crft_empty_args(), NULL);")
                self.emit("if (" + t + " == NULL) goto crft_error;")
                return True
            # **方法描述符的原生函数** ✅ 只收"非 self"参数 ✅（self 走 C 的 self ✅）
            if len(arg_vals) == 1:
                # **单参直调复用元组** ✅：目标**一定是 AOT 函数** ✅（AOT 绑定立即 INCREF 参数 ✅，
                # 不会把元组存下来 ✅）-> 每次省一次 `PyTuple_New` + `Py_DECREF` ✅。
                # 元组放回 `None` ✅：不把最后一个参数一直吊在静态变量里 ✅。
                stup = self.new_static_tuple()
                self.emit("if (" + stup + " == NULL) {")
                self.emit("    " + stup + " = PyTuple_New(1);")
                self.emit("    if (" + stup + " == NULL) goto crft_error;")
                self.emit("    Py_INCREF(Py_None);")
                self.emit("    PyTuple_SET_ITEM(" + stup + ", 0, Py_None);")
                self.emit("}")
                self.emit("Py_INCREF(" + arg_vals[0] + ");")
                self.emit("PyTuple_SET_ITEM(" + stup + ", 0, " + arg_vals[0] + ");")
                self.emit(t + " = " + direct + "(" + receiver + ", " + stup + ", NULL);")
                self.emit("Py_INCREF(Py_None);")
                self.emit("PyTuple_SET_ITEM(" + stup + ", 0, Py_None);")
                self.emit("if (" + t + " == NULL) goto crft_error;")
                return True
            args_tuple = self.new_tmp()
            self.emit(args_tuple + " = PyTuple_New(" + str(len(arg_vals)) + ");")
            self.emit("if (" + args_tuple + " == NULL) goto crft_error;")
            for index, value in enumerate(arg_vals):
                # **先 INCREF 再 SET_ITEM** ✅ —— 元组拿走"额外"那一份 ✅，
                # 临时变量自己那一份留给函数出口清理 ✅（不能置 NULL ✅）。
                self.emit("Py_INCREF(" + value + ");")
                self.emit("PyTuple_SET_ITEM(" + args_tuple + ", " + str(index) + ", " + value + ");")
            self.emit(t + " = " + direct + "(" + receiver + ", " + args_tuple + ", NULL);")
            self.emit("Py_DECREF(" + args_tuple + ");")
            self.emit(args_tuple + " = NULL;")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            return True
        # **跨类直调** ✅：接收者类型能静态推断 ✅、目标类的方法表里有它 ✅ -> 带 `Py_TYPE` 守卫直调 ✅
        # （守卫不成立时退回"属性查找 + PyObject_Call" ✅ —— 子类/实例属性覆盖都安全 ✅）。
        _xcls = self.receiver_type(target.kids[0])
        if (not keywords and _xcls in self.known_classes
                and _xcls in self.class_methods_all):
            _xfn = self.class_methods_all[_xcls].get(target.get("attr"))
            if _xfn and len(positional) <= 16:
                _xobj = self.emit_expr(target.kids[0])
                self.emit_attr_name(target)
                _xvals = [self.emit_expr(child) for child in positional]
                _guard = "Py_TYPE(" + _xobj + ") == (PyTypeObject *)crft_type_" + c_ident(_xcls) + ")"
                # **零参跨类直调** ✅：守卫成立时用共享空元组 ✅（不分配 ✅）；
                # 守卫不成立才走"取属性 + 无参调用" ✅（那条路径根本不需要元组 ✅）。
                if not _xvals:
                    self.emit("if (" + _guard + ") {")
                    self.emit("    " + t + " = " + _xfn + "(" + _xobj + ", crft_empty_args(), NULL);")
                    self.emit("} else {")
                    self.emit("    PyObject *crft_xm = PyObject_GetAttr(" + _xobj + ", " + self.attr_ref(target) + ");")
                    self.emit("    if (crft_xm == NULL) goto crft_error;")
                    self.emit("    " + t + " = PyObject_CallNoArgs(crft_xm);")
                    self.emit("    Py_DECREF(crft_xm);")
                    self.emit("}")
                    self.emit("if (" + t + " == NULL) goto crft_error;")
                    return True
                # **单参跨类直调** ✅：复用静态元组 ✅（与 `self.foo(x)` 直调同口径 ✅）。
                if len(_xvals) == 1:
                    _stup = self.new_static_tuple()
                    self.emit("if (" + _guard + ") {")
                    self.emit("    if (" + _stup + " == NULL) {")
                    self.emit("        " + _stup + " = PyTuple_New(1);")
                    self.emit("        if (" + _stup + " == NULL) goto crft_error;")
                    self.emit("        Py_INCREF(Py_None);")
                    self.emit("        PyTuple_SET_ITEM(" + _stup + ", 0, Py_None);")
                    self.emit("    }")
                    self.emit("    Py_INCREF(" + _xvals[0] + ");")
                    self.emit("    PyTuple_SET_ITEM(" + _stup + ", 0, " + _xvals[0] + ");")
                    self.emit("    " + t + " = " + _xfn + "(" + _xobj + ", " + _stup + ", NULL);")
                    self.emit("    Py_INCREF(Py_None);")
                    self.emit("    PyTuple_SET_ITEM(" + _stup + ", 0, Py_None);")
                    self.emit("} else {")
                    self.emit("    PyObject *crft_xm = PyObject_GetAttr(" + _xobj + ", " + self.attr_ref(target) + ");")
                    self.emit("    if (crft_xm == NULL) goto crft_error;")
                    self.emit("    " + t + " = PyObject_CallOneArg(crft_xm, " + _xvals[0] + ");")
                    self.emit("    Py_DECREF(crft_xm);")
                    self.emit("}")
                    self.emit("if (" + t + " == NULL) goto crft_error;")
                    return True
                _xtup = self.new_tmp()
                self.emit(_xtup + " = PyTuple_New(" + str(len(_xvals)) + ");")
                self.emit("if (" + _xtup + " == NULL) goto crft_error;")
                for _i, _v in enumerate(_xvals):
                    self.emit("Py_INCREF(" + _v + ");")
                    self.emit("PyTuple_SET_ITEM(" + _xtup + ", " + str(_i) + ", " + _v + ");")
                self.emit("if (Py_TYPE(" + _xobj + ") == (PyTypeObject *)crft_type_" + c_ident(_xcls) + ") {")
                self.emit("    " + t + " = " + _xfn + "(" + _xobj + ", " + _xtup + ", NULL);")
                self.emit("} else {")
                self.emit("    PyObject *crft_xm = PyObject_GetAttr(" + _xobj + ", " + self.attr_ref(target) + ");")
                self.emit("    if (crft_xm == NULL) { Py_DECREF(" + _xtup + "); goto crft_error; }")
                self.emit("    " + t + " = PyObject_Call(crft_xm, " + _xtup + ", NULL);")
                self.emit("    Py_DECREF(crft_xm);")
                self.emit("}")
                self.emit("Py_DECREF(" + _xtup + ");")
                self.emit(_xtup + " = NULL;")
                self.emit("if (" + t + " == NULL) goto crft_error;")
                return True
        obj = self.emit_expr(target.kids[0])
        # **先把所有参数求值完** ✅ 再填 vargs ✅ ——
        # vargs 是**函数级共享**的 ✅；参数表达式里若再发生方法调用 ✅ -> 会覆盖已填好的槽位 ✅
        # （实测：`"-".join([w.upper() for w in words])` 用错接收者 ✅ -> 结果错 ✅）。
        arg_vals = [self.emit_expr(child) for child in positional]
        kw_vals = [(name, self.emit_expr(child)) for name, child in keywords]
        # **vargs[1] 是对象** ✅（VectorcallMethod 的约定 ✅ —— 第 0 格留给草稿 ✅）
        # **不要 INCREF** ✅：vectorcall 只**借用**参数 ✅ ——
        # 原来 INCREF 进 vargs 却从不释放 ✅ -> 每次带参数的调用泄漏一个引用 ✅（实测 200 轮 +200 ✅）；
        # 临时变量本来就持有引用 ✅ -> 由函数/循环末尾的清理统一释放 ✅。
        self.emit("crft_vargs[1] = " + obj + ";")
        for i, v in enumerate(arg_vals):
            self.emit("crft_vargs[" + str(i + 2) + "] = " + v + ";")
        if n_kw:
            self.emit("crft_kwnames = PyTuple_New(" + str(n_kw) + ");")
            self.emit("if (crft_kwnames == NULL) goto crft_error;")
            for j, (name, v) in enumerate(kw_vals):
                self.emit("crft_vargs[" + str(n_pos + 2 + j) + "] = " + v + ";")
                kn = self.new_tmp()
                self.emit(kn + " = PyUnicode_FromString(" + c_string(name) + ");")
                self.emit("if (" + kn + " == NULL) goto crft_error;")
                self.emit("PyTuple_SET_ITEM(crft_kwnames, " + str(j) + ", " + kn + ");")
                # **SET_ITEM 偷走引用** ✅ -> 临时变量必须置 NULL ✅
                # （否则函数出口再 DECREF 一次 ✅ -> 名字串被过度释放 ✅ -> 崩溃 ✅）
                self.emit(kn + " = NULL;")
        else:
            self.emit("crft_kwnames = NULL;")
        # **方法名走常量池** ✅ —— 原来**每次调用**都 `PyUnicode_FromString` ✅（真分配 ✅）
        mname = self.emit_const_piece(target.get("attr"))
        self.emit(t + " = PyObject_VectorcallMethod(" + mname + ", crft_vargs + 1, " + str(n + 1) + " | PY_VECTORCALL_ARGUMENTS_OFFSET, crft_kwnames);")
        self.emit("Py_DECREF(" + mname + ");")
        self.emit(mname + " = NULL;")
        if n_kw:
            self.emit("Py_DECREF(crft_kwnames);")
            self.emit("crft_kwnames = NULL;")
        # **VectorcallMethod 会取走参数的引用** ✅ —— 不能 DECREF ✅ ✅
        self.emit("if (" + t + " == NULL) goto crft_error;")
        return True

    def emit_call(self, node, t) -> None:
        """调用 ✅（位置 + 关键字 + 星号展开 ✅）。

        **向量调用** ✅（PyObject_Vectorcall ✅）—— 省掉每次调用的元组分配 ✅ ✅
        （CPython 3.14 的解释器也是这么做的 ✅ ✅）。
        """
        func = self.emit_expr(node.kids[0])
        positional = []
        keywords = []
        has_star = False
        for child in node.kids[1:]:
            if child.kind == "starred":
                has_star = True
                break
            positional.append(child)
        if not has_star:
            for name, child in node.get("keywords", []):
                if name is None:
                    has_star = True
                    break
                keywords.append((name, child))
        if not has_star:
            self.emit_vectorcall(node, func, positional, keywords, t)
            return
        self.emit_call_generic(node, func, t)

    def emit_vectorcall(self, node, func, positional, keywords, t) -> None:
        """向量调用 ✅ —— 参数放在**连续**的栈数组里 ✅（vectorcall 要求 ✅）。"""
        n_pos = len(positional)
        n_kw = len(keywords)
        n = n_pos + n_kw
        # **参数多于预留槽位** ✅ -> 退回通用路径 ✅（避免越界 ✅ ✅）
        if n > MAX_VECTORCALL_ARGS:
            self.emit_call_generic(node, func, t)
            return
        # **先把所有参数求值完** ✅ 再填 vargs ✅ —— vargs 是函数级共享的 ✅，
        # 参数里的嵌套调用会覆盖已填好的槽位 ✅（与 emit_method_call 同一个坑 ✅）。
        arg_vals = [self.emit_expr(child) for child in positional]
        kw_vals = [(name, self.emit_expr(child)) for name, child in keywords]
        # **借用语义** ✅：vectorcall 不取走参数 ✅ -> 不 INCREF ✅（临时变量负责持有 ✅）
        for i, v in enumerate(arg_vals):
            self.emit("crft_vargs[" + str(i + 1) + "] = " + v + ";")
        if n_kw:
            self.emit("crft_kwnames = PyTuple_New(" + str(n_kw) + ");")
            self.emit("if (crft_kwnames == NULL) goto crft_error;")
            for j, (name, v) in enumerate(kw_vals):
                self.emit("crft_vargs[" + str(n_pos + j + 1) + "] = " + v + ";")
                # **用临时变量** ✅ —— 以前写 `PyObject *crft_kn = ...` ✅
                # 同一个函数里出现**两次关键字调用**就会 **C2374 重定义** ✅（真实应用一上来就踩中 ✅）
                kn = self.new_tmp()
                self.emit(kn + " = PyUnicode_FromString(" + c_string(name) + ");")
                self.emit("if (" + kn + " == NULL) goto crft_error;")
                self.emit("PyTuple_SET_ITEM(crft_kwnames, " + str(j) + ", " + kn + ");")
                # **SET_ITEM 偷走引用** ✅ -> 临时变量必须置 NULL ✅
                # （否则函数出口再 DECREF 一次 ✅ -> 名字串被过度释放 ✅ -> 崩溃 ✅）
                self.emit(kn + " = NULL;")
        else:
            self.emit("crft_kwnames = NULL;")
        # **nargsf 只算"位置参数"** ✅ —— 关键字的值排在后面 ✅、个数由 kwnames 决定 ✅。
        # 传成总个数 ✅ -> CPython 以为多了一个位置参数 ✅ -> "sorted expected 1 argument, got 2" ✅（实测 ✅）
        self.emit(t + " = PyObject_Vectorcall(" + func + ", crft_vargs + 1, " + str(n_pos) + ", crft_kwnames);")
        if n_kw:
            self.emit("Py_DECREF(crft_kwnames);")
            self.emit("crft_kwnames = NULL;")
        # **实参不在这里释放**：实测"调用参数也即时 DECREF"会让 C 反而变大
        # （每个实参 +2 行，换来的复用不够抵消）—— 记在这里，避免以后重复试。
        self.emit("if (" + t + " == NULL) goto crft_error;")

    def emit_call_generic(self, node, func, t) -> None:
        """通用调用 ✅（带星号展开 ✅）—— 走元组 ✅ ✅。"""
        args_list = self.new_tmp()
        self.emit(args_list + " = PyList_New(0);")
        self.emit("if (" + args_list + " == NULL) goto crft_error;")
        for child in node.kids[1:]:
            if child.kind == "starred":
                it = self.new_helper()
                src = self.emit_expr(child.kids[0])
                self.emit(it + " = PyObject_GetIter(" + src + ");")
                self.emit("if (" + it + " == NULL) goto crft_error;")
                self.emit("while (1) {")
                item = self.new_tmp()
                self.emit("    " + item + " = PyIter_Next(" + it + ");")
                self.emit("    if (" + item + " == NULL) { if (PyErr_Occurred()) goto crft_error; break; }")
                self.emit("    if (PyList_Append(" + args_list + ", " + item + ") < 0) goto crft_error;")
                self.emit("}")
                self.emit("Py_DECREF(" + it + ");")
                self.emit(it + " = NULL;")
            else:
                item = self.emit_expr(child)
                self.emit("if (PyList_Append(" + args_list + ", " + item + ") < 0) goto crft_error;")
        argtuple = self.new_tmp()
        self.emit(argtuple + " = PyList_AsTuple(" + args_list + ");")
        self.emit("if (" + argtuple + " == NULL) goto crft_error;")
        keywords = node.get("keywords", [])
        if keywords:
            kwdict = self.new_tmp()
            self.emit(kwdict + " = PyDict_New();")
            self.emit("if (" + kwdict + " == NULL) goto crft_error;")
            for name, child in keywords:
                if name is None:
                    src = self.emit_expr(child.kids[0])
                    self.emit("if (PyDict_Update(" + kwdict + ", " + src + ") < 0) goto crft_error;")
                else:
                    val = self.emit_expr(child)
                    self.emit("if (PyDict_SetItemString(" + kwdict + ", " + c_string(name) + ", " + val + ") < 0) goto crft_error;")
            self.emit(t + " = PyObject_Call(" + func + ", " + argtuple + ", " + kwdict + ");")
            self.emit("Py_DECREF(" + kwdict + ");")
            self.emit(kwdict + " = NULL;")
        else:
            self.emit(t + " = PyObject_Call(" + func + ", " + argtuple + ", NULL);")
        self.emit("if (" + t + " == NULL) goto crft_error;")

    def emit_sequence(self, node, t, kind) -> None:
        kids = list(node.kids)
        if any(kid.kind == "starred" for kid in kids):
            # **字面量里的星号解包**（#383）：以前把被解包对象**整个当元素**塞进去。
            # 做法：用 list 建（Append / Extend），元组最后再转。
            self.emit(t + " = PyList_New(0);")
            self.emit("if (" + t + " == NULL) goto crft_error;")
            for kid in kids:
                if kid.kind == "starred":
                    value = self.emit_expr(kid.kids[0])
                    self.emit("if (" + value + " == NULL) goto crft_error;")
                    self.emit("if (PyList_Extend(" + t + ", " + value + ") < 0) goto crft_error;")
                    self.emit("Py_DECREF(" + value + ");")
                    self.emit(value + " = NULL;")
                else:
                    item = self.emit_expr(kid)
                    self.emit("if (" + item + " == NULL) goto crft_error;")
                    self.emit("if (PyList_Append(" + t + ", " + item + ") < 0) goto crft_error;")
                    self.emit("Py_DECREF(" + item + ");")
                    self.emit(item + " = NULL;")
            if kind == "tuple":
                _tup = self.new_tmp()
                self.emit(_tup + " = PyList_AsTuple(" + t + ");")
                self.emit("if (" + _tup + " == NULL) goto crft_error;")
                self.emit("Py_DECREF(" + t + ");")
                self.emit(t + " = " + _tup + ";")
                self.emit(_tup + " = NULL;")
            return
        items = [self.emit_expr(k) for k in kids]
        ctor = "PyTuple_New" if kind == "tuple" else "PyList_New"
        setter = "PyTuple_SET_ITEM" if kind == "tuple" else "PyList_SET_ITEM"
        self.emit(t + " = " + ctor + "(" + str(len(items)) + ");")
        self.emit("if (" + t + " == NULL) goto crft_error;")
        for i, item in enumerate(items):
            self.emit(setter + "(" + t + ", " + str(i) + ", " + item + ");")
            self.emit(item + " = NULL;")

    def emit_set(self, node, t) -> None:
        self.emit(t + " = PySet_New(NULL);")
        self.emit("if (" + t + " == NULL) goto crft_error;")
        for kid in node.kids:
            if kid.kind == "starred":
                # **`{*a}`**：整体并进去（`PySet_Update` 不是 C API，实测 C4013）-> 用方法调用。
                value = self.emit_expr(kid.kids[0])
                self.emit("if (" + value + " == NULL) goto crft_error;")
                _res = self.new_tmp()
                # `PyObject_CallMethod(obj, name, format, ...)`：三个参数都是 C 字符串字面量。
                self.emit(_res + " = PyObject_CallMethod(" + t + ", " + c_string("update") + ", " + c_string("O") + ", " + value + ");")
                self.emit("if (" + _res + " == NULL) goto crft_error;")
                self.emit("Py_DECREF(" + _res + ");")
                self.emit(_res + " = NULL;")
                self.emit("Py_DECREF(" + value + ");")
                self.emit(value + " = NULL;")
                continue
            item = self.emit_expr(kid)
            self.emit("if (PySet_Add(" + t + ", " + item + ") < 0) goto crft_error;")

    def emit_dict(self, node, t) -> None:
        self.emit(t + " = PyDict_New();")
        self.emit("if (" + t + " == NULL) goto crft_error;")
        for i in range(0, len(node.kids), 2):
            key = node.kids[i]
            value = node.kids[i + 1]
            if key is None:
                src = self.emit_expr(value)
                self.emit("if (PyDict_Update(" + t + ", " + src + ") < 0) goto crft_error;")
            else:
                k = self.emit_expr(key)
                v = self.emit_expr(value)
                self.emit("if (PyDict_SetItem(" + t + ", " + k + ", " + v + ") < 0) goto crft_error;")

    def emit_const_piece(self, value) -> str:
        """常量字符串 -> 池化引用 ✅（新引用 ✅）。"""
        piece = self.new_tmp()
        if self.use_pool:
            name = self.consts.ref(value)
            self.emit(piece + " = " + name + ";")
            self.emit("Py_INCREF(" + piece + ");")
        else:
            self.emit(piece + " = " + const_expr(value) + ";")
            self.emit("if (" + piece + " == NULL) goto crft_error;")
        return piece

    def emit_joinedstr(self, node, t) -> None:
        """f-string ✅。

        **优化** ✅：
        - 常量片段走**常量池** ✅（原来每次 `PyUnicode_FromString` 真分配 ✅）；
        - 只有一段时**不建列表** ✅（直接转移 ✅）；
        - 多段用 `PyList_New(n)` + `SET_ITEM` ✅（省掉 n 次 Append ✅）。
        """
        kids = list(node.kids)
        if not kids:
            self.emit(t + " = crft_empty_str();")
            return
        if len(kids) == 1:
            child = kids[0]
            if child.kind == "const":
                piece = self.emit_const_piece(child.get("value"))
            else:
                piece = self.emit_expr(child)
            self.emit(t + " = " + piece + ";")
            self.emit(piece + " = NULL;")
            return
        parts = self.new_tmp()
        self.emit(parts + " = PyList_New(" + str(len(kids)) + ");")
        self.emit("if (" + parts + " == NULL) goto crft_error;")
        for i, child in enumerate(kids):
            if child.kind == "const":
                piece = self.emit_const_piece(child.get("value"))
            else:
                piece = self.emit_expr(child)
            # **SET_ITEM 取走引用** ✅ —— 所以先置 NULL ✅ 免得清理时二次释放 ✅
            self.emit("PyList_SET_ITEM(" + parts + ", " + str(i) + ", " + piece + ");")
            self.emit(piece + " = NULL;")
        sep = self.emit_const_piece("")
        self.emit(t + " = PyUnicode_Join(" + sep + ", " + parts + ");")
        self.emit("if (" + t + " == NULL) goto crft_error;")

    def emit_dict_items_loop(self, node) -> bool:
        """**`for k, v in d.items()`** ✅ —— 精确 dict 时走 `PyDict_Next` ✅（省掉 items 视图 + 每轮元组 ✅）。

        语义要点 ✅（与 CPython 一致 ✅）：
        - 非精确 dict（子类/自定义 mapping ✅）走通用路径 ✅（`items()` + 迭代 ✅）；
        - 迭代中**尺寸变化** -> `RuntimeError: dictionary changed size during iteration` ✅；
        - 元素不是二元组 -> `ValueError` ✅（与解包报错同义 ✅）。
        形态不匹配返回 False ✅（退回通用 for ✅）。
        """
        iterable = node.kids[1]
        if iterable is None or iterable.kind != "call" or iterable.get("keywords"):
            return False
        func = iterable.kids[0] if iterable.kids else None
        if func is None or func.kind != "attr" or func.get("attr") != "items":
            return False
        if len(iterable.kids) != 1:
            return False
        target = node.kids[0]
        if target.kind != "tuple" or len(target.kids) != 2:
            return False
        first, second = target.kids
        if first is None or second is None or first.kind != "name" or second.kind != "name":
            return False
        d = self.emit_expr(func.kids[0])
        self.emit_attr_name(func)
        it = self.new_helper()
        item = self.new_tmp()
        ktmp = self.new_tmp()
        vtmp = self.new_tmp()
        fast = self.new_int_helper()
        posv = self.new_int64_helper()
        before = self.new_int64_helper()
        depth_var, broke_var = self.begin_loop()
        self.emit(fast + " = PyDict_CheckExact(" + d + ");")
        self.emit(posv + " = 0;")
        self.emit(before + " = " + fast + " ? PyDict_GET_SIZE(" + d + ") : 0;")
        self.emit(it + " = NULL;")
        self.emit(item + " = NULL;")
        self.emit(ktmp + " = NULL;")
        self.emit(vtmp + " = NULL;")
        self.emit("while (1) {")
        self.emit("    if (" + fast + ") {")
        self.emit("        PyObject *crft_k, *crft_v;")
        self.emit("        if (!PyDict_Next(" + d + ", &" + posv + ", &crft_k, &crft_v)) break;")
        self.emit("        if (PyDict_GET_SIZE(" + d + ") != " + before + ") {")
        self.emit("            PyErr_SetString(PyExc_RuntimeError, \"dictionary changed size during iteration\");")
        self.emit("            goto crft_error;")
        self.emit("        }")
        self.emit("        " + ktmp + " = Py_NewRef(crft_k);")
        self.emit("        " + vtmp + " = Py_NewRef(crft_v);")
        self.emit("    } else {")
        self.emit("        if (" + it + " == NULL) {")
        self.emit("            PyObject *crft_pairs = PyObject_CallMethodNoArgs(" + d + ", " + self.attr_ref(func) + ");")
        self.emit("            if (crft_pairs == NULL) goto crft_error;")
        self.emit("            " + it + " = PyObject_GetIter(crft_pairs);")
        self.emit("            Py_DECREF(crft_pairs);")
        self.emit("            if (" + it + " == NULL) goto crft_error;")
        self.emit("        }")
        self.emit("        " + item + " = PyIter_Next(" + it + ");")
        self.emit("        if (" + item + " == NULL) {")
        self.emit("            if (PyErr_Occurred()) goto crft_error;")
        self.emit("            break;")
        self.emit("        }")
        self.emit("        if (!PyTuple_Check(" + item + ") || PyTuple_GET_SIZE(" + item + ") != 2) {")
        self.emit("            PyErr_SetString(PyExc_ValueError, \"not enough values to unpack (expected 2, got 1)\");")
        self.emit("            Py_DECREF(" + item + ");")
        self.emit("            " + item + " = NULL;")
        self.emit("            goto crft_error;")
        self.emit("        }")
        self.emit("        " + ktmp + " = Py_NewRef(PyTuple_GET_ITEM(" + item + ", 0));")
        self.emit("        " + vtmp + " = Py_NewRef(PyTuple_GET_ITEM(" + item + ", 1));")
        self.emit("        Py_DECREF(" + item + ");")
        self.emit("        " + item + " = NULL;")
        self.emit("    }")
        self.emit_assign(first, ktmp)
        self.emit_assign(second, vtmp)
        for stmt in node.get("body", []):
            self.emit_stmt(stmt)
        self.emit("    ")
        self.end_loop_body()
        self.emit("}")
        self.emit("Py_XDECREF(" + it + ");")
        self.emit(it + " = NULL;")
        self.end_loop(broke_var, node.get("orelse", []))
        return True

    def _enumerate_args(self, node):
        """`enumerate(seq[, 常量 start])` ✅ -> (seq_ir, start) ✅；否则 None ✅。"""
        if node is None or node.kind != "call" or node.get("keywords"):
            return None
        if not node.kids:
            return None
        func = node.kids[0]
        if func.kind != "name" or func.get("id") != "enumerate":
            return None
        if not self.node_is_builtin(func):
            return None
        args = node.kids[1:]
        if any(arg is not None and arg.kind == "starred" for arg in args):
            return None
        if len(args) not in (1, 2):
            return None
        start = 0
        if len(args) == 2:
            const = args[1]
            if const.kind != "const":
                return None
            value = const.get("value")
            if not isinstance(value, int) or isinstance(value, bool):
                return None
            start = value
        return args[0], start

    def emit_enumerate_loop(self, node, enum_args) -> bool:
        """**`for i, x in enumerate(seq)`** ✅ —— 省掉 enumerate 对象 + 每轮元组分配 ✅。

        返回 False 表示目标形态不支持 ✅（退回通用路径 ✅）。
        """
        seq, start = enum_args
        target = node.kids[0]
        if target.kind != "tuple" or len(target.kids) != 2:
            return False
        first, second = target.kids
        if first is None or second is None or first.kind != "name" or second.kind != "name":
            return False
        src = self.emit_expr(seq)
        it = self.new_helper()
        idxv = self.new_int64_helper()
        depth_var, broke_var = self.begin_loop()
        self.emit(it + " = PyObject_GetIter(" + src + ");")
        self.emit("if (" + it + " == NULL) goto crft_error;")
        self.emit(idxv + " = " + str(start) + ";")
        self.emit("while (1) {")
        item = self.new_tmp()
        index = self.new_tmp()
        self.emit("    " + item + " = PyIter_Next(" + it + ");")
        self.emit("    if (" + item + " == NULL) {")
        self.emit("        if (PyErr_Occurred()) goto crft_error;")
        self.emit("        break;")
        self.emit("    }")
        self.emit("    " + index + " = PyLong_FromLongLong(" + idxv + ");")
        self.emit("    if (" + index + " == NULL) { Py_DECREF(" + item + "); goto crft_error; }")
        self.emit("    " + idxv + " += 1;")
        self.emit_assign(first, index)
        self.emit_assign(second, item)
        for stmt in node.get("body", []):
            self.emit_stmt(stmt)
        self.emit("    ")
        self.end_loop_body()
        self.emit("}")
        self.emit("Py_DECREF(" + it + ");")
        self.emit(it + " = NULL;")
        self.end_loop(broke_var, node.get("orelse", []))
        return True

    def _const_slice(self, node):
        """**常量切片** ✅ -> (start, stop) ✅（必须是 `a:b` 且两端都是整型常量或缺省 ✅）。

        带 `step` 的（`x[::2]` ✅）返回 None ✅（交给通用路径 ✅）。
        """
        if node is None or node.kind != "slice":
            return None
        lower, upper, step = node.kids
        if step is not None:
            return None
        def _int_or_none(ir):
            if ir is None:
                return None
            if ir.kind != "const":
                return None
            value = ir.get("value")
            if isinstance(value, bool) or not isinstance(value, int):
                return None
            return value
        start = 0 if lower is None else _int_or_none(lower)
        # **缺省上限**：IR 用 None 表示"到结尾"，这里换成一个大数，发射处 clamp 到实际长度。
        # 以前这里先判 stop is None 再赋值，`s[2:]` 永远走不到快路径（下面那段是死代码）。
        stop = _OPEN_UPPER if upper is None else _int_or_none(upper)
        if start is None or stop is None:
            return None
        return int(start), int(stop)

    def emit_formatted(self, node, t) -> None:
        value = self.emit_expr(node.kids[0])
        conv = node.get("conversion", -1)
        if conv == 114:
            base = self.new_tmp()
            self.emit(base + " = PyObject_Repr(" + value + ");")
            self.emit("if (" + base + " == NULL) goto crft_error;")
        elif conv == 115:
            base = self.new_tmp()
            self.emit(base + " = PyObject_Str(" + value + ");")
            self.emit("if (" + base + " == NULL) goto crft_error;")
        elif conv == 97:
            base = self.new_tmp()
            self.emit(base + " = PyObject_ASCII(" + value + ");")
            self.emit("if (" + base + " == NULL) goto crft_error;")
        else:
            base = value
        spec = node.get("format_spec")
        if spec is None:
            if conv == -1:
                # 无转换无格式 ✅ -> **`format(value, "")`** ✅（走 `__format__` ✅ —— 与 CPython 一致 ✅；
                # 用 `str()` 会漏掉自定义 `__format__` ✅）
                self.emit(t + " = PyObject_Format(" + base + ", NULL);")
            else:
                # `!r`/`!s`/`!a` 的结果已经是 str ✅ -> 空格式就是它本身 ✅（省一次 format ✅）
                self.emit(t + " = " + base + ";")
                self.emit(base + " = NULL;")
        elif spec.kind == "const" and isinstance(spec.get("value"), str):
            # **静态格式串** ✅（`:03d` 之类最常见 ✅）—— 直接走常量池 ✅，不建列表 ✅
            spec_piece = self.emit_const_piece(spec.get("value"))
            self.emit(t + " = crft_format(" + base + ", " + spec_piece + ");")
        else:
            spec_str = self.emit_expr(spec)
            self.emit(t + " = crft_format(" + base + ", " + spec_str + ");")
        self.emit("if (" + t + " == NULL) goto crft_error;")

    def _genexp_names(self, node) -> set:
        """收集生成器表达式里**读到的名字** ✅（不含它自己的目标 ✅）。"""
        out = set()

        def walk(ir_node):
            if ir_node is None or not hasattr(ir_node, "kind"):
                return
            if ir_node.kind == "name":
                out.add(ir_node.get("id"))
                return
            for kid in ir_node.kids:
                if isinstance(kid, tuple):
                    for item in kid:
                        if isinstance(item, list):
                            for sub in item:
                                walk(sub)
                        else:
                            walk(item)
                else:
                    walk(kid)

        walk(node.kids[0])
        targets = set()
        gens = node.kids[1:]
        # **最外层的可迭代对象在外层作用域求值** ✅ -> 它里面的名字不算"捕获" ✅
        for index, (target, iterable, ifs) in enumerate(gens):
            if index > 0:
                walk(iterable)
            for cond in ifs:
                walk(cond)
        for target, _iterable, _ifs in node.kids[1:]:
            names = []
            self._comp_target_names(target, names)
            targets.update(names)
        return out - targets

    def emit_genexp(self, node, t) -> None:
        """生成器表达式 ✅ —— **真惰性** ✅（产出一个真生成器对象 ✅）。

        **为什么用"合成源码"** ✅：C 层要自己实现生成器的状态机 ✅（暂停/恢复 ✅）工作量巨大 ✅；
        而 CPython 本来就支持生成器函数 ✅ —— 我们在**模块 init 里建出这个函数** ✅
        （`PyRun_String` ✅），调用点只把**最外层可迭代对象**传进去 ✅。
        Python 语义 ✅：最外层可迭代对象**立即求值** ✅，其余部分**惰性** ✅ —— 与真生成器表达式一致 ✅。
        """
        gens = node.kids[1:]
        if not gens:
            raise Unsupported("空生成器表达式")
        # **引用外层局部变量** ✅ -> 合不出来 ✅（合成函数是模块级的 ✅ 看不见函数局部 ✅）-> 整函数回退 ✅
        # **捕获外层局部** ✅ -> 合成函数多一个 `_crft_cells` 首参 ✅（用 partial 绑定 ✅）
        captured = set(self.genexp_captures.get(node.get("key")) or ())
        text = node.get("text") or {}
        elt_src = text.get("elt")
        gen_texts = text.get("gens") or []
        if not elt_src or len(gen_texts) != len(gens):
            raise Unsupported("生成器表达式缺少源码片段")
        name = "crft_gen_" + c_ident(self.func_name)
        index = 0
        while name in self.genexp_sources:
            index += 1
            name = "crft_gen_" + c_ident(self.func_name) + "_" + str(index)
        self.genexp_sources[name] = genexp_source(name, elt_src, gen_texts, captured)
        # **最外层可迭代对象立即求值** ✅
        first_iter = self.emit_expr(gens[0][1])
        helper = self.new_tmp()
        self.emit(helper + " = PyDict_GetItemString(crft_helper_ns, " + c_string(name) + ");")
        self.emit("if (" + helper + " == NULL) {")
        self.emit("    PyErr_SetString(PyExc_NameError, \"crft: generator helper missing\");")
        self.emit("    goto crft_error;")
        self.emit("}")
        if captured:
            if not self.cells_var:
                raise Unsupported("生成器表达式捕获了变量但没有 cell 字典")
            fmod = self.new_tmp()
            part = self.new_tmp()
            self.emit(fmod + " = PyImport_ImportModule(\"functools\");")
            self.emit("if (" + fmod + " == NULL) goto crft_error;")
            self.emit(part + " = PyObject_GetAttrString(" + fmod + ", \"partial\");")
            self.emit("Py_DECREF(" + fmod + ");")
            self.emit(fmod + " = NULL;")
            self.emit("if (" + part + " == NULL) goto crft_error;")
            self.emit(helper + " = PyObject_CallFunctionObjArgs(" + part + ", " + helper + ", " + self.cells_var + ", NULL);")
            self.emit("Py_DECREF(" + part + ");")
            self.emit(part + " = NULL;")
            self.emit("if (" + helper + " == NULL) goto crft_error;")
        self.emit(t + " = PyObject_CallOneArg(" + helper + ", " + first_iter + ");")
        self.emit("if (" + t + " == NULL) goto crft_error;")

    def comp_var(self, name: str):
        """推导式作用域里的名字 -> C 临时变量 ✅（由内向外找 ✅）。"""
        for scope in reversed(self.comp_scopes):
            if name in scope:
                return scope[name]
        return None

    def _comp_target_names(self, target, acc) -> None:
        """收集推导式目标里的名字 ✅（含元组解包 ✅）。"""
        if target is None:
            return
        if target.kind == "name":
            acc.append(target.get("id"))
            return
        if target.kind == "starred":
            self._comp_target_names(target.kids[0], acc)
            return
        for kid in target.kids:
            self._comp_target_names(kid, acc)

    def emit_comprehension(self, node, t, kind) -> None:
        """推导式 ✅ —— 支持**多生成器** / **元组解包** / **嵌套** ✅。

        **作用域** ✅：Python 3 的推导式有独立作用域 ✅ -> 目标名绑到**专用临时变量** ✅，
        读名字时由内向外查（见 comp_var ✅）—— 既不污染函数局部 ✅，
        也不会出现"元素表达式读到未赋值的局部变量" ✅（那会直接 SystemError ✅ 实测 ✅）。
        """
        kids = list(node.kids)
        offset = 2 if kind == "dictcomp" else 1
        gens = kids[offset:]
        if not gens:
            raise Unsupported("空推导式")
        names: list = []
        for target, _iterable, _ifs in gens:
            self._comp_target_names(target, names)
        if not names:
            raise Unsupported("推导式目标里没有名字")
        scope = {}
        for name in names:
            if name not in scope:
                scope[name] = self.new_tmp()
        # **最外层的可迭代对象在"外层作用域"求值** ✅ ——
        # `[x for x in x]` 里的第一个 x 是外层变量 ✅（先压作用域会读错 ✅）。
        self.emit("/* --- 推导式（独立作用域 ✅）--- */")
        src = self.emit_expr(gens[0][1])
        self.comp_scopes.append(scope)
        first_it = self.new_helper()
        self.emit(first_it + " = PyObject_GetIter(" + src + ");")
        self.emit("if (" + first_it + " == NULL) goto crft_error;")
        if kind == "dictcomp":
            self.emit(t + " = PyDict_New();")
        elif kind == "setcomp":
            self.emit(t + " = PySet_New(NULL);")
        else:
            self.emit(t + " = PyList_New(0);")
        self.emit("if (" + t + " == NULL) goto crft_error;")
        tmp_mark = self.tmp_index
        self.emit_comp_level(gens, 0, t, kind, kids, first_it)
        # **推导式内部的临时变量用完即放** ✅（否则每次执行泄漏 ✅）
        self.emit_tmp_cleanup(tmp_mark)
        self.comp_scopes.pop()

    def emit_comp_level(self, gens, index, t, kind, kids, iterator: str) -> None:
        """一层生成器 ✅ —— 多生成器就是**嵌套循环** ✅（后面的可以引用前面的目标 ✅）。"""
        target, _iterable, ifs = gens[index]
        # **本轮迭代的临时变量起点** ✅ —— 元素/条件的临时变量要**每轮释放** ✅
        # （函数级复用 ✅ -> 不释放就是每轮泄漏一个引用 ✅ 实测 ✅）
        mark = self.tmp_index
        self.emit("while (1) {")
        item = self.new_tmp()
        self.emit("    " + item + " = PyIter_Next(" + iterator + ");")
        self.emit("    if (" + item + " == NULL) { if (PyErr_Occurred()) goto crft_error; break; }")
        self.emit_assign(target, item)
        for cond_node in ifs:
            cond = self.emit_condition(cond_node)
            self.emit("    if (!(" + cond + ")) {")
            self.emit_tmp_cleanup(mark, "        ")
            self.emit("        continue;")
            self.emit("    }")
        if index + 1 < len(gens):
            src = self.emit_expr(gens[index + 1][1])
            inner = self.new_helper()
            self.emit("    " + inner + " = PyObject_GetIter(" + src + ");")
            self.emit("    if (" + inner + " == NULL) goto crft_error;")
            self.emit_comp_level(gens, index + 1, t, kind, kids, inner)
            self.emit("    Py_DECREF(" + inner + ");")
            self.emit("    " + inner + " = NULL;")
        elif kind == "dictcomp":
            k = self.emit_expr(kids[0])
            v = self.emit_expr(kids[1])
            self.emit("        if (PyDict_SetItem(" + t + ", " + k + ", " + v + ") < 0) goto crft_error;")
        else:
            elt = self.emit_expr(kids[0])
            if kind == "setcomp":
                self.emit("        if (PySet_Add(" + t + ", " + elt + ") < 0) goto crft_error;")
            else:
                self.emit("        if (PyList_Append(" + t + ", " + elt + ") < 0) goto crft_error;")
        self.emit_tmp_cleanup(mark, "    ")
        self.emit("}")
        if index == 0:
            self.emit("Py_DECREF(" + iterator + ");")
            self.emit(iterator + " = NULL;")

def target_attr(node) -> str:
    return node.get("attr")


def c_bytes_literal(data: bytes) -> str:
    """bytes 字面量 ✅（逐字节转义 ✅ —— 避免十六进制转义后面跟十六进制字符的歧义 ✅）。"""
    out = ["\""]
    for byte in data:
        out.append("\\x%02x" % byte)
    out.append("\"")
    return "".join(out)
