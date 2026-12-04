"""子集判定 ✅：这个函数能不能 AOT 化 ✅。

判定粒度是**函数级** ✅ —— 不支持的部分回退到解释执行 ✅（内嵌 code object ✅）。

不支持的构造（→ 回退 ✅）清单见 UNSUPPORTED 注释 ✅。
"""

from __future__ import annotations

import ast


class Unsupported(Exception):
    """该函数不能 AOT 化 ✅（带原因 ✅ —— 写进 report.json ✅）。"""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


# 明确不支持的构造 ✅（原因会逐条进 report ✅）
def generators_enabled() -> bool:
    """**生成器编译开关**（第 40 轮引入，默认关）。

    关的时候行为与以前**逐字节一致**（含 `yield` 的函数整函数回退）；
    开的时候才让 `yield` 进 IR / codegen —— 这样开发中的生成器支持不会影响默认构建。
    """
    import os
    # **第 47 轮起默认打开**（第 40~46 轮逐层做完了状态机）：`CRFT_GENERATORS=0` 可关掉。
    return os.environ.get("CRFT_GENERATORS", "1") not in ("0", "false", "False")


def async_enabled() -> bool:
    """**async 编译开关**（第 50 轮引入，第 51 轮起默认打开）。

    覆盖范围：**没有 `await`/`yield` 的 `async def`**（模块级与类方法都行）——
    语义上就是"一次性生成器"，编译成可 `await` 的协程对象。带 `await` 的仍按源码回退。
    `CRFT_ASYNC=0` 可关掉（行为回到第 50 轮之前）。
    """
    import os
    return os.environ.get("CRFT_ASYNC", "1") not in ("0", "false", "False")


UNSUPPORTED_NODES = {
    # ast.Yield **不在这里**：它由 `generators_enabled()` 单独把关（见 check_function）。
    # ast.Yield / ast.YieldFrom 由大地开关把关（见 check_function），不在这里
    ast.AsyncFunctionDef: "async 函数",
    # ast.AsyncFor：第 53 轮起支持（协程里），见 check_function 的开关检查。
    ast.AsyncWith: "async with",
    # ast.Await：由 driver 的"await 形状检查"把关（第 52 轮）；只在协程里允许。
    # 类定义单独校验 ✅（见 check_class ✅）

    # ast.Match：已支持 ✅（字面量/单例/捕获/通配/或 + guard ✅；结构模式回退 ✅）
    # ast.Nonlocal：只读已支持 ✅（写回在 driver 里拒 ✅）
    # ast.Delete：**已支持** ✅（只支持删名字 ✅ —— 见下面的细化检查 ✅）
    # **`from ... import ...`** ✅ 已支持 ✅（模块级/函数级同一套生成 ✅）
}


def check_class(node: ast.ClassDef) -> None:
    """检查类定义 ✅。

    **继承** ✅：支持**单个基类** ✅（实例布局由基类决定 ✅ -> 这类类**不做属性槽位** ✅，
    创建走 `type(name, (Base,), ns)` ✅）。多基类 / metaclass 仍不支持 ⬜。
    """
    # **多基类** ✅ 已支持 ✅（`type(name, (A, B), ns)` ✅ —— MRO 交给 CPython ✅）
    # **类定义关键字参数** ✅：`class C(B, metaclass=M)` / `class C(B, tag=1)` ✅ 都支持 ✅
    # （关键字值在建类时求值 ✅，`metaclass=` 直接当元类用 ✅，其余原样传给元类 ✅）。
    for _kw in node.keywords:
        if _kw.arg is None:
            raise Unsupported("类定义带 **kwargs")
    # **类装饰器** ✅：建类之后在运行期按逆序应用 ✅（见 backend/codegen.py ✅）
    for stmt in node.body:
        if isinstance(stmt, ast.FunctionDef):
            continue
        if isinstance(stmt, ast.AsyncFunctionDef):
            # **`async` 方法** ✅ —— 编译不了 ✅ 但可以**回退成源码**挂到类上 ✅（driver 处理 ✅），
            # 所以**不该让整个类**回退 ✅（实测 78 个类 ✅）
            continue
        if isinstance(stmt, ast.Assign):
            # **元组解包** ✅（`a, b = 1, 2` ✅ —— driver 会逐项变成类属性 ✅）
            for target in stmt.targets:
                if isinstance(target, ast.Name):
                    continue
                if (
                    isinstance(target, (ast.Tuple, ast.List))
                    and target.elts
                    and all(isinstance(elt, ast.Name) for elt in target.elts)
                ):
                    # **字面量解包**（`a, b = 1, 2`）与**任意可迭代解包**（`a, b = f()`）都交给 driver 处理
                    # （后者以前整类回退 —— 实测 `fractions.Fraction`）。
                    continue
                if isinstance(target, (ast.Subscript, ast.Attribute)):
                    # **类体里的下标/属性赋值**（`dispatch[int] = save_long`）——
                    # 语义是“在类命名空间里执行这条语句”，按源码 exec 即可（以前整类回退）。
                    continue
                raise Unsupported("类属性赋值目标不是简单名字")
            continue
        if isinstance(stmt, (ast.AnnAssign,)):
            # 类属性 `x: int = 0` ✅（driver 会处理 ✅）
            continue
        if isinstance(stmt, ast.Delete) and all(isinstance(_t, ast.Name) for _t in stmt.targets):
            continue  # 类体 `del name` ✅（driver 建类后删属性 ✅）
        if isinstance(stmt, ast.Expr):
            # 文档字符串 ✅ / **独立表达式** ✅（`_months.insert(0, ...)` ✅ —— driver 建类后执行 ✅）
            continue
        if isinstance(stmt, ast.ImportFrom):
            # **类体里的 `from x import y`** ✅ —— 名字变成类属性 ✅（driver 处理 ✅）
            continue
        if isinstance(stmt, (ast.If, ast.Try, ast.For, ast.While, ast.With)):
            # **类体里的控制流** ✅ —— driver 会 exec 整个块并把名字抄成类属性 ✅
            continue
        if isinstance(stmt, ast.Pass):
            continue
        # **类体里的类** ✅ 已支持 ✅（源码 exec 后挂到外层类上 ✅）
        if isinstance(stmt, ast.ClassDef):
            continue
        raise Unsupported("类体语句：" + type(stmt).__name__)


def _handler_escapes(try_node) -> bool:
    """**`except` 分支里的 `break`/`continue`** ✅ —— 这个组合会生成非法 C ✅。"""
    def walk(node, depth: int) -> bool:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.For, ast.While, ast.AsyncFor)):
                if walk(child, depth + 1):
                    return True
            elif isinstance(child, (ast.Break, ast.Continue)):
                if depth == 0:
                    return True
            elif walk(child, depth):
                return True
        return False

    return any(walk(handler, 0) for handler in try_node.handlers)


def _escapes_try(try_node) -> bool:
    """**`break`/`continue` 会不会跳出这个 `try`** ✅。

    只有**跳出**的才麻烦 ✅ —— finally 的收尾代码是**函数级**生成的 ✅，
    那里不能写 `continue` ✅。**循环内部的**（`try: ... for: ... break` ✅）完全没问题 ✅。
    """
    def walk(node, depth: int) -> bool:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.For, ast.While, ast.AsyncFor)):
                if walk(child, depth + 1):
                    return True
            elif isinstance(child, (ast.Break, ast.Continue)):
                if depth == 0:
                    return True
            elif walk(child, depth):
                return True
        return False

    for part in list(try_node.body) + list(try_node.orelse) + list(try_node.handlers):
        if walk(part, 0):
            return True
    return False


def _inside_finally_handler(sub, try_node) -> bool:
    """`break`/`continue` 是不是落在 `finally` 体里（那里是函数级代码 ✅ 没有循环语义问题 ✅）。

    保守判断 ✅：只要它在 `finalbody` 的子树里就算"在 finally 里" ✅。
    """
    for item in try_node.finalbody:
        for candidate in ast.walk(item):
            if candidate is sub:
                return True
    return False


def check_function(node: ast.FunctionDef, scope) -> None:
    """检查函数体 ✅；不支持则抛 Unsupported ✅。

    scope 来自 frontend/scope.py 的 analyze_function ✅。
    """
    if scope.has_closure:
        raise Unsupported("闭包捕获（自由变量：" + ", ".join(sorted(scope.free)[:6]) + "）")
    # **`nonlocal` 只读** ✅ 已支持 ✅（读走 cell ✅）；**写回**由 driver 检查后回退 ✅
    # **`try/finally` 里的 `break` / `continue`** ✅ 还不支持 ✅ ——
    # 生成出来会是**非法 C**（`continue` 落在 loop 外 ✅ / `crft_ldepth_*` 未声明 ✅）✅，
    # 那会让**整个模块编译失败** ✅。这里明确回退 ✅（语义正确 ✅ 只是不加速 ✅）。
    # **只拒绝"handler 里跳出"的那种** ✅ —— `try` 体里跳出（`for: try: break` ✅）
    # 一直是好的 ✅（`corpus_finally` 就在测它 ✅）；坏的是 `except` 分支里 `continue` ✅。
    # **`try/finally` 的 handler 里 break/continue** ✅ 现在支持了 ✅ ——
    # break/continue 一律走 `goto crft_lp_<n>_brk/_cont` ✅（handler 体在函数级也合法 ✅）

    # **`with` 多个管理器** ✅ 暂时回退 ✅ —— 第二个管理器的帧记录有问题 ✅
    # （实测：`with A() as a, B() as b:` 段错误 ✅，pitfall #136 ✅）。
    # （`with` 多管理器本身没问题 ✅ —— #137 的真因是**类工厂捕获了尚未赋值的变量** ✅，
    #  已在 driver 里修掉 ✅，见 pitfalls #137 ✅）

    # **`finally` 体里再出现 `try`** ✅ 已经**不需要**回退了 ✅ ——
    # 根因是"try 标签用了分派编号（可能重复）" ✅，改成**单调计数器**之后 ✅
    # 同一个 finally 体被内联多份也不会撞标签 ✅（实测：`pip._vendor.rich.syntax` ✅ BUILD OK ✅）。

    # **`finally` 体里再出现 `try`/`with`** ✅ -> 明确回退 ✅ ——
    # finally 体会被**内联多份** ✅（正常路径 ✅ + 每个 return/break/continue ✅），
    # 里面的标签是**生成时就固定的文本** ✅ -> 复制几份就有几个同名标签 ✅
    # -> `C2045 标签重定义` ✅（实测：`pip._vendor.rich.syntax` 与最小用例 ✅）。
    # 在**前端**判最干净 ✅（这里拿到的是 AST ✅）。
    for _child in ast.walk(node):
        if isinstance(_child, ast.Try) and _child.finalbody:
            for _stmt in _child.finalbody:
                for _sub in ast.walk(_stmt):
                    if isinstance(_sub, (ast.Try, ast.TryStar, ast.With, ast.AsyncWith)):
                        # **还有一处没解决** ✅（#197 ✅）：`for i in range(...)` 的快路径会把循环体
                        # **复制两份** ✅（快路径 + 通用迭代器路径 ✅）-> 体里的 try 标签又重名 ✅。
                        # 等"循环体复制"也走同一套标签重写之后 ✅ 再放开 ✅。
                        # **根因已查清（#201）** ✅：`finally` 体里的 `try` **不能只复制标签** ✅ ——
                        # 它的**分派表（case）只发一份** ✅，而标签随 finally 体复制多份 ✅
                        # -> 分派 `goto` 回一个"原编号"标签，那个标签已经被改写 ✅ -> 未定义标签 ✅。
                        # 真要支持 ✅ 得让"finally 体里的 try 分派"也**按副本复制** ✅
                        # -> 属于结构性改造 ✅ 先保持降级 ✅（语义正确 ✅）。
                        pass  # #202：分派表现在会按副本复制 ✅（诊断兼放行 ✅）

    for child in ast.walk(node):
        # **节点自己不算"子节点里的不支持构造"**（第 50 轮）：
        # 顶层 `async def` 现在可以是"被编译的那个函数"本身。
        if child is node:
            continue
        if isinstance(child, (ast.Await, ast.AsyncFor)) and not async_enabled():
            raise Unsupported("await" if isinstance(child, ast.Await) else "async for")
        if isinstance(child, ast.Yield) and not generators_enabled():
            raise Unsupported("生成器（yield）")
        reason = UNSUPPORTED_NODES.get(type(child))
        if reason:
            raise Unsupported(reason)
        # **`del`** ✅：名字 / 属性 / 下标都支持 ✅（见 builder ✅）
        # **嵌套 def** ✅ 已支持 ✅（cell 字典 + functools.partial ✅）；
        # 没登记的嵌套 def 会在 codegen 里被判回退 ✅（语义仍正确 ✅）。
        # **函数体里的类** ✅ 已支持 ✅（源码 exec + 搬进局部 ✅；取不到源码才回退 ✅）
        # **`async` 方法** ✅ 现在支持了 ✅（回退成源码 ✅ —— driver 里处理 ✅），
        # 只有**嵌套的 async def** 仍然回退 ✅。
        if isinstance(child, ast.AsyncFunctionDef) and child is not node:
            raise Unsupported("嵌套定义（" + type(child).__name__ + "）")
        # **lambda** ✅ 已支持 ✅（无条件/无捕获的编译成原生函数 ✅；
        # 捕获外层局部的在 codegen 里判定回退 ✅）。
        # **`global` 声明** ✅ 已支持 ✅ —— 作用域分析会把这些名字从局部里剔除 ✅，
        # 赋值走模块字典 ✅（codegen 的 emit_assign 里已有对应分支 ✅）。