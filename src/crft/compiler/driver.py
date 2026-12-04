"""AOT 编译器驱动：源码模块 -> IR -> C -> .pyd ✅。

v1 的判定与生成都做**函数级** ✅：
    - 能 AOT 的函数 -> 生成原生函数 ✅；
    - 不能 AOT 的函数 -> 记下原因 ✅（后续做内嵌 code object 的函数级回退 ✅）。

模块级只支持**常量赋值**与 **import** ✅（其余 -> 整个模块回退 ✅）。
"""

from __future__ import annotations

import ast
import copy
import hashlib
import importlib
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from .. import platforms
from . import builder, ir
from .backend import codegen
from .backend.runtime import HEADER_NAME, RUNTIME_H
from .frontend.scope import Scope, analyze_function, module_bindings
from .frontend import subset
from .frontend.subset import Unsupported, check_class, check_function

# 编译器版本 ✅ —— 改动编译器时 ✅ 指纹要变 ✅（否则会复用旧产物 ✅ ✅）。
COMPILER_VERSION = "crft-aot-1"


@dataclass
class FunctionPlan:
    name: str
    supported: bool
    reason: str = ""


@dataclass
class ModuleCompile:
    module_name: str
    init_symbol: str
    c_source: str = ""
    functions: list = field(default_factory=list)
    plans: list = field(default_factory=list)
    fallback_code: dict = field(default_factory=dict)
    classes: list = field(default_factory=list)
    module_ok: bool = True
    module_reason: str = ""
    key_names: list = field(default_factory=list)
    module_gen: object = None
    # **常量池** ✅（模块级字面量只创建一次 ✅）
    consts: object = None
    # **元数据** ✅：函数 -> {doc, sig} ✅（保真到 .pyd 里 ✅）
    func_meta: dict = field(default_factory=dict)
    # **类 / 方法的元数据** ✅
    class_meta: dict = field(default_factory=dict)
    # **生成器表达式的辅助函数源码** ✅（名字 -> 源码 ✅，模块 init 里建出来 ✅）
    genexp_sources: dict = field(default_factory=dict)
    # **模块级装饰器** ✅（(名字, [装饰器表达式...]) ✅）
    decorated_functions: list = field(default_factory=list)
    # **源码路径** ✅（`__file__` 保真用 ✅ —— 编译期就知道 ✅）
    source_path: str = ""
    # **类级回退** ✅（[(顺序, 源码)] ✅）
    fallback_classes: list = field(default_factory=list)
    # **模块体控制流里的类** ✅（(行, 列) -> 源码 ✅）
    inline_class_sources: dict = field(default_factory=dict)
    # **函数里"捕获外层局部"的类** ✅（(行, 列) -> 工厂函数 ✅）
    class_factories: dict = field(default_factory=dict)
    # **类工厂需要的"晚绑定"名字** ✅（函数名 -> 名字集合 ✅ —— 要进 cell 字典 ✅）
    late_captures: dict = field(default_factory=dict)
    # **模块体每条语句结束的行数** ✅（类按源码位置插入用 ✅）
    body_marks: list = field(default_factory=list)
    # **模块级注解** ✅（`x: int` ✅ —— 要写进模块的 `__annotations__` ✅）
    module_annotations: list = field(default_factory=list)
    # **future 注解下的字符串形式** ✅（(名字, 注解源码) ✅）—— 保真 `__annotations__` ✅
    module_annotation_strings: list = field(default_factory=list)
    # **类的源码位置** ✅（(模块体第几条语句之后, 类名, 是否回退) ✅）
    class_order: list = field(default_factory=list)

    @property
    def supported_names(self) -> list:
        return [p.name for p in self.plans if p.supported]

    @property
    def fallback_names(self) -> list:
        return [p.name for p in self.plans if not p.supported]






def ir_node_params(names, defaults, params):
    """复制参数表并**前置 self** ✅（默认值右对齐 ✅ → 前面补 None ✅）。"""
    from . import ir

    return ir.node(
        "params",
        names=names,
        defaults=defaults,
        kwdefaults=list(params.get("kwdefaults", [])),
        kwonly=list(params.get("kwonly", [])),
        vararg=params.get("vararg"),
        kwarg=params.get("kwarg"),
    )

def _module_code_objects(source: str, filename: str) -> dict:
    """编译整个模块 ✅ 并取出顶层函数的 code object ✅（marshal 后的字节 ✅）。

    失败（编译错误 ✅）→ 返回空表 ✅（该模块整体回退 ✅）。
    """
    import marshal

    try:
        module_code = compile(source, filename, "exec")
    except Exception:  # noqa: BLE001 - 语法错误 ✅ 由上层处理 ✅
        return {}
    out: dict = {}
    for const in module_code.co_consts:
        if isinstance(const, type(module_code)) and const.co_name not in out:
            try:
                out[const.co_name] = marshal.dumps(const)
            except Exception:  # noqa: BLE001
                continue
    return out

def _compiler_source_digest() -> str:
    """**编译器自身的代码摘要** ✅ —— 改了编译器就该重编 ✅（#140 ✅）。

    `COMPILER_VERSION` 是**手写常量** ✅ —— 改代码忘了改它 ✅ 就会复用**旧的 .pyd** ✅
    （实测：命名空间清理之后重新构建 ✅ 探针拿到的还是旧产物 ✅ 报了一堆已经修好的"泄漏" ✅）。
    这里直接对**编译器包里的 .py** 取摘要 ✅ —— 改一个字节就变 ✅。
    """
    import hashlib as _hashlib

    root = Path(__file__).resolve().parent
    digest = _hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()


COMPILER_SOURCE_DIGEST = _compiler_source_digest()


def fingerprint_for(module_name: str, source: Path, options: str = "") -> str:
    """模块的编译指纹 ✅（增量编译的依据 ✅）。

    指纹 = 源码内容 ✅ + 编译器版本 ✅ + 解释器身份 ✅ + 选项 ✅
    → 任何一个变了都要重编 ✅ ✅。
    """
    import hashlib
    import sys

    digest = hashlib.sha256()
    digest.update(Path(source).read_bytes())
    digest.update(COMPILER_VERSION.encode("utf-8"))
    # **编译器代码摘要** ✅ —— 只改代码不改版本号也能让缓存失效 ✅（#140 ✅）
    digest.update(COMPILER_SOURCE_DIGEST.encode("utf-8"))
    digest.update(module_name.encode("utf-8"))
    digest.update(sys.version.encode("utf-8"))
    digest.update(sys.implementation.cache_tag.encode("utf-8"))
    digest.update(str(sys.flags.optimize).encode("utf-8"))
    digest.update(options.encode("utf-8"))
    return digest.hexdigest()


def init_symbol_for(module_name: str) -> str:
    """唯一的 init 符号 ✅（PyInit_<末段> 会被同名模块冲突 ✅ —— 用哈希 ✅）。"""
    digest = hashlib.sha1(module_name.encode("utf-8")).hexdigest()[:10]
    return "PyInit_crft_" + digest


def _literal_repr(node) -> str | None:
    """默认值的源码表示 ✅ —— 只接受**字面量** ✅（否则文本签名解析会失败 ✅）。"""
    try:
        value = ast.literal_eval(node)
    except (ValueError, SyntaxError):
        return None
    return repr(value)


def _text_signature(args: ast.arguments, module_level: bool = True) -> str:
    """生成 CPython 的 **__text_signature__** ✅（让 `inspect.signature` 可用 ✅）。

    约定 ✅：`$module` 表示模块级 C 函数 ✅（解析器据此跳过它 ✅）。
    """
    parts = []
    if module_level:
        parts.append("$module")
    else:
        # **方法** ✅：`$self` 是 CPython 的"这是绑定方法"标记 ✅ ——
        # 有它 inspect.signature(实例.方法) 才会把 self 去掉 ✅。
        parts.append("$self")
    positional = list(getattr(args, "posonlyargs", [])) + list(args.args)
    if not module_level and positional:
        # AST 里 self 是普通参数 ✅ -> 签名里由 `$self` 代表 ✅，这里跳过它 ✅
        # self 永远没有默认值 ✅ -> 只丢位置参数即可 ✅（defaults 保持右对齐 ✅）
        positional = positional[1:]
    defaults = list(args.defaults)
    pad = len(positional) - len(defaults)
    for index, arg in enumerate(positional):
        default_index = index - pad
        text = arg.arg
        if default_index >= 0:
            default = _literal_repr(defaults[default_index])
            if default is None:
                return ""  # 有非字面量默认值 ✅ -> 干脆不给签名 ✅（别给假的 ✅）
            text += "=" + default
        parts.append(text)
    if args.vararg is not None:
        parts.append("*" + args.vararg.arg)
    elif args.kwonlyargs:
        parts.append("*")
    for index, arg in enumerate(args.kwonlyargs):
        text = arg.arg
        default_node = args.kw_defaults[index]
        if default_node is not None:
            default = _literal_repr(default_node)
            if default is None:
                return ""
            text += "=" + default
        parts.append(text)
    if args.kwarg is not None:
        parts.append("**" + args.kwarg.arg)
    return "(" + ", ".join(parts) + ")"


def _doc_of(node) -> str:
    """原样取 docstring ✅（`clean=False` ✅ —— `__doc__` 就是原字符串 ✅）。"""
    try:
        return ast.get_docstring(node, clean=False) or ""
    except TypeError:
        return ""


def _source_segment(source: str, node, dedent: bool = False) -> str | None:
    """取一段源码 ✅（**带装饰器的函数要从装饰器那行开始** ✅）。

    为什么不用 `ast.get_source_segment` 直接了事 ✅：
    - FunctionDef 的 lineno 指向 `def` 那行 ✅ -> 装饰器会被漏掉 ✅
      -> 回退后函数**没有装饰器** ✅ -> 静默语义偏差 ✅；
    - 类方法在类体里**有缩进** ✅ -> 直接 exec 会 IndentationError ✅ -> 需要 dedent ✅。
    """
    if not source:
        return None
    lines = source.splitlines()
    decorators = getattr(node, "decorator_list", None) or []
    if decorators:
        start = min(d.lineno for d in decorators)
    else:
        start = node.lineno
    end = getattr(node, "end_lineno", None) or start
    text = chr(10).join(lines[start - 1:end])
    # **一律 dedent** ✅ —— 类方法/装饰器都有缩进 ✅；顶层代码 dedent 不改内容 ✅
    return textwrap.dedent(text).strip()


def _decorator_segment(source: str, node) -> str | None:
    """取**装饰器表达式本身** ✅（不含前导 `@` ✅ —— 运行期要的是表达式 ✅）。

    `Py_eval_input` 只接受**一个表达式** ✅ ——
    行切片会带上 `@` 与缩进 ✅ → IndentationError / SyntaxError ✅（实测 ✅）。
    """
    try:
        segment = ast.get_source_segment(source, node)
    except Exception:  # noqa: BLE001
        segment = None
    if not segment:
        segment = _source_segment(source, node)
        stripped = segment.lstrip()
        if stripped.startswith("@"):
            segment = stripped[1:]
    return textwrap.dedent(segment).strip()


def _own_sites(table: dict, func_node) -> dict:
    """**只留这个函数体里的站点**（表里的 key 是 `(行, 列)`）。

    为什么必须过滤：`inner_sites` / `lambda_captures` / `genexp_captures` 都是**模块级**的表，
    而 codegen 里"有内层 def/lambda/推导式就不做整数优化"的守卫是**按函数**成立的 ——
    以前整表传进去，于是**模块里任何一处有内嵌函数，全模块的整数优化全被关掉**（覆盖率损失很大）。
    """
    if not table or func_node is None:
        return {}
    own: set = set()
    for sub in ast.walk(func_node):
        lineno = getattr(sub, "lineno", None)
        if lineno is None:
            continue
        own.add((lineno, getattr(sub, "col_offset", 0)))
    return {key: value for key, value in table.items() if key in own}


def _int_safe(func_node, scope) -> set:
    """**哪些局部可以只用 int64 表示** ✅（intflow 分析 ✅ —— 出任何问题都返回空集 ✅）。"""
    try:
        # **函数里定义类** ✅ -> 一律不优化 ✅：类工厂/类体会以**对象**形式间接访问局部 ✅，
        # 只留 C 值会让它们看到旧值 ✅（实测：局部类测试崩溃 ✅）。
        import ast as _ast

        for sub in _ast.walk(func_node):
            if isinstance(sub, _ast.ClassDef):
                return set()
        from .intflow import analyze_int_locals

        # **参数也参与**（第 25 轮）：codegen 会给他们发入口守卫（只认精确 int 且装得进 int64），
        # 非整数实参自动退回装箱。前置条件（复合赋值的 C 值路径）已在第 24 轮补上。
        return set(analyze_int_locals(func_node, scope.locals_, allow_params=True)["safe"])
    except Exception:  # noqa: BLE001 - 分析失败就不优化 ✅ 绝不能影响正确性 ✅
        return set()


# **单个函数的 C 代码上限** ✅ —— 超过就回退 ✅（MSVC 对超大函数极慢 ✅ 实测 ✅）
MAX_FUNCTION_C_BYTES = 120 * 1024


def _str_safe(func_node) -> set:
    """**"肯定是字符串"的局部** ✅ —— 只用于 `s = s + t` 的原地追加特化 ✅。

    判定（保守 ✅）：**第一次赋值是字符串字面量** ✅，且之后每次赋值都是 `x = x + ...` ✅。
    这样 `PyUnicode_Append` 的左值一定有 unicode ✅（它对非 unicode 左值会报内部错误 ✅ 实测 ✅）。
    """
    import ast as _ast

    first_literal = set()
    other_assign = set()
    self_add = set()
    for sub in _ast.walk(func_node):
        if isinstance(sub, _ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], _ast.Name):
            name = sub.targets[0].id
            if isinstance(sub.value, _ast.Constant) and isinstance(sub.value.value, str):
                first_literal.add(name)
            elif (
                isinstance(sub.value, _ast.BinOp)
                and isinstance(sub.value.op, _ast.Add)
                and isinstance(sub.value.left, _ast.Name)
                and sub.value.left.id == name
            ):
                self_add.add(name)
            else:
                other_assign.add(name)
        elif isinstance(sub, _ast.AugAssign) and isinstance(sub.target, _ast.Name):
            other_assign.add(sub.target.id)
    return (first_literal & self_add) - other_assign


#: **`await` 不能提升的位置**（短路/条件/推导式 —— 提升会改变求值时机）。
_AWAIT_HOIST_BLOCKED = (ast.BoolOp, ast.IfExp, ast.Lambda,
                        ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


_AWAIT_TEMP_IDS = {}


def _await_counter(func_node):
    # give hoisted temporaries per-function ids
    key = (getattr(func_node, 'lineno', 0), func_node.name)
    _AWAIT_TEMP_IDS.setdefault(key, iter(range(10000)))
    return _AWAIT_TEMP_IDS[key]


def _hoist_awaits(func_node, counter) -> None:
    """把表达式里的 `await` **提升成"整句 await"**（第 55 轮）。

    协程只支持"整句 await"（`await f()` / `x = await f()` / `return await f()`）。
    但真实代码里 `return 1 + await f()`、`d = await a + await b` 很常见 ——
    与其在 codegen 里做"表达式内部挂起"，不如在 **AST 上做一次等价改写**：

    ```python
    1 + await f()      ->   _crft_aw0 = await f()
                            1 + _crft_aw0
    ```

    求值顺序被保住（提升语句按从左到右的顺序插在原语句之前）；短路/条件表达式里出现 `await`
    则**拒绝**（提升会无条件求值，语义就变了）-> 调用方回退。
    """

    def hoist_expr(node, blocked=False):
        if isinstance(node, ast.Await):
            if blocked:
            
                raise Unsupported("await 在短路/条件表达式里（提升会改变求值时机）")
            value = hoist_expr(node.value, blocked)
            name = "_crft_aw" + str(next(counter))
            pending.append(ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())],
                                       value=ast.Await(value=value)))
            return ast.Name(id=name, ctx=ast.Load())
        if isinstance(node, _AWAIT_HOIST_BLOCKED):
            blocked = True
        for field, value in ast.iter_fields(node):
            if isinstance(value, list):
                for index, item in enumerate(value):
                    if isinstance(item, ast.expr):
                        value[index] = hoist_expr(item, blocked)
            elif isinstance(value, ast.expr):
                setattr(node, field, hoist_expr(value, blocked))
        return node

    def hoist_block(stmts):
        out = []
        for stmt in stmts:
            if isinstance(stmt, ast.While) and any(isinstance(n, ast.Await) for n in ast.walk(stmt.test)):
                # `while <含 await 的条件>:` -> `while True:` + 每轮重新求值 + `if not c: break`
                # （第 56 轮）：条件是每轮都要重新算的，所以只能**在循环体内**求值。
                cond_name = "_crft_wc" + str(next(counter))
                pending.clear()
                new_test = hoist_expr(stmt.test)
                cond_pre = list(pending)
                body = list(cond_pre)
                body.append(ast.Assign(targets=[ast.Name(id=cond_name, ctx=ast.Store())], value=new_test))
                body.append(ast.If(
                    test=ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=cond_name, ctx=ast.Load())),
                    body=[ast.Break()],
                    orelse=[],
                ))
                body.extend(stmt.body)
                rewritten = ast.While(test=ast.Constant(value=True), body=body, orelse=[])
                ast.copy_location(rewritten, stmt)
                for child in body:
                    ast.copy_location(child, stmt)
                out.append(rewritten)
                continue
            pending.clear()
            for field, value in ast.iter_fields(stmt):
                if isinstance(value, list):
                    for index, item in enumerate(value):
                        if isinstance(item, ast.expr):
                            value[index] = hoist_expr(item)
                elif isinstance(value, ast.expr):
                    setattr(stmt, field, hoist_expr(value))
            out.extend(pending)
            out.append(stmt)
            for field in ("body", "orelse", "finalbody"):
                sub = getattr(stmt, field, None)
                if isinstance(sub, list) and sub:
                    setattr(stmt, field, hoist_block(sub))
            for handler in getattr(stmt, "handlers", []) or []:
                handler.body = hoist_block(handler.body)
        return out

    pending = []
    func_node.body = hoist_block(func_node.body)

def _lower_async_with(func_node, counter) -> None:
    """把 `async with` **降级成等价的 try/except + 两段 await**（第 57 轮）。

    为什么要降级：`async with` 的"退出"要 `await mgr.__aexit__(...)`，而异常路径在我们的实现里
    走的是**错误分派**（`crft_error:` 里的 switch）—— 在分派块里挂起会 `goto` 进 switch 内部，
    `crft_ti` / 异常三元组都是未初始化的（与第 43/46 轮同源的坑）。

    所以改成"**异常先只记下来，退出在正常路径上 await**"：

    ```python
    async with mgr as x:        ->   _m = mgr
        <body>                       x = await _m.__aenter__()
                                     _exc = None
                                     try:
                                         <body>
                                     except BaseException as _e:
                                         _exc = _e
                                     if _exc is None:
                                         await _m.__aexit__(None, None, None)
                                     else:
                                         _sup = await _m.__aexit__(type(_exc), _exc, _exc.__traceback__)
                                         if not _sup:
                                             raise _exc
    ```

    形状限制（不满足就回退，语义优先）：循环体里不能有 `return` / `break` / `continue`
    —— 那些路径在等价改写里会跳过 `__aexit__`（CPython 是会调用的）。
    """

    def has_jump_in_body(body) -> bool:
        for stmt in body:
            if isinstance(stmt, (ast.Return, ast.Break, ast.Continue)):
                return True
            for field in ("body", "orelse", "finalbody"):
                sub = getattr(stmt, field, None)
                if isinstance(sub, list) and sub and has_jump_in_body(sub):
                    return True
            for inner in getattr(stmt, "handlers", []) or []:
                if has_jump_in_body(inner.body):
                    return True
        return False

    def walk_block(stmts):
        out = []
        for stmt in stmts:
            if isinstance(stmt, ast.AsyncWith):
                out.extend(_lower_one(stmt))
                continue
            for field in ("body", "orelse", "finalbody"):
                sub = getattr(stmt, field, None)
                if isinstance(sub, list) and sub:
                    setattr(stmt, field, walk_block(sub))
            for handler in getattr(stmt, "handlers", []) or []:
                handler.body = walk_block(handler.body)
            out.append(stmt)
        return out

    def _lower_one(stmt: ast.AsyncWith):
        item = stmt.items[0]
        mgr = "_crft_awm" + str(next(counter))
        exc = "_crft_awe" + str(next(counter))
        sup = "_crft_aws" + str(next(counter))
        err = "_crft_awx" + str(next(counter))
        if has_jump_in_body(stmt.body):
            raise Unsupported("async with 循环体里有 return/break/continue")
        pre = [ast.Assign(targets=[ast.Name(id=mgr, ctx=ast.Store())], value=item.context_expr)]
        enter = ast.Await(value=ast.Call(
            func=ast.Attribute(value=ast.Name(id=mgr, ctx=ast.Load()), attr="__aenter__", ctx=ast.Load()),
            args=[], keywords=[]))
        if item.optional_vars is not None:
            pre.append(ast.Assign(targets=[item.optional_vars], value=enter))
        else:
            pre.append(ast.Expr(value=enter))
        pre.append(ast.Assign(targets=[ast.Name(id=exc, ctx=ast.Store())], value=ast.Constant(value=None)))
        handler = ast.ExceptHandler(
            type=ast.Name(id="BaseException", ctx=ast.Load()),
            name=err,
            body=[ast.Assign(targets=[ast.Name(id=exc, ctx=ast.Store())],
                             value=ast.Name(id=err, ctx=ast.Load()))],
        )
        guard = ast.Try(body=list(stmt.body), handlers=[handler], orelse=[], finalbody=[])
        exit_args = [ast.Constant(value=None)] * 3
        normal = ast.Expr(value=ast.Await(value=ast.Call(
            func=ast.Attribute(value=ast.Name(id=mgr, ctx=ast.Load()), attr="__aexit__", ctx=ast.Load()),
            args=exit_args, keywords=[])))
        exit_exc = ast.Await(value=ast.Call(
            func=ast.Attribute(value=ast.Name(id=mgr, ctx=ast.Load()), attr="__aexit__", ctx=ast.Load()),
            args=[ast.Call(func=ast.Name(id="type", ctx=ast.Load()),
                           args=[ast.Name(id=exc, ctx=ast.Load())], keywords=[]),
                  ast.Name(id=exc, ctx=ast.Load()),
                  ast.Attribute(value=ast.Name(id=exc, ctx=ast.Load()), attr="__traceback__", ctx=ast.Load())],
            keywords=[]))
        tail = ast.If(
            test=ast.Compare(left=ast.Name(id=exc, ctx=ast.Load()),
                             ops=[ast.Is()], comparators=[ast.Constant(value=None)]),
            body=[normal],
            orelse=[
                ast.Assign(targets=[ast.Name(id=sup, ctx=ast.Store())], value=exit_exc),
                ast.If(test=ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=sup, ctx=ast.Load())),
                       body=[ast.Raise(exc=ast.Name(id=exc, ctx=ast.Load()), cause=None)],
                       orelse=[]),
            ],
        )
        return pre + [guard, tail]

    func_node.body = walk_block(func_node.body)
    ast.fix_missing_locations(func_node)

def _await_shape_supported(func_node) -> bool:
    """**`await` 允许的形状**（第 52 轮）：只支持"整句就是 await"的三种形态。

    - `await f(...)`（结果丢弃）；
    - `x = await f(...)`（单个 Name 目标）；
    - `return await f(...)`。

    其它位置（比如 `y = 1 + await f()`）需要"表达式内部挂起 + 部分求值结果进结构体"，
    目前没有做 -> 返回 False，调用方回退（语义正确）。
    """
    bad = []

    def is_ok(stmt) -> bool:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Await):
            return True
        if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name) and isinstance(stmt.value, ast.Await)):
            return True
        if isinstance(stmt, ast.Return) and stmt.value is not None and isinstance(stmt.value, ast.Await):
            return True
        return False

    def nested_stmts(stmt):
        """复合语句里的语句列表（没有就返回空 —— 说明它是叶子语句）。"""
        out = []
        for field in ("body", "orelse", "finalbody"):
            sub = getattr(stmt, field, None)
            if isinstance(sub, list) and sub:
                out.extend(sub)
        for handler in getattr(stmt, "handlers", []) or []:
            out.extend(handler.body)
        return out

    def header_has_await(stmt) -> bool:
        """条件 / 迭代对象 / 上下文表达式里出现 `await` -> 不支持（那是表达式内部挂起）。"""
        for field in ("test", "iter", "items", "context_expr"):
            sub = getattr(stmt, field, None)
            if sub is None:
                continue
            if isinstance(sub, list):
                for item in sub:
                    if any(isinstance(n, ast.Await) for n in ast.walk(item)):
                        return True
            elif any(isinstance(n, ast.Await) for n in ast.walk(sub)):
                return True
        return False

    def walk_stmts(stmts):
        for stmt in stmts:
            if header_has_await(stmt):
                bad.append(stmt)
                continue
            children = nested_stmts(stmt)
            if children:
                walk_stmts(children)
                # 复合语句自己的**头部之外**不该再有 await（叶子语句规则在下面判）
                continue
            if any(isinstance(n, ast.Await) for n in ast.walk(stmt)) and not is_ok(stmt):
                bad.append(stmt)

    walk_stmts(func_node.body)
    return not bad

def _module_level_supported(stmt) -> bool:
    """**模块级语句** ✅ —— 以前只放"简单赋值 + import" ✅，结果**真实模块几乎全被拒** ✅
    （实测：标准库 20 个模块只有 2 个能过 ✅ —— `if`/`try`/`expr` 全是拦路虎 ✅）。

    现在 ✅：模块体走的是**和函数体同一套**生成器 ✅（`module_gen` ✅），
    支持的就该让它编 ✅；真不支持的自然会 `Unsupported` -> 退回整模块回退 ✅（语义不变 ✅）。
    """
    if isinstance(stmt, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr)):
        return True
    if isinstance(stmt, (ast.If, ast.Try, ast.With, ast.For, ast.While)):
        return True
    if isinstance(stmt, (ast.Assert, ast.Delete)):
        return True
    if isinstance(stmt, ast.Import):
        return True
    # **`from ... import ...`** ✅ —— 以前这一条不认 ✅ -> 整个模块回退 ✅（真实代码几乎都中招 ✅）
    if isinstance(stmt, ast.ImportFrom):
        # **`from m import *`** ✅ 已支持 ✅（模块级 ✅）
        return True
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return True
    # **类不进模块语句表** ✅ —— 调用方已经先跳过 ✅；
    # 类由 codegen 在建模块时单独生成 ✅（见 compile_module 的类段 ✅）。
    return False


def _rewrite_class_source(segment: str, captured) -> str:
    """把类源码里对捕获名的**读取**改写成 `_crft_cells["名字"]` ✅（晚绑定 ✅）。"""
    from .backend.codegen import _CellRewriter

    try:
        tree = ast.parse(segment)
        tree = _CellRewriter(captured).visit(tree)
        text = ast.unparse(ast.fix_missing_locations(tree))
    except Exception:  # noqa: BLE001 - 改写不了就回退 ✅
        return ""
    return text + chr(10)


def _bound_before(func_node, class_node) -> set:
    """**类定义那一刻已经绑定的名字** ✅（参数 + 之前赋过值的局部 ✅）。

    用行号做**保守**判断 ✅：只要有赋值语句在类定义之前 ✅ 就算"已绑定" ✅。
    """
    limit = getattr(class_node, "lineno", 0)
    # **参数** ✅（只算**本函数**的 ✅ —— 方法参数不算 ✅，实测踩过 ✅）
    bound: set = set()
    args = func_node.args
    for item in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
        bound.add(item.arg)
    for item in (args.vararg, args.kwarg):
        if item is not None:
            bound.add(item.arg)

    def walk(node) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                # **嵌套 def / class 的名字在它执行后就绑定了**（#400）：
                # `class Square(Shape)` 里的 `Shape` 是**前一个类**（同一个函数里）✅ ——
                # 旧口径跳过整个嵌套作用域 ✅ -> `Shape` 被当成都没绑定 ✅ -> cells 查找 KeyError ✅。
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    if getattr(child, "lineno", 0) < limit:
                        bound.add(child.name)
                continue  # **不进嵌套作用域** ✅
            if isinstance(child, ast.Name) and isinstance(child.ctx, (ast.Store, ast.Del)):
                if getattr(child, "lineno", 0) < limit:
                    bound.add(child.id)
            elif isinstance(child, (ast.Import, ast.ImportFrom)):
                # **import 也算绑定**（#400 dunder fuzz 逮到）：
                # `def f(): import abc; class Shape(abc.ABC): ...` ——
                # 旧口径只认 `Name` 的 Store ✅，`import abc` 不算 ✅ -> 类工厂以为 `abc` 是晚绑定 ✅
                # -> 生成 `_crft_cells['abc']` -> 运行期 `KeyError: 'abc'` ✅。
                if getattr(child, "lineno", 0) < limit:
                    for _alias in child.names:
                        if _alias.asname:
                            bound.add(_alias.asname)
                        elif isinstance(child, ast.Import):
                            bound.add(_alias.name.split(".")[0])
                        elif _alias.name != "*":
                            bound.add(_alias.name)
            walk(child)

    walk(func_node)
    return bound


def _deleted_locals(func_node) -> set:
    """**会被 `del` 的局部名** ✅（读它们时要检查 NULL ✅）。只算本层的 `del` ✅。"""
    names: set = set()
    for child in ast.walk(func_node):
        if not isinstance(child, ast.Delete):
            continue
        for target in child.targets:
            if isinstance(target, ast.Name):
                names.add(target.id)
    return names


def _param_names(func_node) -> set:
    """函数的形参名（入口即已绑定）。"""
    args = getattr(func_node, "args", None)
    if args is None:
        return set()
    names = {arg.arg for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs)}
    if args.vararg:
        names.add(args.vararg.arg)
    if args.kwarg:
        names.add(args.kwarg.arg)
    return names


def _maybe_unbound_locals(func_node, scope) -> set:
    """**读之前可能还没绑定**的局部名（#452）。

    背景：读局部前查 NULL 是正确性要求（#451），但**给每个读都查**会拖慢热路径（1.51× -> 1.47×）。
这里做一个**保守的向前数据流**：只把「至少有一处读发生在确定赋值之前」的名字交出来，
其余局部（形参、以及所有读都在确定赋值之后的）走快路径。

    保守原则：**拿不准就算未绑定**（多查一次只是慢一点，少查一次是错）。
    """
    locals_ = set(getattr(scope, "locals_", ()) or ())
    if not locals_ or not isinstance(func_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return set(locals_)  # 拿不准 -> 全都查（安全）
    unsafe: set = set()

    def check_reads(node, assigned: set) -> None:
        for child in ast.walk(node):
            if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load) and child.id in locals_:
                if child.id not in assigned:
                    unsafe.add(child.id)

    def bind_target(target, assigned: set) -> None:
        if isinstance(target, ast.Name):
            assigned.add(target.id)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for elt in target.elts:
                bind_target(elt, assigned)
        elif isinstance(target, ast.Starred):
            bind_target(target.value, assigned)
        elif isinstance(target, (ast.Attribute, ast.Subscript)):
            check_reads(target, assigned)

    def flow(stmts, assigned: set) -> set:
        cur = set(assigned)
        for stmt in stmts:
            cur = flow_stmt(stmt, cur)
        return cur

    def flow_stmt(stmt, cur: set) -> set:
        if isinstance(stmt, ast.Assign):
            check_reads(stmt.value, cur)
            for target in stmt.targets:
                bind_target(target, cur)
            return cur
        if isinstance(stmt, ast.AugAssign):
            # 复合赋值**先读目标** -> 目标必须在读前已绑定
            check_reads(stmt.value, cur)
            if isinstance(stmt.target, ast.Name) and stmt.target.id in locals_:
                if stmt.target.id not in cur:
                    unsafe.add(stmt.target.id)
                cur.add(stmt.target.id)
            else:
                bind_target(stmt.target, cur)
            return cur
        if isinstance(stmt, ast.AnnAssign):
            if stmt.value is not None:
                check_reads(stmt.value, cur)
                bind_target(stmt.target, cur)
            return cur
        if isinstance(stmt, ast.If):
            check_reads(stmt.test, cur)
            inside = flow(stmt.body, cur)
            other = flow(stmt.orelse, cur) if stmt.orelse else cur
            return inside & other
        if isinstance(stmt, ast.While):
            check_reads(stmt.test, cur)
            flow(stmt.body, cur)
            flow(stmt.orelse, cur)
            return cur  # 循环体可能一次都不跑
        if isinstance(stmt, ast.For) or isinstance(stmt, ast.AsyncFor):
            check_reads(stmt.iter, cur)
            inner = set(cur)
            bind_target(stmt.target, inner)
            flow(stmt.body, inner)
            flow(stmt.orelse, cur)
            return cur  # 循环体可能一次都不跑（目标也就不绑定）
        if isinstance(stmt, ast.With) or isinstance(stmt, ast.AsyncWith):
            for item in stmt.items:
                check_reads(item.context_expr, cur)
                if item.optional_vars is not None:
                    bind_target(item.optional_vars, cur)
            return flow(stmt.body, cur)
        if isinstance(stmt, ast.Try) or type(stmt).__name__ == 'TryStar':
            body_out = flow(stmt.body, cur)
            else_out = flow(stmt.orelse, body_out) if stmt.orelse else body_out
            for handler in stmt.handlers:
                inner = set(cur)  # **handler 从 try 之前的状态开始**（保守）
                if handler.type is not None:
                    check_reads(handler.type, inner)
                    if getattr(handler, 'name', None):
                        inner.add(handler.name)
                flow(handler.body, inner)
            return flow(stmt.finalbody, else_out & cur)
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in stmt.decorator_list:
                check_reads(dec, cur)
            for default in list(stmt.args.defaults) + [d for d in stmt.args.kw_defaults if d is not None]:
                check_reads(default, cur)
            cur.add(stmt.name)
            return cur
        if isinstance(stmt, ast.ClassDef):
            for dec in stmt.decorator_list:
                check_reads(dec, cur)
            for base in stmt.bases:
                check_reads(base, cur)
            for keyword in stmt.keywords:
                check_reads(keyword.value, cur)
            cur.add(stmt.name)
            return cur
        if isinstance(stmt, ast.Delete):
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    cur.discard(target.id)
                    unsafe.add(target.id)
                else:
                    check_reads(target, cur)
            return cur
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            for alias in stmt.names:
                cur.add(alias.asname or alias.name.split('.')[0])
            return cur
        if isinstance(stmt, ast.Raise):
            if stmt.exc is not None:
                check_reads(stmt.exc, cur)
            if stmt.cause is not None:
                check_reads(stmt.cause, cur)
            return cur
        if isinstance(stmt, ast.Expr):
            check_reads(stmt.value, cur)
            return cur
        if isinstance(stmt, ast.Return):
            if stmt.value is not None:
                check_reads(stmt.value, cur)
            return cur
        # 其它语句（pass/break/continue/assert/global/nonlocal/match ✅）
        for child in ast.iter_child_nodes(stmt):
            check_reads(child, cur)
        return cur

    flow(func_node.body, set(_param_names(func_node)))
    return unsafe & locals_


def _nested_defs(func_node) -> list:
    """收集 `func_node` 里**直接属于它**的嵌套 def ✅（可以夹在 if/for/with/try 里 ✅，
    但不进更深一层的 def/lambda/class ✅ —— 那些归它们自己的父函数 ✅）。"""
    found: list = []

    def walk(node) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef):
                found.append(child)
            elif isinstance(child, (ast.Lambda, ast.ClassDef, ast.AsyncFunctionDef)):
                continue
            else:
                walk(child)

    walk(func_node)
    return found


def compile_module(path: Path, module_name: str | None = None, const_pool: bool = True) -> ModuleCompile:
    """把一个 Python 模块编译成 C ✅（函数级判定 ✅）。

    **绝不把异常抛给调用方** ✅ —— 编译器再怎么样也不能**崩掉构建** ✅：
    任何没预料到的异常都变成"模块级回退" ✅，并在 reason 里标明是**内部错误** ✅（方便报 bug ✅）。
    """
    try:
        return _compile_module(path, module_name, const_pool)
    except Unsupported as exc:
        return ModuleCompile(
            module_name=module_name or Path(path).stem,
            init_symbol=init_symbol_for(module_name or Path(path).stem),
            module_ok=False,
            module_reason="未支持：" + exc.reason,
            source_path=str(path),
        )
    except Exception as exc:  # noqa: BLE001 - 编译器内部的任何异常都要降级 ✅
        return ModuleCompile(
            module_name=module_name or Path(path).stem,
            init_symbol=init_symbol_for(module_name or Path(path).stem),
            module_ok=False,
            module_reason="内部错误（请报 bug）：" + type(exc).__name__ + ": " + str(exc)[:120],
            source_path=str(path),
        )


def _compile_module(path: Path, module_name: str | None = None, const_pool: bool = True) -> ModuleCompile:
    """真正的编译实现 ✅（异常由 `compile_module` 兜底 ✅）。"""
    path = Path(path)
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (UnicodeDecodeError, SyntaxError, ValueError) as exc:
        # **读不出来/解析不了** ✅ -> 明确的模块级回退 ✅（不能把异常抛给调用方 ✅）
        return ModuleCompile(
            module_name=module_name or path.stem,
            init_symbol=init_symbol_for(module_name or path.stem),
            module_ok=False,
            # **说清是编码问题还是语法问题**，并把行号带上（否则用户只能干瞪眼）
            module_reason=(
                ("源码不是合法 UTF-8：" if isinstance(exc, UnicodeDecodeError) else "源码有语法错误：")
                + type(exc).__name__
                + ((" 第 " + str(exc.lineno) + " 行：" + str(exc.msg)) if isinstance(exc, SyntaxError) and exc.lineno else "")
            ),
        )
    module_name = module_name or path.stem
    result = ModuleCompile(
        module_name=module_name,
        init_symbol=init_symbol_for(module_name),
        source_path=str(path),
    )

    # --- 模块级语句 ✅ ---
    module_stmts = []
    # **模块体的“源码顺序”清单** ✅：`(kind, node)` ✅ —— kind 为 stmt / def ✅。
    # 顶层 def 以前完全不进模块体（AOT 函数在 init 里统一挂好 ✅、回退函数在模块体之后 exec ✅）——
    # 这样模块体里**调用回退函数会 NameError** ✅（实测：模块级 `VALUES = list(gen())` ✅）。
    # 现在 def 在清单里占位 ✅ -> 回退 def 在**源码位置** exec ✅（见下面的 fallback_def IR ✅）。
    module_body_plan: list = []
    # **类的源码位置** ✅ —— 类必须**按源码顺序**创建 ✅（`csv.py` 那种
    # `register_dialect('excel', excel)` 就在模块体里用到了类 ✅）。
    class_order: list = []
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef):
            # **类按源码位置插进模块体** ✅（前面已经执行了 len(module_body_plan) 条语句 ✅）
            class_order.append((len(module_body_plan), stmt.name, False))
            continue
        if isinstance(stmt, ast.AsyncFunctionDef):
            # **没 `await` 的 `async def` 现在能编译**（第 50 轮，`CRFT_ASYNC=1`）：
            # 语义上就是一个"一次性生成器"—— 复用生成器状态机，`return x` 走 `StopIteration(x)`，
            # 也就是协程协议本身。带 `await` 的仍然按源码回退（挂起/恢复要驱动子 awaitable）。
            if subset.async_enabled():
                if any(isinstance(_n, (ast.Yield, ast.YieldFrom)) for _n in ast.walk(stmt)):
                    module_body_plan.append(("exec", stmt, _source_segment(source, stmt, dedent=True)))
                    continue
                # `async with` 先降级成 try/except + 正常路径 await（第 57 轮）
                if any(isinstance(_n, ast.AsyncWith) for _n in ast.walk(stmt)):
                    try:
                        _lower_async_with(stmt, _await_counter(stmt))
                    except Unsupported:
                        pass
            if subset.async_enabled() and not any(
                    isinstance(_n, (ast.Yield, ast.YieldFrom))
                    for _n in ast.walk(stmt)) and _await_shape_supported(stmt):
                module_body_plan.append(("def", stmt))
                continue
            # **模块级 async def** ✅：以前直接跳过 ✅ -> 运行期 `NameError: af is not defined` ✅（实测 ✅）。
            # 编译不了（async 状态机 ✅）但**可以按源码位置 exec** ✅。
            segment = _source_segment(source, stmt, dedent=True)
            if segment:
                result.fallback_code[stmt.name] = {
                    "source": segment,
                    "filename": str(path),
                    "order": stmt.lineno,
                }
                result.plans.append(FunctionPlan(stmt.name, False, "async 函数（回退成源码 ✅）"))
                module_body_plan.append(("def", stmt))
            else:
                result.module_ok = False
                result.module_reason = "模块级 async def 源码片段提取失败"
                return result
            continue
        if isinstance(stmt, ast.FunctionDef):
            module_body_plan.append(("def", stmt))
            continue
        if not _module_level_supported(stmt):
            # **单条语句回退** ✅：模块级语句的语义就是“在模块字典里执行它” ✅，
            # 所以不支持的语句可以**按源码位置执行整段源码** ✅ —— 不必拖垮整个模块 ✅
            # （典型：`type X = int` ✅ / 模块级 `match` ✅ / `async for` ✅）。
            segment = _source_segment(source, stmt, dedent=True)
            if segment:
                result.plans.append(FunctionPlan("<module stmt " + type(stmt).__name__ + ">", False,
                                                  "模块级语句回退（按源码执行）：" + type(stmt).__name__))
                module_body_plan.append(("exec", stmt, segment))
                continue
            result.module_ok = False
            result.module_reason = "模块级语句不支持：" + type(stmt).__name__
            return result
        if isinstance(stmt, ast.Expr):
            continue  # 文档字符串 ✅ —— 无需编译 ✅
        # **表达式层面的不支持** ✅（t-string ✅ / 少见的字面量 ✅）也会拖垮整个模块 ✅ ——
        # 先用 builder 试建一次 ✅：失败就按源码执行这一条 ✅（只回退这一条 ✅）。
        # **跳过含 def/class/lambda 的语句** ✅ —— 它们有自己的绑定路径 ✅
        # （控制流里的 def 走 mdef 回退 site ✅，不能整段 exec 掉 ✅）。
        _nested_scope = any(
            isinstance(_c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
            for _c in ast.walk(stmt)
        )
        if not _nested_scope:
            try:
                builder.build_stmt(stmt)
            except Unsupported:
                _segment = _source_segment(source, stmt, dedent=True)
                if _segment:
                    result.plans.append(FunctionPlan(
                        "<module stmt " + type(stmt).__name__ + ">", False,
                        "模块级语句回退（按源码执行）：" + type(stmt).__name__,
                    ))
                    module_body_plan.append(("exec", stmt, _segment))
                    continue
        module_stmts.append(stmt)
        module_body_plan.append(("stmt", stmt))

    # **就地 exec 的类** ✅ —— 两类 ✅：
    # 1. 模块体控制流里的类（`if cond: class C: ...` ✅）；
    # 2. **函数体里的类**（`def f(): class C: ...` ✅）—— 真实代码里非常多 ✅
    #    （`functools.cmp_to_key` ✅ / `csv.sniff` ✅ / `ctypes.CFUNCTYPE` ✅ ...）
    # 顶层类走"按源码位置创建" ✅，这两类走"就地 exec 源码" ✅（语义一致 ✅）。
    def _register_inline_class(node, scope=None, func_node=None) -> None:
        key = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
        if key in result.inline_class_sources or key in result.class_factories:
            return
        segment = _source_segment(source, node, dedent=True)
        if not segment:
            return
        if scope is not None:
            # **类体/方法引用了外层局部** ✅ -> 用**工厂函数** ✅：
            # 合成 `def _factory(捕获名...): <类源码>; return 类` ✅ 在模块 init 里 exec ✅，
            # 调用点带**实参**调用 ✅ —— 这样方法拿到的是**真闭包** ✅（语义与源码完全一致 ✅）。
            used = {
                sub.id for sub in ast.walk(node)
                if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load)
            }
            # **类体内自己绑定的名字不算捕获** ✅（#148 ✅ 实测 bug ✅）：
            # 方法里 `def make(self): def get(): ...; return get` ✅ ——
            # `get` 是**方法自己的局部** ✅，旧口径把它当外层捕获 ✅ -> 工厂源码把
            # `return get` 改写成 `_crft_cells['get']` ✅ -> 运行期 `KeyError: 'get'` ✅。
            # 口径 ✅：捕获集 = 读到的名字 - 类体内绑定的名字，再与**外层函数**的局部交集 ✅。
            _bound_in_class: set = set()
            for _sub in ast.walk(node):
                if isinstance(_sub, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    _bound_in_class.add(_sub.name)
                elif isinstance(_sub, ast.arg):
                    _bound_in_class.add(_sub.arg)
                elif isinstance(_sub, ast.Name) and isinstance(_sub.ctx, (ast.Store, ast.Del)):
                    _bound_in_class.add(_sub.id)
                elif isinstance(_sub, ast.ExceptHandler) and _sub.name:
                    _bound_in_class.add(_sub.name)
                elif isinstance(_sub, (ast.Global, ast.Nonlocal)):
                    _bound_in_class.update(_sub.names)
            # **类自己的名字**也是外层函数的局部** ✅（#154 差分 fuzz 逮到 ✅）：
            # 方法里写 `Local.tag` ✅ -> `Local` 是外层局部 ✅，类体内并没有绑定它 ✅
            # （绑定发生在类语句**之后** ✅），所以不能算"类体内自己绑定的名字" ✅；
            # 漏掉它会生成模块级方法直接引用 `Local` ✅ -> 运行期 `NameError` ✅。
            _self_ref = {node.name} if node.name in used else set()
            captured = sorted(((used - _bound_in_class) | _self_ref) & (scope.locals_ - {"__class__"}))
            if captured:
                # **类定义时还没赋值的捕获变量** ✅ -> 工厂会把它当实参传 NULL ✅ -> 段错误 ✅
                # （实测：`class Guard:` 在 `log = []` **之前** ✅ 方法里用 `log` ✅ —— 这正是
                #  真实代码最常见的写法 ✅）。这类先**明确回退** ✅（语义正确 ✅）。
                bound = _bound_before(func_node, node) if func_node is not None else set()
                late = [name for name in captured if name not in bound]
                if late:
                    # **晚绑定** ✅ —— 类定义时这些名字还没赋值（`class C:` 写在 `x = ...` 之前 ✅）。
                    # 做法 ✅：把类源码里对它们的**读取**改写成 `_crft_cells["名字"]` ✅，
                    # 工厂收 **cell 字典** 而不是值 ✅ -> 方法在**调用时**才取值 ✅（语义与闭包一致 ✅）。
                    rewritten = _rewrite_class_source(segment, captured)
                    if not rewritten:
                        return
                    factory = "_crft_cls_factory_" + str(len(result.class_factories))
                    body = chr(10).join("    " + line for line in rewritten.splitlines())
                    result.class_factories[key] = {
                        "name": factory,
                        "captured": sorted(captured),
                        "class_name": node.name,
                        "cells": True,
                        "source": (
                            "def " + factory + "(_crft_cells):" + chr(10)
                            + body + chr(10)
                            + "    return " + node.name + chr(10)
                        ),
                    }
                    if func_node is not None:
                        result.late_captures.setdefault(func_node.name, set()).update(captured)
                    return
                factory = "_crft_cls_factory_" + str(len(result.class_factories))
                body = chr(10).join("    " + line for line in segment.splitlines())
                # **类名要带 `<外层函数>.<locals>.`**（#415 ✅）：`@dataclass` 的 `__repr__` 用 `__qualname__` ✅，
                # 不修正就会显示 `_crft_cls_factory_0.<locals>.Point` ✅（源码是 `op_x.<locals>.Point` ✅）。
                _qname = (func_node.name + ".<locals>." + node.name) if func_node is not None else ""
                _qline = ("    " + node.name + ".__qualname__ = " + repr(_qname) + chr(10)) if _qname else ""
                result.class_factories[key] = {
                    "name": factory,
                    "captured": captured,
                    "class_name": node.name,
                    "source": (
                        "def " + factory + "(" + ", ".join(captured) + "):" + chr(10)
                        + body + chr(10)
                        + _qline
                        + "    return " + node.name + chr(10)
                    ),
                }
                return
        result.inline_class_sources[key] = segment

    for stmt in module_stmts:
        for sub in ast.walk(stmt):
            if isinstance(sub, ast.ClassDef):
                _register_inline_class(sub)


    # --- 模块级绑定的名字 ✅（= 函数里的模块全局 ✅）---
    # **与黄金模型共用同一实现** ✅ —— 否则两边判定会漂移 ✅ ✅
    # **模块自带的 dunder** ✅（`__file__` 我们在 init 里补上 ✅）—— 不认它们的话 ✅
    # 用到 `__file__` 的函数会被误判成"闭包捕获" ✅ 整函数回退 ✅。
    module_globals = module_bindings(tree) | {
        "__file__", "__name__", "__doc__", "__package__", "__loader__", "__spec__",
    }
    # **函数体里的类** ✅（要等 module_globals 算好才能做作用域分析 ✅）
    for stmt in tree.body:
        funcs = []
        if isinstance(stmt, ast.FunctionDef):
            funcs = [stmt]
        elif isinstance(stmt, ast.ClassDef):
            funcs = [e for e in stmt.body if isinstance(e, ast.FunctionDef)]
        for func_node in funcs:
            func_scope = analyze_function(func_node, module_globals)
            for sub in ast.walk(func_node):
                if isinstance(sub, ast.ClassDef) and sub is not func_node:
                    _register_inline_class(sub, func_scope, func_node)
    # **`from m import *`** ✅：那些名字在**编译期**就要知道 ✅（否则函数里用到会被当成闭包自由变量 ✅）。
    # 直接把模块导进来取 `__all__` / `dir()` ✅ —— 运行期本来也要导入它 ✅。
    for stmt in tree.body:
        if not isinstance(stmt, ast.ImportFrom):
            continue
        if not any(alias.name == "*" for alias in stmt.names):
            continue
        try:
            base = module_name.rpartition(".")[0]
            for _ in range(max(0, stmt.level - 1)):
                base = base.rpartition(".")[0]
            absolute = (base + "." + (stmt.module or "")) if stmt.module else base
            if stmt.level == 0:
                absolute = stmt.module or ""
            imported = importlib.import_module(absolute)
            exported = getattr(imported, "__all__", None)
            module_globals |= set(exported if exported is not None else dir(imported))
        except Exception:  # noqa: BLE001 - 导不进来就算了 ✅（运行期会自然报错 ✅）
            continue

    # --- 类槽位预扫 ✅（函数生成时就要知道"哪些类有哪些槽位"）---
    class_slots_map: dict = {}
    # **跨类直调表** ✅（类名 -> 方法名 -> C 函数名 ✅）：模块级函数也能直调已知类型的方法 ✅
    # （生成代码带 `Py_TYPE` 守卫 ✅ —— 子类/实例属性覆盖都退回通用路径 ✅）。
    global_class_methods: dict = {}
    for stmt in tree.body:
        if not isinstance(stmt, ast.ClassDef):
            continue
        # **继承的类不做槽位** ✅（布局是基类的 ✅ -> 按偏移读写会越界 ✅）
        if stmt.bases or getattr(stmt, "keywords", None):
            class_slots_map[stmt.name] = {}
            continue
        writes = set()
        for entry in stmt.body:
            if not isinstance(entry, ast.FunctionDef):
                continue
            for child in ast.walk(entry):
                if isinstance(child, ast.Assign):
                    targets = list(child.targets)
                elif isinstance(child, (ast.AugAssign, ast.AnnAssign)):
                    targets = [child.target]
                else:
                    continue
                for target in targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        writes.add(target.attr)
        # **类体里已经绑定过的名字不做槽位**（#388 差分 fuzz 逮到）：
        # 类创建时会把类体绑定（`length: int = -1` / `kind = "base"`）写进类型字典 ✅，
        # 那会**覆盖掉 PyMemberDef 描述符** ✅ -> Python 层的读写落到实例字典 ✅、
        # 而 AOT 快路径还在读结构体槽位 ✅ -> 同一个对象两种视图 ✅（@dataclass 的默认值字段必踩 ✅）。
        # 口径 ✅：这类字段一律走实例字典（与 CPython 一致 ✅），不进槽位 ✅。
        _class_bound: set = set()
        for _entry in stmt.body:
            if isinstance(_entry, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                _class_bound.add(_entry.name)
            elif isinstance(_entry, ast.Assign):
                for _target in _entry.targets:
                    if isinstance(_target, ast.Name):
                        _class_bound.add(_target.id)
            elif isinstance(_entry, ast.AnnAssign) and _entry.value is not None and isinstance(_entry.target, ast.Name):
                _class_bound.add(_entry.target.id)
        names = sorted(
            n for n in writes
            if n.isidentifier() and n not in ("self", "__class__") and n not in _class_bound
        )
        class_slots_map[stmt.name] = {name: index for index, name in enumerate(names)}

    # **类属性类型事实**（`self.child = Cls(...)` -> `Child`）：
    # 只在**槽位类**上做；同一属性在类内所有赋值点必须给同一个已知类，否则不给事实。
    # 读写都带 `Py_TYPE` 守卫 ✅ —— 猜错只是退回通用路径，不会错值。
    class_attr_types: dict = {}
    for stmt in tree.body:
        if not isinstance(stmt, ast.ClassDef) or not class_slots_map.get(stmt.name):
            continue
        slots = class_slots_map[stmt.name]
        seen: dict = {}
        conflict: set = set()
        for entry in stmt.body:
            if not isinstance(entry, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for child in ast.walk(entry):
                target = None
                value = None
                if isinstance(child, ast.Assign) and len(child.targets) == 1:
                    target, value = child.targets[0], child.value
                elif isinstance(child, ast.AnnAssign) and child.value is not None:
                    target, value = child.target, child.value
                if not isinstance(target, ast.Attribute):
                    continue
                if not isinstance(target.value, ast.Name) or target.value.id != "self":
                    continue
                if target.attr not in slots:
                    continue
                hit = None
                if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id in class_slots_map:
                    hit = value.func.id
                if hit is None:
                    conflict.add(target.attr)
                else:
                    seen.setdefault(target.attr, set()).add(hit)
        types = {
            attr: next(iter(classes))
            for attr, classes in seen.items()
            if attr not in conflict and len(classes) == 1
        }
        if types:
            class_attr_types[stmt.name] = types

    # **类级回退** ✅ —— 单个类不支持（继承 ✅ / 类体语句 ✅）不该拖垮整个模块 ✅：
    # 把类源码在模块 init 里 exec 一遍 ✅（语义与源码一致 ✅），其余函数照常 AOT ✅。
    fallback_classes: list = []
    class_names = {stmt.name for stmt in tree.body if isinstance(stmt, ast.ClassDef)}
    # **顺序风险** ✅：类在模块体之后创建 ✅ -> 若模块体里就用到类的名字 ✅ 顺序就错了 ✅
    # **不再需要"模块体引用类"的拦截** ✅ —— 类现在**按源码位置**创建 ✅

    # **模块级装饰器** ✅（名字 -> 装饰器表达式 ✅）
    decorated_functs: list = []

    # --- 闭包 ✅：函数里的嵌套 def ✅（cell 字典 + functools.partial ✅）---
    inner_gens: list = []
    # **哪些外层函数因为"嵌套 def 的默认值不是字面量"必须回退** ✅（#148 ✅）
    inner_default_blocked: dict = {}
    inner_sites: dict = {}
    inner_cells: dict = {}
    # **被内层 `nonlocal` 写过的名字** ✅（外层只住 cell 字典 ✅）
    inner_written: dict = {}
    # **模块级注解** ✅ —— `x: int` / `x: int = 1` 都要进**模块的 `__annotations__`** ✅。
    # 以前注解被直接丢掉 ✅（`x: int` 变成 `pass` ✅）-> 真实包的 `__annotations__` 少了内容 ✅
    # （实测：`pip._internal.cli.cmdoptions` ✅ 探针报"缺少 __annotations__/annotations" ✅）。
    # **`from __future__ import annotations`** ✅ -> 注解**不求值**（CPython 存字符串 ✅）——
    # 我们如果照常 exec ✅ 会在**模块体还没跑**的时候求值 ✅ -> 引用尚未导入的名字 ✅
    # -> `NameError: name '_t' is not defined` ✅（实测：`pip._vendor.requests.models` ✅）。
    # 这种模块**跳过注解求值** ✅（语义上注解本来也不该在这时候求值 ✅）。
    _future_annotations = any(
        isinstance(_stmt, ast.ImportFrom)
        and _stmt.module == "__future__"
        and any(_alias.name == "annotations" for _alias in _stmt.names)
        for _stmt in tree.body
    )
    module_annotations: list = []
    # **模块体控制流里的注解也算** ✅（`if TYPE_CHECKING:` 里一堆 `x: T` ✅ 实测 ✅）——
    # 但不能进嵌套函数/类 ✅（那是它们自己的注解 ✅）。
    _ann_nodes: list = []
    for _stmt in list(tree.body):
        _ann_nodes.append(_stmt)
        if isinstance(_stmt, (ast.If, ast.Try, ast.For, ast.While, ast.With)):
            for _sub in ast.walk(_stmt):
                if isinstance(_sub, ast.AnnAssign):
                    _ann_nodes.append(_sub)
    # **future 注解** ✅ -> `__annotations__` 里放**字符串** ✅（CPython 的 PEP 563 语义 ✅），
    # **不求值** ✅（求值会在模块体之前跑 ✅ -> NameError ✅）。
    module_annotation_strings: list = []
    if _future_annotations:
        for _stmt in _ann_nodes:
            if isinstance(_stmt, ast.AnnAssign) and isinstance(_stmt.target, ast.Name):
                try:
                    module_annotation_strings.append(
                        (_stmt.target.id, ast.unparse(_stmt.annotation))
                    )
                except Exception:  # noqa: BLE001
                    pass
    for _stmt in (_ann_nodes if not _future_annotations else []):
        if isinstance(_stmt, ast.AnnAssign) and isinstance(_stmt.target, ast.Name):
            try:
                module_annotations.append(
                    ast.unparse(_stmt.target) + ": " + ast.unparse(_stmt.annotation)
                )
            except Exception:  # noqa: BLE001 - 反解析失败就跳过注解 ✅ 不影响主流程 ✅
                pass
    # **模块级控制流里的 def 节点** ✅（它们的体里还可能再嵌套 ✅ —— 扫描要用 ✅）
    mdef_nodes: list = []
    # **扫描"谁里面可能有嵌套 def"** ✅ —— 顶层函数 ✅ 类方法 ✅
    # **以及模块级控制流里的 def** ✅（它们自己的体里也可能再嵌套 ✅ —— 实测踩过 ✅）
    _owners: list = []
    # **先把「模块级控制流里的 def」收进候选** ✅：它们的体里可能还有嵌套 def ✅，
    # 必须进 owner 队列 ✅（以前这个时机 `mdef_nodes` 还是空的 ✅ -> 嵌套 def 漏登记 ✅
    # -> codegen 报「嵌套定义（未登记）」✅）。
    for _mstmt in module_stmts:
        for _mchild in ast.walk(_mstmt):
            if isinstance(_mchild, ast.FunctionDef):
                mdef_nodes.append(_mchild)
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            _owners.append(stmt)
        elif isinstance(stmt, ast.ClassDef):
            _owners.extend(entry for entry in stmt.body if isinstance(entry, ast.FunctionDef))
    for _node in mdef_nodes:
        _owners.append(_node)
    # **递归收集所有嵌套 def** ✅：以前只看一层 ✅ -> `f` 里 `g` 里的 `h` 漏登记 ✅
    # -> codegen 报「嵌套定义（未登记）」✅（实测：`dataclasses.make_dataclass` ✅ /
    # `reprlib.recursive_repr` ✅ / `pydoc._url_handler` ✅）。
    _owner_keys: set = set()
    _owner_queue = list(_owners)
    while _owner_queue:
        _fn = _owner_queue.pop()
        _fn_key = (getattr(_fn, "lineno", 0), getattr(_fn, "col_offset", 0))
        if _fn_key in _owner_keys:
            continue
        _owner_keys.add(_fn_key)
        for _child in _nested_defs(_fn):
            if isinstance(_child, ast.FunctionDef):
                _owners.append(_child)
                _owner_queue.append(_child)

    if True:
        for func_node in _owners:
            outer = analyze_function(func_node, module_globals)
            # **受控流里包着的嵌套 def 也算** ✅（`if`/`for`/`with`/`try` 里面定义的 ✅）
            for child in _nested_defs(func_node):
                if not isinstance(child, ast.FunctionDef):
                    continue
                inner_scope = analyze_function(child, module_globals)
                # **跨层捕获** ✅：`f` 里 `g` 里 `h` 用 `f` 的变量 ✅ ——
                # `g` 已从 `f` 捕获的名字 ✅ 也要算进 `h` 的捕获 ✅（cell 字典有父链 ✅）。
                _outer_key = (getattr(func_node, "lineno", 0), getattr(func_node, "col_offset", 0))
                _outer_caps = set()
                if _outer_key in inner_sites:
                    _outer_caps = set(inner_sites[_outer_key].get("captures") or ())
                # 默认值表达式在**外层**求值，不算这个函数的闭包变量（#153 实测踩到：
                # `def make(j=i)` 里 `i` 只出现在默认值里，却被算成捕获 -> 外层没有 cell 字典 -> 整函数回退）。
                _body_only = copy.deepcopy(child)
                _body_only.args.defaults = []
                _body_only.args.kw_defaults = [None] * len(_body_only.args.kw_defaults)
                _body_scope = analyze_function(_body_only, module_globals)
                captured = (_body_scope.free & (outer.locals_ | _outer_caps))
                key = (getattr(child, "lineno", 0), getattr(child, "col_offset", 0))
                if key in inner_sites:
                    continue
                # **`nonlocal` 写回** ✅ / 更深嵌套 ✅ -> 暂不支持 ✅（回退 ✅ 语义仍对 ✅）
                writes = {sub.id for sub in ast.walk(child) if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store)}
                # **`nonlocal` 写回** ✅：内层会改外层变量 ✅ -> 这些名字在外层必须
                # **只住 cell 字典** ✅（否则外层读到的是**过期副本** ✅）。照常登记 ✅，
                # 并记下"被内层写过"的名字 ✅（外层生成时传 `cells_only` ✅）。
                written_back = writes & captured
                if written_back:
                    inner_written.setdefault(func_node.name, set()).update(written_back)
                # **更深嵌套** ✅：以前一律跳过 ✅（跨层捕获不支持 ✅）；
                # 现在 cell 字典有**父链** ✅ -> 任意层都能登记 ✅。
                # **默认值不是字面量的嵌套 def** ✅（#148 ✅ 实测崩溃 ✅）：
                # `for i in ...: def make(i=i): ...` ✅ —— 默认表达式要在**外层作用域**求值 ✅，
                # 而 AOT 的闭包 helper 是在**内层作用域**绑默认值 ✅ -> `i = i` 自引用 ✅
                # -> `PyNumber_Multiply(NULL, ...)` 访问违例 ✅（实测 ✅）。
                # 口径 ✅：默认值不是常量 ✅ -> 该 def 改为**按源码回退** ✅（语义正确 ✅）；
                # 若它还捕获了外层变量 ✅ -> 源码 exec 也拿不到闭包 ✅ -> 让**外层函数整函数回退** ✅。
                _pos_defaults = list(child.args.defaults)
                _kw_defaults = [d for d in child.args.kw_defaults if d is not None]
                _all_defaults = _pos_defaults + _kw_defaults
                # **默认值不是字面量的嵌套 def** ✅（#148 访问违例 / #153 改成 AOT ✅）：
                # CPython 在**def 语句处**（外层作用域）求值默认值 ✅，每个函数对象各自记住 ✅。
                # AOT 做法 ✅：def 语句处求值 ✅ -> 存进**这个 def 专属的小 cell 字典** ✅
                # （`\001parent` 挂到外层 cells ✅，所以捕获照旧能沿链找到 ✅）✅；
                # 内层 helper 的参数绑定在"缺省"时从 `_crft_cells["__dflt_k"]` 取 ✅ ——
                # 于是"循环里 `def f(x=x)`"每次拿到当次的值 ✅（不是共享同一个 ✅）。
                _default_exprs = []
                _default_cells = {}
                _nonconst = False
                for _idx, _node in enumerate(_all_defaults):
                    if isinstance(_node, ast.Constant):
                        continue
                    _nonconst = True
                    _pname = None
                    if _idx < len(_pos_defaults):
                        _arg_names = [a.arg for a in child.args.args]
                        _pos = len(_arg_names) - len(_pos_defaults) + _idx
                        if 0 <= _pos < len(_arg_names):
                            _pname = _arg_names[_pos]
                    else:
                        _kidx = _idx - len(_pos_defaults)
                        if 0 <= _kidx < len(child.args.kwonlyargs):
                            _pname = child.args.kwonlyargs[_kidx].arg
                    if not _pname:
                        break
                    _ckey = "__dflt_" + str(len(_default_exprs))
                    try:
                        _default_exprs.append((_ckey, builder.build_expr(_node)))
                    except Unsupported:
                        _nonconst = False
                        break
                    _default_cells[_pname] = _ckey
                if _nonconst and _default_exprs:
                    name = "_crft_inner_" + str(len(inner_sites))
                    child._crft_owner = func_node.name
                    inner_sites[key] = {
                        "name": name,
                        "def_name": child.name,
                        "captures": sorted(captured),
                        "default_exprs": _default_exprs,
                        "default_cells": _default_cells,
                        "decorators": [ast.unparse(_dec) for _dec in child.decorator_list],
                    "doc": ast.get_docstring(child, clean=False) or "",
                    "argnames": [
                        arg.arg
                        for arg in list(child.args.posonlyargs) + list(child.args.args) + list(child.args.kwonlyargs)
                        if arg.arg not in ("self", "cls")
                    ],
                    "simple_sig": child.args.vararg is None and child.args.kwarg is None,
                    "annotations": [
                        (arg.arg, ast.unparse(arg.annotation))
                        for arg in list(child.args.posonlyargs) + list(child.args.args) + list(child.args.kwonlyargs)
                        if arg.annotation is not None
                    ] + ([("return", ast.unparse(child.returns))] if child.returns is not None else []),
                        "doc": ast.get_docstring(child, clean=False) or "",
                        "argnames": [
                            arg.arg
                            for arg in list(child.args.posonlyargs) + list(child.args.args) + list(child.args.kwonlyargs)
                            if arg.arg not in ("self", "cls")
                        ],
                        "simple_sig": child.args.vararg is None and child.args.kwarg is None,
                        "annotations": [
                            (arg.arg, ast.unparse(arg.annotation))
                            for arg in list(child.args.posonlyargs) + list(child.args.args) + list(child.args.kwonlyargs)
                            if arg.annotation is not None
                        ] + ([("return", ast.unparse(child.returns))] if child.returns is not None else []),
                    }
                    inner_gens.append((name, child, captured))
                    continue
                name = "_crft_inner_" + str(len(inner_sites))
                child._crft_owner = func_node.name
                inner_sites[key] = {
                    "name": name,
                    "def_name": child.name,
                    "captures": sorted(captured),
                    "decorators": [ast.unparse(_dec) for _dec in child.decorator_list],
                    "doc": ast.get_docstring(child, clean=False) or "",
                    "argnames": [
                        arg.arg
                        for arg in list(child.args.posonlyargs) + list(child.args.args) + list(child.args.kwonlyargs)
                        if arg.arg not in ("self", "cls")
                    ],
                    "simple_sig": child.args.vararg is None and child.args.kwarg is None,
                    "annotations": [
                        (arg.arg, ast.unparse(arg.annotation))
                        for arg in list(child.args.posonlyargs) + list(child.args.args) + list(child.args.kwonlyargs)
                        if arg.annotation is not None
                    ] + ([("return", ast.unparse(child.returns))] if child.returns is not None else []),
                }
                inner_gens.append((name, child, captured))
    # **按"外层函数名"登记** ✅ —— 生成外层时要告诉它"哪些名字住进 cell 字典" ✅
    for _name, _node, _captured in inner_gens:
        owner = getattr(_node, "_crft_owner", None)
        if owner is None:
            continue
        inner_cells.setdefault(owner, set()).update(_captured)

    # **生成器表达式的捕获** ✅（(行, 列) -> 捕获的名字 ✅）——
    # 有捕获时合成函数多一个 `_crft_cells` 首参 ✅，用 `functools.partial` 绑上 ✅。
    genexp_captures: dict = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            genexp_funcs = [stmt]
        elif isinstance(stmt, ast.ClassDef):
            genexp_funcs = [e for e in stmt.body if isinstance(e, ast.FunctionDef)]
        else:
            continue
        for func_node in genexp_funcs:
            outer = analyze_function(func_node, module_globals)
            for child in ast.walk(func_node):
                if not isinstance(child, ast.GeneratorExp):
                    continue
                key = (getattr(child, "lineno", 0), getattr(child, "col_offset", 0))
                if key in genexp_captures:
                    continue
                targets = set()
                for gen in child.generators:
                    for sub in ast.walk(gen.target):
                        if isinstance(sub, ast.Name):
                            targets.add(sub.id)
                used = {sub.id for sub in ast.walk(child) if isinstance(sub, ast.Name)}
                captured = (used - targets) & outer.locals_
                if captured:
                    genexp_captures[key] = sorted(captured)
                    inner_cells.setdefault(func_node.name, set()).update(captured)

    # **类工厂的晚绑定名字 -> cell 字典** ✅（必须在建 gen 之前合并 ✅）
    for _owner, _names in result.late_captures.items():
        inner_cells.setdefault(_owner, set()).update(_names)

    # --- lambda ✅：先扫出来 ✅，编译成**模块级原生函数** ✅（使用点按名字取 ✅）---
    lambda_gens: list = []
    lambda_names: dict = {}
    lambda_captures: dict = {}
    # **模块级控制流里的 def** ✅（(行, 列) -> {内部名, 公开名} ✅）
    mdef_names: dict = {}
    # **全模块范围内的"函数名出现次数"** ✅（顶级 def ✅ + 控制流里的 def ✅）——
    # 同名一律不 AOT ✅（C 里会重复定义 ✅）。
    _public_counts: dict = {}
    for _stmt in tree.body:
        if isinstance(_stmt, ast.FunctionDef):
            _public_counts[_stmt.name] = _public_counts.get(_stmt.name, 0) + 1
    for _stmt in module_stmts:
        for _child in ast.walk(_stmt):
            if isinstance(_child, ast.FunctionDef):
                _public_counts[_child.name] = _public_counts.get(_child.name, 0) + 1
    # **没法编译的 lambda** ✅（外层函数用到它时必须回退 ✅ 不能静默 ✅）
    lambda_blocked: set = set()
    # **模块级的 lambda** ✅ —— 以前只扫函数/方法体 ✅ ->
    # `X = lambda v: ...` 这种模块级语句会 "lambda（未登记）" ✅ -> **整个模块**回退 ✅（实测 21 个 ✅）
    # **模块级控制流里的 `def`** ✅ —— `if cond: def f(): ...` 这种 ✅
    # 以前走到模块体生成就 "嵌套定义（未登记）" ✅ -> **整个模块**回退 ✅（实测 54 个 ✅）。
    # 做法与 lambda 一致 ✅：编成**模块级原生函数** ✅，在 def 语句处把**公开名**绑上去 ✅。
    for stmt in module_stmts:
        for child in ast.walk(stmt):
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            key = (getattr(child, "lineno", 0), getattr(child, "col_offset", 0))
            if key in mdef_names:
                continue
            # 控制流里的生成器/协程 -> 回退（第 59 轮）：生成器工厂住在 crft_methods，
            # mdef 查 crft_helper_ns 查不到 -> NameError: crft: module def missing；
            # 而装饰器也需要按源码位置安装。走源码 exec 两条都自然满足。
            if (isinstance(child, ast.FunctionDef)
                    and any(isinstance(_n, (ast.Yield, ast.YieldFrom)) for _n in ast.walk(child))):
                _gseg = _source_segment(source, child, dedent=True)
                if _gseg:
                    inner_sites[key] = {
                        "def_name": child.name,
                        "name": "",
                        "captures": [],
                        "fallback_source": _gseg,
                        "fallback_filename": str(path),
                    }
                    result.plans.append(FunctionPlan(child.name, False, "生成器（控制流里回退成源码）"))
                continue
            if isinstance(child, ast.AsyncFunctionDef):
                # **控制流里的 async def** ✅：编译不了 ✅ -> 登记回退 site ✅（在语句位置 exec ✅）。
                _segment = _source_segment(source, child, dedent=True)
                if _segment:
                    inner_sites[key] = {
                        "def_name": child.name,
                        "name": "",
                        "captures": [],
                        "fallback_source": _segment,
                        "fallback_filename": str(path),
                    }
                    result.plans.append(FunctionPlan(child.name, False, "async 函数（回退成源码 ✅）"))
                continue
            try:
                built = builder.build_function(child)
            except Unsupported as exc:
                # **这个 def 自己回退** ✅：在**语句位置** exec 源码 ✅（以前只记 plan ✅ ->
                # codegen 走到 funcdef 报“嵌套定义（未登记）” ✅ -> 整个模块回退 ✅）。
                segment = _source_segment(source, child, dedent=True)
                if segment:
                    inner_sites[key] = {
                        "def_name": child.name,
                        "name": "",
                        "captures": [],
                        "fallback_source": segment,
                        "fallback_filename": str(path),
                    }
                result.plans.append(FunctionPlan(child.name, False, exc.reason))
                continue
            # **控制流里的 def 不用这条规则** ✅ —— 它们的 C 名字是 `_crft_mdef_N`（唯一 ✅），
            # 不会撞名 ✅（实测：`if/else` 各定义一个 `run` ✅ 编译与运行都正确 ✅）。
            if False and _public_counts.get(child.name, 0) > 1:
                segment = _source_segment(source, child, dedent=True)
                if segment:
                    result.fallback_code[child.name + "#" + str(child.lineno)] = {
                        "source": segment,
                        "filename": str(path),
                        "order": child.lineno,
                    }
                    result.plans.append(FunctionPlan(child.name, False, "同名函数（按源码顺序回退 ✅）"))
                continue
            name = "_crft_mdef_" + str(len(mdef_names))
            mdef_names[key] = {"name": name, "public": child.name}
            mdef_nodes.append(child)
            lambda_names[key] = name
            lambda_captures[key] = []
            # **必须走 inner_gens（不是 lambda_gens）** ✅ —— lambda 的 gen 只把**参数**当局部 ✅，
            # 而这些是**完整函数** ✅，有局部变量/except-as 等等 ✅。
            # 以前放进 lambda_gens ✅ -> 局部变量没声明 ✅ -> `C2065 v_e 未声明` ✅
            # （实测：`pip._vendor.distlib.util` ✅）。
            inner_gens.append((name, child, set()))

    for stmt in module_stmts:
        for child in ast.walk(stmt):
            if not isinstance(child, ast.Lambda):
                continue
            key = (getattr(child, "lineno", 0), getattr(child, "col_offset", 0))
            if key in lambda_names:
                continue
            try:
                built = builder.build_lambda(child)
            except Unsupported as exc:
                result.plans.append(FunctionPlan("_crft_lambda_mod", False, exc.reason))
                continue
            name = "_crft_lambda_" + str(len(lambda_names))
            lambda_names[key] = name
            lambda_captures[key] = []
            lambda_gens.append((name, built, []))

    for stmt in tree.body:
        if not isinstance(stmt, (ast.FunctionDef, ast.ClassDef)):
            continue
        nodes = [stmt]
        if isinstance(stmt, ast.ClassDef):
            nodes = [entry for entry in stmt.body if isinstance(entry, ast.FunctionDef)]
        for func_node in nodes:
            for child in ast.walk(func_node):
                if not isinstance(child, ast.Lambda):
                    continue
                key = (getattr(child, "lineno", 0), getattr(child, "col_offset", 0))
                if key in lambda_names:
                    continue
                # **捕获检查** ✅：lambda 读到外层局部变量必须回退 ✅（否则会变成"看不见"→ NameError ✅）
                analysis = analyze_function(func_node, module_globals)
                params = builder.build_params(child.args)
                # **params 是 IR Node** ✅ -> 一律用 `.get` ✅（`params["vararg"]` 会 TypeError ✅ 实测 ✅）
                param_names = set(params.get("names", [])) | set(params.get("kwonly", []))
                if params.get("vararg"):
                    param_names.add(params.get("vararg"))
                if params.get("kwarg"):
                    param_names.add(params.get("kwarg"))
                used = {
                    sub.id for sub in ast.walk(child)
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Load)
                }
                captured = (used - param_names) & analysis.locals_
                name = "_crft_lambda_" + str(len(lambda_names))
                # **默认值不是常量**（#437 ✅）：lambda 的默认值在**定义处**求值 ✅，
                # 而我们给 lambda 生成的是**模块级函数** ✅ -> 定义处的局部变量它看不见 ✅
                # -> 默认值被丢掉 ✅ -> 调用时报 missing required argument ✅（实测 ✅）。
                # 语义优先：这种 lambda 不 AOT ✅（外层函数回退 ✅）。
                _lam_defaults = list(child.args.defaults) + [d for d in child.args.kw_defaults if d is not None]
                if any(not isinstance(d, ast.Constant) for d in _lam_defaults):
                    result.plans.append(FunctionPlan(name, False, "lambda 默认值不是常量（#437）"))
                    lambda_blocked.add(key)
                    continue
                try:
                    built = builder.build_lambda(child)
                except Unsupported as exc:
                    # **lambda 里遇到不支持的语法** ✅ -> 这个 lambda 回退 ✅（外层函数用到它会回退 ✅）
                    result.plans.append(FunctionPlan(name, False, exc.reason))
                    lambda_blocked.add(key)
                    continue
                lambda_names[key] = name
                # **捕获外层局部** ✅ -> 和嵌套 def 同一套 cell 机制 ✅
                lambda_gens.append((name, built, sorted(captured)))
                if captured:
                    lambda_captures[key] = sorted(captured)
                    inner_cells.setdefault(func_node.name, set()).update(captured)

    # --- 函数级判定 + 生成 ✅ ---
    key_names = []
    # **常量池** ✅ —— 整模块一个 ✅（常量只建一次 ✅，循环里只 INCREF ✅）
    # const_pool=False 只用于 **A/B 基准对照** ✅（产品路径永远开 ✅）
    consts = codegen.ConstantPool() if const_pool else None
    # **嵌套 def 也先生成** ✅（模块级原生函数 ✅；捕获的变量作为**隐藏首参** `_crft_cells` ✅）
    for inner_name, inner_node, inner_captured in inner_gens:
        try:
            inner_built = builder.build_function(inner_node)
        except Unsupported as exc:
            # **嵌套 def 里遇到不支持的语法** ✅ -> 只要这个 def 回退 ✅ **不能拖垮整个模块** ✅
            # （实测：嵌套的可调用体里有 `yield` 时以前会直接抛出去 ✅ -> 整个模块编译失败 ✅）
            result.plans.append(FunctionPlan(inner_name, False, exc.reason))
            continue
        raw_params = inner_built["params"]
        # **隐藏首参 = cell 字典** ✅（`functools.partial` 会把它绑在前面 ✅）——
        # 没有捕获时**不加** ✅（否则用户参数会错位 ✅ -> "missing required argument" ✅ 实测 ✅）
        _site_defaults = (inner_sites.get((getattr(inner_node, "lineno", 0), getattr(inner_node, "col_offset", 0))) or {})
        _needs_cells = bool(inner_captured) or bool(_site_defaults.get("default_exprs"))
        hidden = ["_crft_cells"] if _needs_cells else []
        # **默认值要跟着隐藏首参右对齐** ✅（#148 ✅ 实测 bug ✅）：
        # 隐藏首参插在最前面 ✅，`defaults` 却原样搬过来 ✅ -> 整表错位一格 ✅
        # （`def double(v=2)` 变成"`_crft_cells` 默认 2、`v` 没有默认" ✅ -> TypeError ✅）。
        _raw_defaults = list(raw_params.get("defaults") or [])
        _pad = len(hidden) + max(0, len(raw_params.get("names", [])) - len(_raw_defaults))
        inner_params = {
            "names": hidden + list(raw_params.get("names", [])),
            "defaults": [None] * _pad + _raw_defaults,
            "kwonly": list(raw_params.get("kwonly", [])),
            "posonly": int(raw_params.get("posonly") or 0),
            "kwonly_dup_guard": None,
            "kwdefaults": list(raw_params.get("kwdefaults", [])),
            "vararg": raw_params.get("vararg"),
            "kwarg": raw_params.get("kwarg"),
        }
        inner_scope = analyze_function(inner_node, module_globals)
        inner_scope.free = inner_scope.free - set(inner_captured)
        if _needs_cells:
            inner_scope.locals_ = set(inner_scope.locals_) | {"_crft_cells"}
        # **隐藏首参也是局部变量** ✅ —— 不登记的话 C 里不会声明这个变量 ✅
        if inner_captured:
            inner_scope.locals_ = set(inner_scope.locals_) | {"_crft_cells"}
        try:
            inner_gen = codegen.FunctionGen(
                inner_name, inner_params, inner_built["body"], inner_scope, consts,
                lambda_names=lambda_names,
                inner_sites=_own_sites(inner_sites, inner_node),
                closure_names=set(inner_captured) | ({"_crft_cells"} if _needs_cells else set()),
                default_cells=dict(_site_defaults.get("default_cells") or {}),
                # **内层函数自己的 cell 字典** ✅：它的局部变量被更内层捕获时要镜像 ✅
                # （`inner_cells` 按外层函数名登记 ✅ —— 以前内层 gen 没收到 ✅）。
                cell_names=inner_cells.get(getattr(inner_node, "name", ""), set()),
                package=module_name.rpartition(".")[0],
                module_names=module_globals,
            )
            inner_gen.inline_class_sources = dict(result.inline_class_sources)
            inner_gen.class_factories = dict(result.class_factories)
            inner_gen.emit_binding()
            inner_gen.emit_cells_init()
            for inner_stmt in inner_built["body"]:
                inner_gen.emit_stmt(inner_stmt)
        except Unsupported as exc:
            result.plans.append(FunctionPlan(inner_name, False, exc.reason))
            continue
        result.functions.append(inner_gen)
        for pname in list(inner_params.get("names", [])) + list(inner_params.get("kwonly", [])):
            key_names.append(pname)
        key_names.extend(sorted(inner_gen.global_names))
        result.genexp_sources.update(inner_gen.genexp_sources)
        result.plans.append(FunctionPlan(inner_name, True, ""))

    # **lambda 先生成** ✅ —— 它们是模块级函数 ✅，函数体里只按名字取 ✅
    for lam_name, built_lambda, lam_captured in lambda_gens:
        lam_params = built_lambda["params"]
        lam_scope = Scope(name=lam_name)
        lam_scope.locals_ = set(lam_params.get("names", [])) | set(lam_params.get("kwonly", []))
        if lam_params.get("vararg"):
            lam_scope.locals_.add(lam_params.get("vararg"))
        if lam_params.get("kwarg"):
            lam_scope.locals_.add(lam_params.get("kwarg"))
        # **有捕获就把 cell 字典做成隐藏首参** ✅
        if lam_captured:
            lam_params = {
                "names": ["_crft_cells"] + list(lam_params.get("names", [])),
                "defaults": list(lam_params.get("defaults", [])),
                "kwonly": list(lam_params.get("kwonly", [])),
            "posonly": int(lam_params.get("posonly") or 0),
                "kwdefaults": list(lam_params.get("kwdefaults", [])),
                "vararg": lam_params.get("vararg"),
                "kwarg": lam_params.get("kwarg"),
            }
            lam_scope.locals_.add("_crft_cells")
        try:
            lam_gen = codegen.FunctionGen(
                lam_name, lam_params, built_lambda["body"], lam_scope, consts,
                lambda_names=lambda_names,
                closure_names=set(lam_captured),
                # **lambda 保持整表**：这里拿不到它的 AST 节点来过滤（lambda 体很小，
                # 保守地"有内层站点就不做整数优化"代价可以接受）。
                inner_sites=inner_sites,
                package=module_name.rpartition(".")[0],
                module_names=module_globals,
            )
            lam_gen.inline_class_sources = dict(result.inline_class_sources)
            lam_gen.class_factories = dict(result.class_factories)
            lam_gen.emit_binding()
            lam_gen.emit_cells_init()
            for lam_stmt in built_lambda["body"]:
                lam_gen.emit_stmt(lam_stmt)
        except Unsupported as exc:
            result.plans.append(FunctionPlan(lam_name, False, exc.reason))
            lambda_names.pop(
                next((k for k, v in lambda_names.items() if v == lam_name), None), None
            )
            continue
        result.functions.append(lam_gen)
        # **参数名要 intern** ✅ —— 关键字绑定要用 `crft_key_v_<名字>` ✅
        for pname in list(lam_params.get("names", [])) + list(lam_params.get("kwonly", [])):
            key_names.append(pname)
        key_names.extend(sorted(lam_gen.global_names))
        result.genexp_sources.update(lam_gen.genexp_sources)
        result.plans.append(FunctionPlan(lam_name, True, ""))

    # **函数级回退的字节码来源** ✅：编译整个模块 ✅ 从 co_consts 里取函数 code object ✅
    # （比"抠源码再编译"稳 ✅ —— 行号/闭包/默认值都保真 ✅）
    # 保留 helper ✅（未来可用于字节码级回退 ✅）—— 当前用**内嵌源码** ✅
    # **同名顶级函数** ✅（`if os.name == "nt": def open(...) elif ...: def open(...)` ✅）——
    # 我们按**名字**生成 C 函数 ✅ -> 同名会**重复定义** ✅（实测：`pip._vendor.rich.progress` ✅
    # 有 6 个 `def open` ✅）。Python 语义是"**后定义覆盖前一个**" ✅ ->
    # 这些一律**不 AOT** ✅，改成**按源码顺序 exec 的回退函数** ✅（顺序正确 ✅ 语义正确 ✅）。
    top_level_names: dict = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            top_level_names[stmt.name] = top_level_names.get(stmt.name, 0) + 1
    # **重名顶层函数 -> 整模块回退** ✅：
    # Python 语义是“按语句顺序重新绑定” ✅ —— 例如
    # ```
    # def f(): return 1
    # x = f()          # 必须是 1
    # def f(): return 2
    # ```
    # 旧口径把两个 def 都做成“模块体之后 exec 的回退函数” ✅ -> 模块体里的 `x = f()`
    # **NameError: f is not defined** ✅（实测 ✅ 真 buf）。逐函数回退无法表达“语句顺序绑定” ✅，
    # 所以整模块走源码回退（正确 ✅，只是没有 AOT 加速 ✅）。
    _dup_names = sorted(name for name, cnt in top_level_names.items() if cnt > 1)
    # **重名顶层函数现在**不再整模块回退（#438）✅：每个同名 def 都做成"在源码位置 exec 的回退函数" ✅，
    # 语句顺序因此与源码一致 ✅（`x = f()` 在两次 def 之间时拿到前一个 ✅）。
    # 旧口径的问题是"回退函数都在模块体之后 exec" ✅ —— 那是 #1xx 的安装时机 bug ✅，
    # 后来"顶层 def 在源码位置安装"已修好 ✅，所以这里可以放开 ✅。
    _ = _dup_names  # 保留变量以便调试 ✅
    # **重名 def + 模块级装饰器同时出现 -> 整模块回退**（#461）：
    # 重名 def 走"在源码位置 exec"的路线 ✅，而带装饰器的那条 def 的装饰器（例如 `@conv.register`）
    # 在 exec 时就要用到 `conv` ✅ —— 但模块级装饰器的安装块是**统一**放在模块体之前的 ✅，
    # 于是 `conv` 还没被 `singledispatch` 包好就被 register 了 ✅（实测 `Invalid first argument to register()`）。
    # 正确解法是让装饰器安装**按源码位置插入** ✅（和类创建同一套 mechanisms），那是单独一轮的事 ✅；
    # 这里先**保证语义正确** ✅：整模块按源码执行 ✅。
    # **收窄条件**（#462）：真正会坏的是"**被装饰的那个名字本身重名**" ✅ ——
    # 那时它的 def 语句会在模块体里**重新安装裸函数** ✅、把装饰器版本覆盖掉 ✅（实测：`conv` 变回 builtin ✅）；
    # 而"重名 def 在别处、装饰器无关"的模块完全不受影响 ✅ -> 不该跟着回退 ✅。
    _decorated_names = {
        _s.name for _s in tree.body
        if isinstance(_s, (ast.FunctionDef, ast.AsyncFunctionDef)) and _s.decorator_list
    }
    if _dup_names and (_decorated_names & set(_dup_names)):
        result.module_ok = False
        result.module_reason = "重名顶层函数与模块级装饰器同时出现（安装顺序，见 #461）：" + ", ".join(_dup_names[:4])
        return result
    for stmt in tree.body:
        if isinstance(stmt, ast.AsyncFunctionDef) and not subset.async_enabled():
            continue
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        # **async 生成器**（第 58 轮）：`async def` + `yield` —— 编译成 async 生成器对象
        # （`__aiter__`/`__anext__`/`athrow`/`aclose`）。`yield from` 在 async 里本来就非法 ✅
        _coro_has_yield = isinstance(stmt, ast.AsyncFunctionDef) and any(
            isinstance(_n, ast.Yield) for _n in ast.walk(stmt))
        if _coro_has_yield and not subset.async_enabled():
            continue
        if isinstance(stmt, ast.AsyncFunctionDef) and any(
                isinstance(_n, ast.AsyncWith) for _n in ast.walk(stmt)):
            try:
                _lower_async_with(stmt, _await_counter(stmt))
            except Unsupported:
                continue
        if isinstance(stmt, ast.AsyncFunctionDef) and _await_shape_supported(stmt) is False:
            # 形状检查没过：先试着把 await 提升成"整句 await"（第 55 轮），再判一次
            try:
                _hoist_awaits(stmt, _await_counter(stmt))
            except Unsupported:
                continue
            if not _await_shape_supported(stmt):
                continue
        if top_level_names.get(stmt.name, 0) > 1:
            segment = _source_segment(source, stmt, dedent=True)
            if segment:
                result.fallback_code[stmt.name + "#" + str(stmt.lineno)] = {
                    "source": segment,
                    "filename": str(path),
                    "order": stmt.lineno,
                }
                result.plans.append(FunctionPlan(stmt.name, False, "同名函数（按源码顺序回退 ✅）"))
            continue
        scope = analyze_function(stmt, module_globals)
        try:
            # **嵌套 def 的默认值要外层求值** ✅ -> 这个函数整体回退 ✅（#148 ✅ 实测访问违例 ✅）。
            if stmt.name in inner_default_blocked:
                raise Unsupported(inner_default_blocked[stmt.name])
            # **`nonlocal` 写回** ✅ 现在支持了 ✅（内层写 cell ✅、外层只住 cell 字典 ✅）——
            # 这里只拦"**本函数自己**声明了 nonlocal 又自己写"的怪情况 ✅（那说明它是嵌套函数 ✅）。
            # **不能扫整棵子树** ✅：内层 def 的写回是正常的 ✅（以前扫子树 -> 外层被误判回退 ✅ 实测 ✅）。
            # **不要在这里判 `nonlocal` 写回** ✅ —— `scope.nonlocals_` 会**扫到嵌套 def** ✅，
            # 从而把**外层**函数误判成"自己写了 nonlocal" ✅（实测 ✅）。
            # 真正的语义由 cell 字典保证 ✅（内层写 ✅、外层只读字典 ✅）；非法的 `nonlocal`
            # 本来就过不了 `ast.parse`/编译 ✅。
            # **模块级函数没有外层作用域** ✅ -> 它读到的"自由名"**只可能是全局** ✅
            # （以前把这些名字当成"闭包捕获" ✅ -> 整个函数回退 ✅ —— 实测 `calendar.py` 的
            #  `FEBRUARY`（`globals().update(...)` 动态绑定 ✅）就中招 ✅）
            scope.free = set()
            # **模块级装饰器走函数级回退** ✅ ——
            # 原生函数是 PyCFunction ✅（没有 __dict__ ✅）✅ -> functools.wraps 之类会在它上面失败 ✅；
            # 回退路径在模块字典里 exec 源码 ✅ -> 装饰器**原样生效** ✅（无静默语义偏差 ✅）。
            # **模块级装饰器** ✅：原生实现照常编译 ✅，运行期用**跳板**包一层再套装饰器 ✅
            # （原生 PyCFunction 没有 __dict__ ✅ -> functools.wraps 之类会在它上面失败 ✅）
            if stmt.decorator_list:
                decorated_functs.append((
                    stmt.name,
                    [_decorator_segment(source, dec) for dec in stmt.decorator_list],
                ))
            check_function(stmt, scope)
            built = builder.build_stmt(stmt)
            gen = codegen.FunctionGen(
                stmt.name, built.get("params"), built.get("body", []), scope, consts,
                known_classes=class_slots_map,
                class_attr_types=class_attr_types,
                class_methods_all=global_class_methods,
                # **函数里的相对导入** ✅ 也要能解析 ✅（否则 `from . import x` 回退 ✅）
                package=module_name.rpartition(".")[0],
                lambda_names=lambda_names,
                lambda_captures=_own_sites(lambda_captures, stmt),
                cell_names=inner_cells.get(stmt.name, set()),
                # **可能未绑定的名字不进整数优化**（#453）：整数优化把值住在 C 变量里，未绑定的读会拿到 0 而不是报错。
                int_safe=_int_safe(stmt, scope),
                str_safe=_str_safe(stmt),
                cells_only=inner_written.get(stmt.name, set()),
                inner_sites=_own_sites(inner_sites, stmt),
                genexp_captures=_own_sites(genexp_captures, stmt),
                module_names=module_globals,
            )
            # **函数体里的类** ✅ 也要能查到源码 ✅
            gen.inline_class_sources = dict(result.inline_class_sources)
            gen.class_factories = dict(result.class_factories)
            gen.deleted_locals = _deleted_locals(stmt)
            # **只有"可能未绑定"的局部才查 NULL**（#452 ✅）：把 #451 的正确性留下、把热路径的检查去掉 ✅
            gen.maybe_unbound = _maybe_unbound_locals(stmt, scope)
            # **必须在 `emit_binding()` 之前定下** ✅ —— 绑定代码要据此决定
            # "kw 声明放序言还是放这里" ✅（放错就 `C2374` 或未初始化 ✅）。
            # **默认开启** ✅（#190 ✅ 已修好声明提升 ✅；`CRFT_FASTCALL=0` 可关掉排查 ✅）
            import os as _os

            # **生成器要在 `emit_binding()` 之前定下来**：工厂的参数绑定必须写进结构体槽位，
            # 而且必须关掉 fastcall（否则绑定走 FASTCALL 序言、对着 `args` 元组做下标）。
            _is_coroutine = isinstance(stmt, ast.AsyncFunctionDef) and not _coro_has_yield
            _is_asyncgen = _coro_has_yield
            _is_generator = _is_coroutine or _is_asyncgen or any(
                isinstance(_n, (ast.Yield, ast.YieldFrom)) for _n in ast.walk(stmt))
            # **生成器/协程 + 模块级装饰器 -> 回退**（第 59 轮修回归）：
            # 装饰器目前是在**模块体之后**统一安装的（`decorated_functions`），
            # 而模块体里可能**立刻用到**这个名字（`with cm() as x:` / `VALUES = list(gen())`），
            # 那时还是裸函数 -> `@contextmanager` 场景直接 `AttributeError: no __enter__`（实测）。
            # 回退走源码 exec，装饰器在源码位置就套好了 ✅ —— 语义优先，等"按源码位置安装装饰器"
            # 那件事做完再放开。
            if _is_generator and stmt.decorator_list:
                raise Unsupported("生成器/协程 + 模块级装饰器（装饰器要按源码位置安装）")
            if _is_generator:
                if not subset.generators_enabled():
                    raise Unsupported("生成器（yield）")
                # 允许：参数、局部变量、`yield`、`pass`、赋值、`for`/`while`/`if`/`break`/`continue`，
                # **以及"不跨 yield"的 `try` / `with`**（第 44 轮）。
                # 不支持（诚实回退）：`yield` 落在 `try`/`with` 体里、`return`、`yield from`、嵌套 def/class。
                def _own_nodes(root):
                    """`root` 自己的节点（**不进嵌套函数/类/lambda**）。"""
                    todo = list(ast.iter_child_nodes(root))
                    while todo:
                        child = todo.pop()
                        yield child
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                            continue
                        todo.extend(ast.iter_child_nodes(child))

                for _node in _own_nodes(stmt):
                    # `return x` 第 49 轮起支持：值走 `gen->retval`，再翻译成 `StopIteration(value)`。
                    # `yield from` 第 48 轮起支持（委托迭代 + close 时关掉被委托对象）。
                    if isinstance(_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and _node is not stmt:
                        raise Unsupported("生成器（暂不支持嵌套定义）")
                    # **跨 `yield` 的 `try` 现在支持了**（第 46 轮）：挂起时把 try 帧栈存进生成器结构体，
                    # 恢复时搬回来；`close()` / `throw()` 在挂起点注入异常 -> `finally` / `except` 正常执行。
                    # `with` 跨 `yield` 同样支持（第 46 轮）：with 帧也跟着进结构体。
                    # 唯一没做的：`async with` / `async for`（async 整体还没开始）。
                    # `async for`（第 53 轮）与 `async with`（第 57 轮降级成 try/except）都支持了。
                    # 只剩 async 生成器（`async def` + `yield`）没做。
                gen.gen_mode = True
                gen.is_async = _is_coroutine
                gen.is_asyncgen = _is_asyncgen
                gen.resume_labels = []
            gen.fastcall = (not _is_generator) and _os.environ.get("CRFT_FASTCALL", "1") != "0" and gen.fastcall_ok()
            gen.emit_binding()
            gen.emit_cells_init()
            if _is_generator:
                gen.binding_end = len(gen.lines)

            for body_stmt in built.get("body", []):
                gen.emit_stmt(body_stmt)
            # **超大函数** ✅ -> 回退 ✅（#185 ✅）—— 一个函数的 C 超过阈值时 ✅
            # MSVC 会**极慢甚至卡死** ✅（实测：`msgpack.fallback` 的 `Packer._pack` 单函数 235KB ✅
            # -> 整个构建 180 秒超时 ✅）。回退后语义不变 ✅（源码 exec ✅）只是没加速 ✅。
            _gen_size = sum(len(_line) + 1 for _line in gen.lines)
            if _gen_size > MAX_FUNCTION_C_BYTES:
                raise Unsupported("函数体过大（%d KB C 代码）" % (_gen_size // 1024))
        except Unsupported as exc:
            result.plans.append(FunctionPlan(stmt.name, False, exc.reason))
            # **函数级回退** ✅：把该函数的 code object marshal 后内嵌 ✅
            # → 运行期由 PyEval_EvalCode 执行 ✅（真 frame ✅ 真 traceback ✅ 语义等同源码 ✅）。
            # **内嵌函数源码** ✅（运行期 Py_CompileString 编译 ✅）——
            # 比内嵌 code object 简单 ✅（避开 marshal 的 C API ✅）且可读 ✅。
            segment = _source_segment(source, stmt)
            if segment:
                result.fallback_code[stmt.name] = {
                    "source": segment,
                    "filename": str(path),
                    # **源码顺序** ✅ —— 装饰器引用必须在定义之后执行 ✅（按名字排会 NameError ✅）
                    "order": stmt.lineno,
                }
            continue
        # **FASTCALL 暂时关闭** ✅（#190 ✅）—— 快路径实现里还有生命周期 bug ✅
        # （实测：打开后基准直接访问违例 ✅）。代码保留在 codegen 里 ✅，等修好再开 ✅。
        result.functions.append(gen)
        result.genexp_sources.update(gen.genexp_sources)
        result.plans.append(FunctionPlan(stmt.name, True, ""))
        # **元数据保真** ✅：docstring + 文本签名 ✅
        result.func_meta[stmt.name] = {
            "doc": _doc_of(stmt),
            "sig": _text_signature(stmt.args, module_level=True),
            # **注解源码**（#460）：模块级被装饰的函数也要在函数对象上带 `__annotations__`/`__annotate__` ✅，
            # 否则 `functools.singledispatch.register(func)` 报 `Invalid first argument to register()` ✅。
            "annotations": [
                (arg.arg, ast.unparse(arg.annotation))
                for arg in list(stmt.args.posonlyargs) + list(stmt.args.args) + list(stmt.args.kwonlyargs)
                if arg.annotation is not None
            ]
                # 返回值注解也算（#460）：annotationlib.get_annotations() 里它的键是 "return"
                + ([("return", ast.unparse(stmt.returns))] if stmt.returns is not None else []),
        }
        for name in list(gen.params.get("names", [])) + list(gen.params.get("kwonly", [])):
            key_names.append(name)
        # **全局名字的静态键** ✅
        key_names.extend(sorted(gen.global_names))

    # --- 类 ✅（v1：简单 object 子类 ✅）---
    for stmt in tree.body:
        if not isinstance(stmt, ast.ClassDef):
            continue
        try:
            check_class(stmt)
        except Unsupported as exc:
            # **类级回退** ✅ —— 这个类编译不了 ✅（继承 ✅ / 类体语句 ✅），
            # 用**源码 exec** ✅ 保住语义 ✅，别的类与函数照常 AOT ✅（不再整个模块回退 ✅）
            segment = _source_segment(source, stmt)
            if segment:
                fallback_classes.append((stmt.lineno, segment))
                class_order = [
                    (pos, name, True if name == stmt.name else is_fb)
                    for (pos, name, is_fb) in class_order
                ]
                result.plans.append(FunctionPlan(stmt.name, False, exc.reason))
                continue
            result.module_ok = False
            result.module_reason = exc.reason
            return result
        # **直调优化需要的静态事实** ✅：
        # 1. 本类**已经生成完**的方法 ✅（名字 -> C 函数名 ✅ —— 只认已生成的 ✅，避免引用未定义符号 ✅）；
        # 2. 被 `self.X = ...` 写过的属性 ✅（写过的**不能**直调同名方法 ✅）。
        generated_methods: dict = {}
        self_attr_writes = set()
        for entry in stmt.body:
            if not isinstance(entry, ast.FunctionDef):
                continue
            for child in ast.walk(entry):
                if isinstance(child, ast.Assign):
                    targets = list(child.targets)
                elif isinstance(child, (ast.AugAssign, ast.AnnAssign)):
                    targets = [child.target]
                else:
                    continue
                for target in targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                    ):
                        self_attr_writes.add(target.attr)
        # **哪些方法可以做成原生方法描述符** ✅：无装饰器的 ✅（装饰器要的是"可调用对象" ✅）
        descriptor_methods = [
            entry.name for entry in stmt.body
            if isinstance(entry, ast.FunctionDef) and not entry.decorator_list
        ]
        # **继承** ✅：非 object 基类 -> 类**不用槽位** ✅（实例布局由基类决定 ✅），
        # 创建走 `type(name, (Base,), ns)` ✅（这样 `slot_tp_init` 才会调我们的 `__init__` ✅）。
        inherited = bool(stmt.bases) or bool(getattr(stmt, "keywords", None))
        # **基类/关键字表达式里的名字要 intern** ✅（`crft_key_v_Exception` ✅ —— 生成表达式时要用 ✅）
        _expr_roots = list(stmt.bases) + [
            _kw.value for _kw in (getattr(stmt, "keywords", None) or ()) if _kw.arg is not None
        ]
        for base in _expr_roots:
            for sub in ast.walk(base):
                if isinstance(sub, ast.Name):
                    key_names.append(sub.id)
        class_info = {
            "name": stmt.name,
            "ns_attrs": [],
            "inherited": inherited,
            "bases": [builder.build_expr(base) for base in stmt.bases],
            # **类定义关键字参数** ✅（`metaclass=...` / 其它别名的值 ✅）
            "keywords": [
                (_kw.arg, builder.build_expr(_kw.value))
                for _kw in (getattr(stmt, "keywords", None) or ())
                if _kw.arg is not None
            ],
            "doc": _doc_of(stmt),
            "descriptor_methods": [],
            # **future 注解** ✅：类体注解要存字符串 ✅（与 CPython 一致 ✅）
            "future_annotations": _future_annotations,
            # **只有注解的类体条目** ✅（`x: int` ✅ —— 只进 `__annotations__` ✅）
            "ann_only": [],
            # **回退方法** ✅（(名字, 源码, 行号) ✅ —— 建类时 exec 出来挂到类上 ✅）
            "fallback_methods": [],
            # **类体里的 import** ✅（源码 ✅ —— 建类时 exec 并把名字挂成类属性 ✅）
            "imports": [],
            # **类体里的类** ✅（(名字, 顺序, 源码) ✅）
            "inner_classes": [],
            # **属性槽位** ✅（`self.X = ...` 写过的名字 ✅ -> 实例结构体里的字段 ✅）
            "slots": sorted(class_slots_map.get(stmt.name, {})),
            "methods": [],
            "attrs": [],
            # **类装饰器** ✅（建类之后按**逆序**应用 ✅ —— 与 CPython 一致 ✅）
            "decorators": [seg for seg in (_decorator_segment(source, d) for d in stmt.decorator_list) if seg],
            # **方法装饰器** ✅（同样按逆序应用 ✅）
            "method_decorators": {},
        }
        # **类体里遇到不支持的东西** ✅ -> 只把这个类降级成源码 exec ✅（不能拖垮整个模块 ✅）
        class_broken = ""
        _enum_like = False
        # **类里的重名方法** ✅（`@property` + `@x.setter` 就是两次 `def x` ✅）——
        # 我们按方法名生成 C 函数名 ✅ -> 两个同名方法会**重复定义** ✅（实测：
        # `pip._vendor.rich.console` 的 `Console.width` ✅ -> `C2084 函数已有主体` ✅）。
        # 正确语义是"**后定义的覆盖前一个**" ✅，但我们还要在**装饰器应用时**看到前一个对象 ✅
        # （`@width.setter` 依赖它 ✅）—— 复杂度不值得 ✅ -> **这个类整体降级成源码 exec** ✅。
        # **带下标的基类** ✅（`Generic[T]` ✅ `Protocol[T]` ✅ `list[int]` ✅）——
        # 它们不是"真正的基类" ✅，要靠 `__mro_entries__` 解析 ✅；
        # `type(name, (base,), ns)` **不支持**这种解析 ✅ ->
        # `type() doesn't support MRO entry resolution; use types.new_class()` ✅（实测 ✅）。
        # -> 这类类**整体降级成源码 exec** ✅（语义正确 ✅）。
        for _base in stmt.bases:
            for _sub in ast.walk(_base):
                if isinstance(_sub, ast.Subscript):
                    # **现在支持了** ✅（#196 ✅）—— 代码生成里会调 `__mro_entries__` 展开 ✅
                    # （`Generic[T]` ✅ `Protocol[T]` ✅ `list[int]` ✅ 都能建类 ✅）
                    pass
            if class_broken:
                break
        # **枚举 / 自定义元类的基类** ✅ —— 它们的元类会调 `__prepare__` 往命名空间里塞东西 ✅
        # （`enum` 会塞 `_member_names` ✅）；我们建类走的是 `type(name, bases, ns)` ✅
        # -> **不会调 `__prepare__`** ✅ -> `'dict' object has no attribute '_member_names'` ✅（实测 ✅）。
        # -> 这类类**整体降级成源码 exec** ✅（语义正确 ✅）。
        # **特殊形式的"基类"** ✅：它们**不是类**（是函数/对象 ✅），靠 `__mro_entries__` 参与建类 ✅。
        # 我们建类走"元类 + __prepare__" ✅ -> `Py_TYPE(非类基类)` 会拿到 `function` ✅
        # -> `function() argument 'code' must be code, not str` ✅（实测：`TypedDict` ✅）。
        # -> 这类类整体降级成源码 exec ✅。
        # **元类本身**（`class M(type)` ✅）也走源码 exec ✅ ——
        # 我们造的类里 `__new__` 是 **PyCFunction** ✅，而 CPython 建类时把
        # `M.__new__` 当 `tp_new` 调用 ✅ —— 与"真 Python 函数"的绑定语义有差异 ✅
        # -> `descriptor '__new__' for 'M' objects doesn't apply to a 'type' object` ✅（实测 ✅）。
        # 元类很少见 ✅ -> 整类回退（语义正确 ✅）。
        # **元类本身（`class M(type)`）现在支持了** ✅：`__new__` 会按 CPython 语义套 staticmethod ✅。
        _meta_base_names = {
            "Enum", "IntEnum", "Flag", "IntFlag", "StrEnum", "ReprEnum", "EnumMeta",
            "TypedDict", "Protocol", "NamedTuple", "Generic",
        }
        for _base in stmt.bases:
            if isinstance(_base, ast.Name) and _base.id in _meta_base_names:
                _enum_like = True
                break
            if isinstance(_base, ast.Attribute) and _base.attr in _meta_base_names:
                _enum_like = True
                break
        seen_method_names: set = set()
        # **重名方法** ✅：CPython 里只有**最后一个**会留在类字典 ✅（前面的定义无副作用 ✅）。
        # 以前直接整类回退 ✅ -> 现在跳过前面的 ✅，只编译最后一个 ✅。
        _last_method_at: dict = {}
        _skipped_dupes: set = set()
        # **property 链** ✅（`@property` + `@x.setter/getter/deleter` ✅）：
        # 它们互相引用 ✅ -> 单独编译做不到 ✅；**整组按源码 exec 到类命名空间** ✅ 语义完全一致 ✅，
        # 类本身仍然是 AOT ✅（以前整类回退 ✅）。
        def _prop_chain_kind(node):
            # **只看最上面那个装饰器** ✅：`@property` 可以叠在别的装饰器上 ✅
            # （`@property` 在最外层 ✅ -> `property(别的装饰器(函数))` ✅，实测 pdb/ssl ✅）。
            decs = list(node.decorator_list)
            if not decs:
                return None
            dec = decs[0]
            if isinstance(dec, ast.Name) and dec.id == "property":
                return "first"
            if (isinstance(dec, ast.Attribute) and isinstance(dec.value, ast.Name)
                    and dec.value.id == node.name
                    and dec.attr in ("setter", "getter", "deleter")):
                return dec.attr
            return None

        _prop_groups: dict = {}
        _by_name: dict = {}
        for _node in stmt.body:
            if isinstance(_node, ast.FunctionDef):
                _by_name.setdefault(_node.name, []).append(_node)
        for _pname, _pnodes in _by_name.items():
            if len(_pnodes) < 2:
                continue
            _kinds = [_prop_chain_kind(_n) for _n in _pnodes]
            if _kinds[0] != "first" or any(_k is None for _k in _kinds[1:]):
                continue
            _prop_groups[_pname] = _pnodes
        for _bi, _bitem in enumerate(stmt.body):
            if isinstance(_bitem, ast.FunctionDef):
                _last_method_at[_bitem.name] = _bi
        # **类作用域里已经绑定的名字** ✅：非 const 类属性求值前要确认没引用它们 ✅
        # （类体局部作用域语义：`a = 1; b = a + 1` 里的 `a` 只能从类命名空间拿到 ✅）。
        _class_assigned: set = set()
        # **方法名 -> 行号** ✅：非 const 类属性按源码求值时 ✅，只能看见**前面**定义的方法 ✅。
        _class_method_lines: dict = {}
        for _body_index, item in enumerate(stmt.body):
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # **`async` 方法**（第 51 轮）：没有 `await`/`yield` 的可以按协程编译，
                # 其余仍走"回退成源码"（语义正确）。
                _method_is_async = isinstance(item, ast.AsyncFunctionDef)
                if _method_is_async and subset.async_enabled() and any(
                        isinstance(_n, ast.AsyncWith) for _n in ast.walk(item)):
                    try:
                        _lower_async_with(item, _await_counter(item))
                    except Unsupported:
                        pass
                if _method_is_async and not (subset.async_enabled()
                        and not any(isinstance(_n, (ast.Yield, ast.YieldFrom))
                                    for _n in ast.walk(item))
                        and _await_shape_supported(item)):
                    segment = _source_segment(source, item, dedent=True)
                    if segment:
                        result.plans.append(FunctionPlan(item.name, False, "async 方法（回退成源码）"))
                        class_info["fallback_methods"].append((item.name, segment, item.lineno))
                        _class_assigned.add(item.name)
                    else:
                        class_broken = "async 方法回退（取不到源码）：" + item.name
                        break
                    continue
                if item.name in _prop_groups:
                    # **整组只登记一次** ✅：拼成一份源码 ✅，在类命名空间里按顺序执行 ✅
                    # （`@x.setter` 需要看见前面的 `x` ✅ -> 必须 exec 到同一个 locals ✅）。
                    if item.name not in seen_method_names:
                        seen_method_names.add(item.name)
                        _segs = [_source_segment(source, _n, dedent=True) for _n in _prop_groups[item.name]]
                        if any(_s is None for _s in _segs):
                            class_broken = "property 链取不到源码：" + item.name
                            break
                        class_info.setdefault("prop_groups", []).append(
                            (item.name, chr(10) + chr(10).join(_s.strip(chr(10)) for _s in _segs) + chr(10))
                        )
                        _class_method_lines[item.name] = getattr(item, "lineno", 0)
                        _class_assigned.add(item.name)
                    continue
                if item.name in seen_method_names:
                    # **前面那个同名 def** ✅：无装饰器就直接跳过 ✅（定义本身无副作用 ✅）；
                    # 有装饰器就得求值 ✅ -> 整类回退（语义安全 ✅）。
                    if item.decorator_list:
                        class_broken = "类里有重名方法（带装饰器）：" + item.name
                        break
                    continue
                if _last_method_at.get(item.name, _body_index) != _body_index:
                    _skipped_dupes.add(item.name)
                    continue
                if item.decorator_list and item.name in _skipped_dupes:
                    # **装饰器链** ✅（`@property` + `@value.setter` ✅）：装饰器要引用前面的定义 ✅
                    # -> 跳过会 NameError ✅，老实整类回退 ✅。
                    class_broken = "重名方法（装饰器链）：" + item.name
                    break
                seen_method_names.add(item.name)
                if item.decorator_list:
                    segments = [seg for seg in (_decorator_segment(source, d) for d in item.decorator_list) if seg]
                    if segments:
                        class_info["method_decorators"][item.name] = segments
                method_scope = analyze_function(item, module_globals)
                # **方法也一样** ✅：方法**看不见类作用域** ✅（Python 语义 ✅）-> 自由名就是全局 ✅
                method_scope.free = set()
                try:
                    check_function(item, method_scope)
                    built = builder.build_stmt(item)
                    params = built.get("params")
                    # **self 本来就是 AST 里的普通参数** ✅ —— 不要再前置 ✅
                    # （前置过一次 ✅ → 参数表变成 ["self","self","x","y"] ✅ → 绑定全错 ✅）
                    self_params = params
                    # **C 函数名带类名** ✅ —— 不同类的同名方法不会撞符号 ✅
                    gen = codegen.FunctionGen(
                        stmt.name + "." + item.name,
                        self_params,
                        built.get("body", []),
                        method_scope,
                        consts,
                        class_methods=generated_methods,
                        class_methods_all=global_class_methods,
                        self_attr_writes=self_attr_writes,
                        method_mode=item.name in set(descriptor_methods),
                        known_classes=class_slots_map,
                class_attr_types=class_attr_types,
                        enclosing_class=stmt.name,
                        lambda_names=lambda_names,
                        lambda_captures=_own_sites(lambda_captures, item),
                        cell_names=inner_cells.get(item.name, set()),
                    int_safe=_int_safe(item, method_scope),
                    cells_only=inner_written.get(stmt.name, set()),
                        inner_sites=_own_sites(inner_sites, item),
                        genexp_captures=_own_sites(genexp_captures, item),
                        # **类方法里的相对导入** ✅ 也要有包名 ✅
                        package=module_name.rpartition(".")[0],
                        module_names=module_globals,
                    )
                    gen.inline_class_sources = dict(result.inline_class_sources)
                    gen.class_factories = dict(result.class_factories)
                    # **协程方法**：与模块级协程同样走生成器状态机（`gen_mode`），
                    # 只是它的工厂被当成普通方法安装 —— `self` 就是第一个位置参数 ✅
                    _coro_method = _method_is_async and not any(
                        isinstance(_n, (ast.Yield, ast.YieldFrom)) for _n in ast.walk(item))
                    if _coro_method:
                        gen.gen_mode = True
                        gen.is_async = True
                        gen.resume_labels = []
                        # 方法不用 FASTCALL（直调路径按旧签名生成，见下方注释）✅
                        gen.fastcall = False
                    gen.emit_binding()
                    gen.emit_cells_init()
                    if _coro_method:
                        gen.binding_end = len(gen.lines)
                    for body_stmt in built.get("body", []):
                        gen.emit_stmt(body_stmt)
                    # **超大方法也回退** ✅（#185 ✅）—— `msgpack` 的 `Packer._pack` 单个方法
                    # 生成 235KB C ✅ -> MSVC 卡死 ✅（实测：构建 180 秒超时 ✅）。
                    _gen_size = sum(len(_line) + 1 for _line in gen.lines)
                    if _gen_size > MAX_FUNCTION_C_BYTES:
                        raise Unsupported("方法体过大（%d KB C 代码）" % (_gen_size // 1024))
                except Unsupported as exc:
                    result.plans.append(FunctionPlan(item.name, False, exc.reason))
                    # **类方法在类体里有缩进** ✅ -> 回退必须 dedent ✅ ✅
                    segment = _source_segment(source, item, dedent=True)
                    # **只回退这个方法** ✅（挂到类上 ✅ —— 不再拖累整个类 ✅）。
                    # **槽位类的 dunder 也能单独回退** ✅：FromSpec 类型是 **heap type** ✅，
                    # `SetAttr` 挂 Python 函数会触发 `update_slot` ✅ -> `tp_iter` 等槽位照样生效 ✅。
                    # （以前一律整类回退 ✅ —— 实测 `WeakSet.__iter__` 这类被拖累 ✅。）
                    if segment:
                        class_info["fallback_methods"].append((item.name, segment, item.lineno))
                    else:
                        class_broken = "类方法回退（取不到源码）：" + item.name
                        break
                    continue
                # **类方法不放进模块级函数表** ✅（否则会重复生成 ✅ + 出现在模块字典里 ✅）
                # **方法不切 FASTCALL** ✅ —— 直调路径是按"旧签名 + 元组"生成的 ✅，
                # 换签名会让那里 `C2198 参数太少` ✅（实测 ✅）。模块级函数没有这个问题 ✅。
                class_info["methods"].append((item.name, gen))
                # **类方法登记进跨类直调表** ✅ —— 被 `self.X = ...` 覆盖过的名字**不登记** ✅
                # （实例属性会盖掉方法 ✅ -> 直调就错了 ✅）。
                global_class_methods[stmt.name] = {
                    _mname: _mfn for _mname, _mfn in generated_methods.items()
                    if _mname not in self_attr_writes
                }
                _class_assigned.add(item.name)
                _class_method_lines[item.name] = getattr(item, "lineno", 0)
                # **生成成功后**才登记 ✅（后面生成的兄弟方法可以直调它 ✅）
                # **只登记描述符方法** ✅ —— 跳板方法（带装饰器）的参数里含 self ✅，
                # 直调会少传一个参数 ✅（所以它们一律不直调 ✅）。
                if item.name in set(descriptor_methods):
                    class_info["descriptor_methods"].append(item.name)
                    generated_methods[item.name] = "crft_fn_" + codegen.c_ident(stmt.name + "." + item.name)
                result.genexp_sources.update(gen.genexp_sources)
                # **方法元数据** ✅：doc + 类名限定的 qualname ✅
                result.func_meta[stmt.name + "." + item.name] = {
                    "doc": _doc_of(item),
                    # **方法签名** ✅：`$self` 标记 ✅ -> inspect.signature(实例.方法) 会把 self 去掉 ✅
                    "sig": _text_signature(item.args, module_level=False),
                    "qualname": stmt.name + "." + item.name,
                    "cls": stmt.name,
                }
                # **方法参数也要 intern 键** ✅（绑定代码要用 ✅）
                for pname in list(self_params.get("names", [])) + list(self_params.get("kwonly", [])):
                    key_names.append(pname)
                key_names.extend(sorted(gen.global_names))
                result.plans.append(FunctionPlan(item.name, True, ""))
            elif isinstance(item, ast.AsyncFunctionDef):
                if item.name in seen_method_names:
                    class_broken = "类里有重名方法：" + item.name
                    break
                seen_method_names.add(item.name)
                # **`async` 方法** ✅ —— 编译不了 ✅ 但可以**只回退它自己** ✅（挂到类上 ✅）。
                result.plans.append(FunctionPlan(item.name, False, "async 方法（回退成源码 ✅）"))
                segment = _source_segment(source, item, dedent=True)
                if segment:
                    class_info["fallback_methods"].append((item.name, segment, item.lineno))
                continue
            elif isinstance(item, (ast.If, ast.Try, ast.For, ast.While, ast.With)):
                # **类体里的控制流** ✅（`if sys.version_info >= ...: def foo(...)` 这种 ✅）——
                # 与类体 import 同一套：exec 到临时命名空间 ✅，再把名字抄成类属性 ✅。
                # 里面的方法会变成**普通 Python 函数** ✅（语义正确 ✅ 只是没 AOT ✅）。
                segment = _source_segment(source, item, dedent=True)
                if segment:
                    class_info["imports"].append(segment)
                continue
            elif isinstance(item, ast.ImportFrom):
                # **类体里的 `from x import y`** ✅ —— 名字会变成**类属性** ✅。
                # 记下源码 ✅，建类时 exec 到一个临时命名空间 ✅，再把里面所有名字挂到类上 ✅。
                segment = _source_segment(source, item, dedent=True)
                if segment:
                    class_info["imports"].append(segment)
                continue
            elif isinstance(item, ast.ClassDef):
                # **类体里的类** ✅ —— 用**源码 exec** ✅（在 maker 里建完之后挂到外层类上 ✅）
                inner_source = _source_segment(source, item, dedent=True)
                if not inner_source:
                    raise Unsupported("类体里的类（取不到源码）")
                class_info["inner_classes"].append((item.name, item.lineno, inner_source))
                _class_assigned.add(item.name)
            elif isinstance(item, ast.Expr):
                # **类体里的独立表达式** ✅（`_months.insert(0, ...)` 这种 ✅）——
                # 建类后按源码执行 ✅（类命名空间当 locals ✅）。文档字符串跳过 ✅。
                if isinstance(item.value, ast.Constant):
                    continue
                _segment = _source_segment(source, item, dedent=True)
                if not _segment:
                    class_broken = "类体语句取源码失败：Expr"
                    break
                class_info.setdefault("expr_stmts", []).append((_segment, item))
                continue
            elif isinstance(item, ast.Delete) and all(isinstance(_t, ast.Name) for _t in item.targets):
                # **类体 `del name`** ✅：建类后把属性删掉 ✅（以前整类回退 ✅）。
                class_info.setdefault("dels", []).append(
                    ([_t.id for _t in item.targets], getattr(item, "lineno", 0))
                )
                continue
            elif isinstance(item, (ast.Assign, ast.AnnAssign)):
                # **类属性** ✅（含带注解的 `x: int = 0` ✅ —— 真实代码里到处是 ✅）
                if isinstance(item, ast.AnnAssign):
                    if not isinstance(item.target, ast.Name):
                        class_broken = "类体语句：AnnAssign（目标不是简单名字）"
                        break
                    if item.value is None:
                        # **`from __future__ import annotations`** ✅ -> 注解**不求值** ✅
                        # （CPython 存字符串 ✅ / PEP 649 惰性 ✅）；我们**别去 exec** ✅，
                        # 否则会在模块体跑之前就求值 ✅ -> `NameError` ✅（实测 ✅）。
                        if _future_annotations:
                            continue
                        # **只有注解、没有值** ✅（`x: int` ✅）—— 它**不建属性** ✅，
                        # 只往 `__annotations__` 里加一条 ✅。记下源码 ✅，建类时统一 exec 一次 ✅。
                        segment = _source_segment(source, item, dedent=True)
                        if segment:
                            class_info["ann_only"].append(segment)
                        # **元类建类分支要在建类前把注解放进命名空间** ✅
                        # （`typing.NamedTuple` 的元类直接读 ns['__annotations__'] 生成字段 ✅）。
                        class_info.setdefault("ann_entries", []).append(
                            (item.target.id, ast.unparse(item.annotation))
                        )
                        continue
                    _attr_ir = builder.build_expr(item.value)
                    class_info["attrs"].append((item.target.id, _attr_ir, ast.unparse(item.value), item.value))
                    _class_assigned.add(item.target.id)
                    # **带值的注解也要进 `__annotations__`** ✅（`y: int = 0` ✅）——
                    # 以前只记无值注解 ✅ -> `dataclasses` 看不到字段 ✅（实测：生成 `__init__(self)` ✅
                    # -> `P.__init__() takes 2 positional arguments but 3 were given` ✅）。
                    # 只放**注解** ✅（值由 attrs 求值 ✅ —— 两处都放会重复求值 ✅，
                    # 引用类作用域时还会 NameError ✅）。
                    class_info.setdefault("ann_only", []).append(
                        ast.unparse(item.target) + ": " + ast.unparse(item.annotation)
                    )
                    class_info.setdefault("ann_entries", []).append(
                        (item.target.id, ast.unparse(item.annotation))
                    )
                else:
                    target = item.targets[0]
                    if isinstance(target, ast.Name):
                        _attr_ir = builder.build_expr(item.value)
                        class_info["attrs"].append((target.id, _attr_ir, ast.unparse(item.value), item.value))
                        _class_assigned.add(target.id)
                    elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(
                        item.value, (ast.Tuple, ast.List)
                    ) and len(target.elts) == len(item.value.elts) and all(
                        isinstance(elt, ast.Name) for elt in target.elts
                    ):
                        # **类体里的元组解包赋值** ✅（`a, b = 1, 2` ✅）—— 逐个变成类属性 ✅
                        for name_node, value_node in zip(target.elts, item.value.elts):
                            class_info["attrs"].append(
                                (name_node.id, builder.build_expr(value_node), ast.unparse(value_node), value_node)
                            )
                            _class_assigned.add(name_node.id)
                    elif (
                        isinstance(target, (ast.Tuple, ast.List))
                        and target.elts
                        and all(isinstance(elt, ast.Name) for elt in target.elts)
                    ):
                        # **类体里的解包赋值** ✅（`a, b = f()` ✅ —— 右边不是字面量也没关系 ✅）：
                        # 建类时求值一次 ✅ 再逐个 SetAttr ✅（以前整类回退 ✅）。
                        _names = [elt.id for elt in target.elts]
                        class_info.setdefault("unpacks", []).append(
                            (_names, builder.build_expr(item.value), ast.unparse(item.value), item.value)
                        )
                        _class_assigned.update(_names)
                    elif isinstance(target, (ast.Subscript, ast.Attribute)):
                        # **下标/属性赋值** ✅（`dispatch[int] = save_long` ✅）——
                        # 建类时按源码执行这一条 ✅（类命名空间当 locals ✅）。
                        _segment = _source_segment(source, item, dedent=True)
                        if not _segment:
                            class_broken = "类体语句取源码失败：" + ast.unparse(item)[:60]
                            break
                        class_info.setdefault("expr_stmts", []).append((_segment, item))
                        continue
                    else:
                        class_broken = "类属性赋值目标不是简单名字"
                        break
        if not class_broken:
            # **类属性值** ✅：以前一律 `const_expr(ir.get("value"))` ✅ -> 非 const 节点被**静默写成 None** ✅
            # （实测：`__match_args__ = ("x", "y")` -> None ✅）。现在：
            # - 常量容器（元组/列表/集合 ✅）直接生成常量表达式 ✅；
            # - 其他表达式 -> 建类时 `PyRun_String(..., Py_eval_input)` 求值 ✅（类体里常见 ✅）；
            # - 引用了**类作用域里已绑定的名字**（`a = 1; b = a + 1`）/ 枚举类 / 类体有 import ✅
            #   -> 整类源码回退 ✅（语义优先 ✅）。
            # **属性名 -> 行号** ✅：非 const 属性可以引用**前面**的普通类属性 ✅
            # （codegen 把已设置的属性也放进类体命名空间 ✅）。
            _attr_lines = {
                _e[0]: getattr(_e[3] if len(_e) > 3 else None, "lineno", 0)
                for _e in class_info.get("attrs") or ()
            }
            for _names, _uir, _usrc, _unode in class_info.get("unpacks") or ():
                for _nm in _names:
                    _attr_lines[_nm] = getattr(_unode, "lineno", 0)

            def _visible_at(_nm: str, _line: int, _own: set) -> bool:
                if _nm in _own:
                    return True
                _mline = _class_method_lines.get(_nm, 0)
                if _mline and _mline < _line:
                    return True
                _aline = _attr_lines.get(_nm, 0)
                return bool(_aline and _aline < _line)

            for _entry in class_info.get("attrs") or ():
                _attr_name, _attr_ir = _entry[0], _entry[1]
                if codegen.const_value_expr(_attr_ir) is not None:
                    continue
                if _enum_like or class_info.get("imports"):
                    class_broken = "类属性值不是常量：" + _attr_name
                    break
                _value_node = _entry[3]
                _loads = {
                    _n.id for _n in ast.walk(_value_node)
                    if isinstance(_n, ast.Name) and isinstance(_n.ctx, ast.Load)
                }
                # **类作用域里的名字** ✅：只有“**前面**定义的方法”能在求值时看见 ✅
                # （codegen 会把方法对象放进类体命名空间 ✅）；引用后面的名字/属性名 -> 整类回退 ✅。
                _attr_line = getattr(_value_node, "lineno", 0)
                _unresolved = sorted(
                    _nm for _nm in (_loads & _class_assigned)
                    if not _visible_at(_nm, _attr_line, {_attr_name})
                )
                if _unresolved:
                    class_broken = (
                        "类属性引用了类作用域里稍后定义的名字：" + _attr_name
                        + "（" + ", ".join(_unresolved[:4]) + "）"
                    )
                    break
                if any(isinstance(_n, (ast.Await, ast.Yield, ast.YieldFrom)) for _n in ast.walk(_value_node)):
                    class_broken = "类属性值不是常量：" + _attr_name
                    break

            for _names, _uir, _usrc, _unode in class_info.get("unpacks") or ():
                if class_broken:
                    break
                if _enum_like or class_info.get("imports"):
                    class_broken = "类体解包赋值（枚举类或类体有 import）：" + _names[0]
                    break
                _uline = getattr(_unode, "lineno", 0)
                _uloads = {
                    _n.id for _n in ast.walk(_unode)
                    if isinstance(_n, ast.Name) and isinstance(_n.ctx, ast.Load)
                }
                _ubad = sorted(
                    _nm for _nm in (_uloads & _class_assigned)
                    if not _visible_at(_nm, _uline, set(_names))
                )
                if _ubad:
                    class_broken = (
                        "类体解包赋值引用了类作用域里稍后定义的名字：" + _names[0]
                        + "（" + ", ".join(_ubad[:4]) + "）"
                    )
                    break
                if any(isinstance(_n, (ast.Await, ast.Yield, ast.YieldFrom)) for _n in ast.walk(_unode)):
                    class_broken = "类体解包赋值：" + _names[0]
                    break

            for _esrc, _enode in class_info.get("expr_stmts") or ():
                if class_broken:
                    break
                if _enum_like or class_info.get("imports"):
                    class_broken = "类体下标/属性赋值（枚举类或类体有 import）：" + ast.unparse(_enode)[:50]
                    break
                _eline = getattr(_enode, "lineno", 0)
                _eloads = {
                    _n.id for _n in ast.walk(_enode)
                    if isinstance(_n, ast.Name) and isinstance(_n.ctx, ast.Load)
                }
                _ebad = sorted(
                    _nm for _nm in (_eloads & _class_assigned)
                    if not _visible_at(_nm, _eline, set())
                )
                if _ebad:
                    class_broken = (
                        "类体下标/属性赋值引用了类作用域里稍后定义的名字："
                        + ast.unparse(_enode)[:40]
                        + "（" + ", ".join(_ebad[:4]) + "）"
                    )
                    break
                if any(isinstance(_n, (ast.Await, ast.Yield, ast.YieldFrom)) for _n in ast.walk(_enode)):
                    class_broken = "类体下标/属性赋值：" + ast.unparse(_enode)[:40]
                    break

            for _dnames, _dline in class_info.get("dels") or ():
                if class_broken:
                    break
                if _enum_like or class_info.get("imports"):
                    class_broken = "类体 del（枚举类或类体有 import）"
                    break
                def _defined_before(_nm):
                    # **属性**或**方法**都算 ✅：类体 `del` 可以删掉前面定义的名字 ✅。
                    _line = _attr_lines.get(_nm) or _class_method_lines.get(_nm)
                    return bool(_line) and _line < _dline

                _dbad = sorted(_nm for _nm in _dnames if not _defined_before(_nm))
                if not _dbad:
                    _redefined = sorted(
                        _nm for _nm in _dnames
                        if (_attr_lines.get(_nm) or 0) > _dline
                        or (_class_method_lines.get(_nm) or 0) > _dline
                    )
                    if _redefined:
                        class_broken = "类体 del 之后又重新定义：" + ", ".join(_redefined[:4])
                        break
                if _dbad:
                    class_broken = "类体 del 删除了还没定义的名字：" + ", ".join(_dbad[:4])
                    break

        if class_broken:
            segment = _source_segment(source, stmt)
            if segment:
                fallback_classes.append((stmt.lineno, segment))
                class_order = [
                    (pos, name, True if name == stmt.name else is_fb)
                    for (pos, name, is_fb) in class_order
                ]
                result.plans.append(FunctionPlan(stmt.name, False, class_broken))
                continue
            result.module_ok = False
            result.module_reason = class_broken
            return result
        if _enum_like:
            class_info["ns_attrs"] = list(class_info.get("attrs") or [])
            class_info["attrs"] = []
        result.classes.append(class_info)

    # --- 模块级 body ✅ ---
    module_gen = None
    if module_body_plan:
        try:
            # **按源码顺序**搭 IR ✅：普通语句照旧 ✅；顶层 def 分成两类 ✅：
            # AOT 函数（init 里已挂好）-> pass ✅；回退 def -> 在**源码位置** exec 源码 ✅
            # （修“模块体调用回退函数 NameError” ✅ —— 实测生成器/装饰器/async def ✅）。
            # **回退 def 的占位替换** ✅：控制流里的回退 def 可能含 yield 等不支持的构造 ✅，
            # 直接 `builder.build_stmt` 会抛 Unsupported ✅ -> 整个模块回退 ✅。
            # 换成 `FallbackDef` 占位 ✅ -> codegen 在语句位置 exec 源码 ✅（模块仍可 AOT ✅）。
            class _FallbackDefSwap(ast.NodeTransformer):
                def _swap(self, node):
                    _site = inner_sites.get(
                        (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
                    )
                    if _site is not None and _site.get("fallback_source"):
                        _mark = builder.FallbackDef()
                        _mark.name = node.name
                        return ast.copy_location(_mark, node)
                    return node

                def visit_FunctionDef(self, node):
                    return self._swap(node)

                def visit_AsyncFunctionDef(self, node):
                    return self._swap(node)

            _swapper = _FallbackDefSwap()
            _body_nodes = []
            for _item in module_body_plan:
                _kind, _obj = _item[0], _item[1]
                if _kind == "exec":
                    _body_nodes.append(
                        ir.node("exec_stmt", source=_item[2], filename=str(path))
                    )
                    continue
                if _kind == "stmt":
                    _body_nodes.append(builder.build_stmt(_swapper.visit(_obj)))
                    continue
                _item = None
                for _key in (_obj.name, _obj.name + "#" + str(getattr(_obj, "lineno", 0))):
                    if _key in result.fallback_code:
                        _item = result.fallback_code.pop(_key)
                        break
                if _item and _item.get("source"):
                    _body_nodes.append(
                        ir.node("fallback_def", source=_item["source"], filename=_item.get("filename", "<crft>"))
                    )
                else:
                    _body_nodes.append(ir.node("pass"))
            module_ir = ir.node("module", body=_body_nodes)
            module_gen = codegen.FunctionGen(
            "<module>", None, [], Scope(name="<module>"), consts,
            package=module_name.rpartition(".")[0],
            lambda_names=lambda_names,
            mdef_names=mdef_names,
            inner_sites=inner_sites,
            # 模块体里的 `len(x)` 同样要认模块级绑定（模块自己可能定义 len）
            module_names=module_globals,
        )
            # **模块体是在这里就地生成的** ✅ -> 控制流里的类要先能查到源码 ✅
            module_gen.inline_class_sources = dict(result.inline_class_sources)
            for stmt in module_ir.get("body", []):
                module_gen.emit_stmt(stmt)
                # **每条语句结束时的行数** ✅ —— 类要按源码位置插进模块体 ✅
                module_gen.stmt_marks.append(len(module_gen.lines))
        except Unsupported as exc:
            result.module_ok = False
            result.module_reason = exc.reason
            return result

    if module_gen is not None:
        key_names.extend(sorted(module_gen.global_names))
        result.genexp_sources.update(module_gen.genexp_sources)
    result.body_marks = list(module_gen.stmt_marks) if module_gen is not None else []
    result.module_annotations = list(module_annotations)
    result.module_annotation_strings = list(module_annotation_strings)
    # **类信息总表** ✅（属性槽位快路径用 ✅）—— 必须在生成函数**之后**汇总 ✅，
    # 因为那时才知道每个类最终有哪些槽位 ✅；生成函数时先用**声明好的**表 ✅。
    result.key_names = key_names
    result.module_gen = module_gen
    result.decorated_functions = decorated_functs
    result.fallback_classes = fallback_classes
    result.class_order = class_order
    # **单阶段模块** ✅ —— init 直接返回**模块对象** ✅（PyModule_New ✅）
    # → stub 的 is_def 判定为假 ✅ → 直接返回模块 ✅ → 模块体已在 init 里执行 ✅
    # → meta.json 标 exec_done ✅ → 引导模块不再调 exec_def ✅（否则会重跑 ✅）。
    try:
        result.c_source = codegen.generate_module_single_phase(
        module_name,
        result.init_symbol,
        result.functions,
        key_names,
        module_gen,
        None,
        result.fallback_code,
        result.classes,
        consts,
        result.func_meta,
        result.genexp_sources,
        result.decorated_functions,
            source_file=result.source_path,
            fallback_classes=result.fallback_classes,
            class_order=result.class_order,
            body_marks=result.body_marks,
            inline_class_sources=result.inline_class_sources,
            module_annotations=module_annotations,
            module_annotation_strings=module_annotation_strings,
        class_factories=result.class_factories,
        )
    except Unsupported as exc:
        # **生成期的不支持** ✅（例如池里的常量类型 ✅）-> 模块级回退 ✅ 不能崩 ✅
        result.module_ok = False
        result.module_reason = "代码生成：" + exc.reason
        return result
    result.consts = consts
    return result

def _verify_init_symbol(pyd: Path, init_symbol: str) -> None:
    """**产物自检** ✅：加载 DLL/DSO 并确认它导出了 `init_symbol` ✅。

    只在**构建期**做 ✅（不会调用 init ✅ —— 只是把模块映射进来 ✅）。
    """
    import ctypes as _ctypes
    import os as _os

    lib_type = getattr(_ctypes, "WinDLL", None) if _os.name == "nt" else getattr(_ctypes, "CDLL", None)
    lib_type = lib_type or _ctypes.CDLL
    try:
        lib = lib_type(str(pyd))
    except OSError as exc:
        raise RuntimeError("产物无法加载（" + str(pyd) + "）：" + str(exc)) from exc
    try:
        getattr(lib, init_symbol)
    except AttributeError as exc:
        raise RuntimeError(
            "产物缺少入口符号 " + init_symbol + "（" + str(pyd) + "）"
            + " —— 编译/链接返回成功但符号没导出，多半是复用了旧的 .obj"
        ) from exc


def build_pyd(module_compile: ModuleCompile, out_dir: Path, python_prefix: Path | None = None,
              alias_init: str | None = None, fingerprint: str | None = None,
              stamp_path: Path | None = None) -> Path:
    """把生成的 C 编译成 .pyd ✅（工具链由**平台接口**提供 ✅ —— M6 ✅）。

    产物文件名用 **init 符号的末段** ✅（crft_<hash>.pyd ✅）——
    这样标准的 ExtensionFileLoader 也能按名字找到 PyInit ✅（开发期测试方便 ✅）；
    打包后由 crft_loader 按 meta.json 里的 init 显式调用 ✅（不依赖文件名 ✅）。
    """
    python_prefix = Path(python_prefix or sys.base_prefix)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = module_compile.init_symbol[len("PyInit_"):]
    c_path = out_dir / (stem + ".c")
    # **扩展后缀由平台决定** ✅（Windows .pyd ✅ / Linux .so ✅）
    pyd_path = out_dir / (stem + platforms.current().extension_suffix)
    # **增量** ✅：指纹一致且产物在 ✅ -> 跳过编译 ✅（省掉 cl + link ✅）。
    if fingerprint and stamp_path is not None and pyd_path.is_file():
        try:
            if stamp_path.read_text(encoding="utf-8").strip() == fingerprint:
                return pyd_path
        except OSError:
            pass
    if alias_init:
        # **必须带上 fallback_code 与 classes** ✅ —— 漏传 ✅ 会丢掉类与回退函数 ✅
        module_compile.c_source = codegen.generate_module_single_phase(
            module_compile.module_name,
            module_compile.init_symbol,
            module_compile.functions,
            module_compile.key_names,
            module_compile.module_gen,
            alias_init=alias_init,
            fallback_code=module_compile.fallback_code,
            classes=module_compile.classes,
            consts=module_compile.consts,
            func_meta=module_compile.func_meta,
            genexps=module_compile.genexp_sources,
            decorated_functions=module_compile.decorated_functions,
            source_file=module_compile.source_path,
            fallback_classes=module_compile.fallback_classes,
            class_order=module_compile.class_order,
            body_marks=module_compile.body_marks,
            module_annotations=module_compile.module_annotations,
            module_annotation_strings=module_compile.module_annotation_strings,
        )
    c_path.write_text(module_compile.c_source, encoding="utf-8", newline="")
    (out_dir / HEADER_NAME).write_text(RUNTIME_H, encoding="utf-8", newline="")

    # **只认平台接口** ✅（M6 ✅）—— 工具链细节在 platforms/windows.py ✅
    plat = platforms.current()
    plat.build_extension(c_path, pyd_path, python_prefix)
    pyd = pyd_path
    if not pyd.is_file():
        raise RuntimeError("未生成 .pyd：" + str(pyd))
    # **产物自检：必须真的导出 init 符号** ✅（#198 ✅）——
    # 实测出现过"cl/link 都返回 0 ✅ 但产物里没有 PyInit_xxx" ✅（比如**复用了旧的 .obj** ✅），
    # 那种坏产物会在**导入时**才炸 ✅（甚至只报一句 `function 'PyInit_...' not found` ✅），
    # 排查成本极高 ✅。这里**立刻**检查 ✅，把静默坏产物变成响亮的失败 ✅。
    _verify_init_symbol(pyd, module_compile.init_symbol)
    if fingerprint and stamp_path is not None:
        try:
            stamp_path.write_text(fingerprint, encoding="utf-8")
        except OSError:
            pass
    return pyd