"""IR 优化遍（语句级）。

为什么单独一个模块：**IR 上原来没有任何"遍"** —— 常量折叠写在 builder 里，
整数判定写在 intflow 里（AST 级），形状快路径写在 codegen 里（发射期）。
性能因此完全依赖"每条语法形状配一条专用 emitter"，而**折叠/剪枝**这类
与后端无关的变换无处安放。这里给它们一个家。

本遍做的三件事（都是**语义无损**的，只删掉本来就不可能执行的东西）：

    1. 常量条件折叠   if <真常量>: ... else: ...  -> 只留那一支
                     while <假常量>: ... else: ... -> 只留 else（零次迭代）
    2. 不可达剪除     return/raise/break/continue 之后的同层语句不再生成
                     （以前照样生成 C：实测 return 之后的算术与 print 都在）
    3. 恒真 assert    assert <真常量> 直接丢掉（它永远不触发）

**故意不做的**：

    - 不碰**模块体**（driver 按语句下标对齐 fallback/类插入点，见 stmt_marks），
      只作用于函数体 / 嵌套函数体 / 方法体；
    - 不做跨语句的数据流（常量传播、CSE、DCE 依赖可达性）。那需要块级作用域与
      活跃性信息，属于 IR 数据模型改造（见 docs/architecture.md 的下一步）。
    - 不动"字符串常量折叠"：那是已记录的取舍（ROADMAP #448）。
"""

from __future__ import annotations

import os

from . import ir
from .frontend.subset import Unsupported

# **无条件跳出的语句**：同层它后面的语句不可达。
TERMINALS = frozenset({"return", "raise", "break", "continue"})


def simplify_body(body) -> list:
    """简化一个语句列表（函数体 / 分支体 / 循环体 / handler 体都走这里）。

    返回**新列表**（可能变短）；入参里的节点可能被就地改写（data 里的语句表）。
    """
    return _prune(_simplify_list(list(body or ())))


def _simplify_list(body) -> list:
    out: list = []
    for stmt in body:
        out.extend(simplify_stmt(stmt))
    return out


def _prune(stmts: list) -> list:
    """剪掉同层 terminator 之后的语句。"""
    if not any(stmt is not None and stmt.kind in TERMINALS for stmt in stmts):
        return stmts
    kept: list = []
    for stmt in stmts:
        kept.append(stmt)
        if stmt is not None and stmt.kind in TERMINALS:
            break
    return kept


def simplify_stmt(stmt) -> list:
    """把一个语句简化成 0..n 个语句。"""
    if stmt is None or not isinstance(stmt, ir.Node):
        return [stmt] if stmt is not None else []
    kind = stmt.kind

    if kind == "if":
        test = stmt.kids[0] if stmt.kids else None
        body = simplify_body(stmt.get("body"))
        orelse = simplify_body(stmt.get("orelse"))
        if test is not None and test.kind == "const":
            # **常量条件**：选中的那一支本来就会执行，另一支本来就不会
            chosen = body if test.get("value") else orelse
            return list(chosen)
        stmt.data["body"] = body
        stmt.data["orelse"] = orelse
        return [stmt]

    if kind == "while":
        body = simplify_body(stmt.get("body"))
        orelse = simplify_body(stmt.get("orelse"))
        test = stmt.kids[0] if stmt.kids else None
        if test is not None and test.kind == "const" and not test.get("value"):
            # **一次都不进** -> 只剩 else（Python 语义：正常结束才跑 else）
            return list(orelse)
        stmt.data["body"] = body
        stmt.data["orelse"] = orelse
        return [stmt]

    if kind == "for":
        stmt.data["body"] = simplify_body(stmt.get("body"))
        stmt.data["orelse"] = simplify_body(stmt.get("orelse"))
        return [stmt]

    if kind == "with":
        stmt.data["body"] = simplify_body(stmt.get("body"))
        return [stmt]

    if kind == "try":
        stmt.data["body"] = simplify_body(stmt.get("body"))
        stmt.data["orelse"] = simplify_body(stmt.get("orelse"))
        stmt.data["finalbody"] = simplify_body(stmt.get("finalbody"))
        for handler in stmt.get("handlers") or ():
            if handler is not None:
                handler.kids = simplify_body(handler.kids)
        return [stmt]

    if kind == "match":
        for case in stmt.get("cases") or ():
            if isinstance(case, dict) and "body" in case:
                case["body"] = simplify_body(case["body"])
        return [stmt]

    if kind in ("funcdef", "classdef"):
        if kind == "funcdef":
            stmt.data["body"] = simplify_body(stmt.get("body"))
        return [stmt]

    if kind == "assert":
        test = stmt.kids[0] if stmt.kids else None
        if test is not None and test.kind == "const" and test.get("value"):
            # **assert <真常量>** 永不触发（消息也不会求值）
            return []
        return [stmt]

    return [stmt]

# ---------- 名字绑定标注（IR 的第一份"静态事实"） ----------

#: **推导式**：它们的目标名住在这个推导式自己的作用域里（Python 3）。
COMP_KINDS = frozenset({"listcomp", "setcomp", "dictcomp", "genexp"})


def annotate_bindings(body, gen) -> None:
    """给 `name` 节点打 `binding`（就地改写，幂等）。

    值只有六种，口径与 codegen 的读路径**逐条对齐**：

        comp      推导式自己的目标名（只在该推导式体内有效）
        cell      闭包自由变量 / 只住 cell 字典的名字（读走 cell 字典）
        local     函数局部（含参数、被内层捕获的"镜像"名字 —— 读的是局部槽）
        global    `global` 声明 / 模块级绑定（读走模块字典）
        builtin   以上都不是：**可能**是内建（也可能运行期注入的全局）

    为什么值得做：codegen 现在每次都要问 `scope.locals_` / `cell_names` / `module_names`，
    同一事实散在若干处字符串判断里（遮蔽类 bug 就是这么来的）。标注之后，"这个名字是什么"
    变成 IR 上的静态属性，优化遍也能第一次据此做决定。

    注意：标注是**增量**的 —— codegen 仍然保留原有的回退判断，所以标注错也不会改语义。
    """
    scope = getattr(gen, "scope", None)
    locals_ = set(getattr(scope, "locals_", ()) or ())
    globals_ = set(getattr(scope, "globals_", ()) or ())
    cells = set(getattr(gen, "closure_names", ()) or ()) | set(getattr(gen, "cells_only", ()) or ())
    module_names = set(getattr(gen, "module_names", ()) or ())

    seen: dict = {}
    const_assigned: set = set()

    def classify(name: str, comp_stack) -> str:
        for frame in reversed(comp_stack):
            if name in frame:
                return "comp"
        if name in cells:
            return "cell"
        if name in locals_:
            return "local"
        if name in globals_ or name in module_names:
            return "global"
        return "builtin"

    def visit(node, comp_stack) -> None:
        if node is None or not isinstance(node, ir.Node):
            return
        if node.kind == "name":
            binding = classify(node.get("id"), comp_stack)
            node.data["binding"] = binding
            seen.setdefault(node.get("id"), set()).add(binding)
            return
        if node.kind == "assign" and len(node.get("targets") or ()) == 1:
            # **顺手收集"给局部赋常量"的证据** —— 传播遍据此决定要不要跑（省一次全量扫描）
            target = node.get("targets")[0]
            value = node.kids[0] if node.kids else None
            if (target is not None and target.kind == "name"
                    and value is not None and value.kind == "const"):
                const_assigned.add(target.get("id"))
        if node.kind in COMP_KINDS:
            _visit_comp(node, comp_stack)
            return
        for kid in node.kids:
            visit(kid, comp_stack)
        for value in node.data.values():
            for sub in ir.subnodes(value):
                visit(sub, comp_stack)

    def _visit_comp(node, comp_stack) -> None:
        """推导式：目标名进量子作用域；**最外层 iter 在外层作用域求值**。"""
        kids = list(node.kids)
        if node.kind == "dictcomp":
            head, gens = kids[:2], kids[2:]
        else:
            head, gens = kids[:1], kids[1:]
        frame: set = set()
        for index, triple in enumerate(gens):
            if not isinstance(triple, (tuple, list)) or len(triple) != 3:
                continue
            target, iterable, ifs = triple
            visit(iterable, comp_stack if index == 0 else comp_stack + [frame])
            names = {sub.get("id") for sub in ir.subnodes(target) if sub.kind == "name"}
            frame |= names
            inner = comp_stack + [frame]
            visit(target, inner)
            for cond in ifs or ():
                visit(cond, inner)
        inner = comp_stack + [frame]
        for item in head:
            visit(item, inner)

    for stmt in body or ():
        visit(stmt, [])

    blocked: set = set()
    for attr in ("cell_names", "closure_names", "cells_only", "deleted_locals"):
        blocked |= set(getattr(gen, attr, ()) or ())
    safe = {name for name, values in seen.items() if values == {"local"} and name not in blocked}
    return safe, bool(const_assigned & safe)

# ---------- 局部常量传播（函数体内的直线范围） ----------

#: **嵌套作用域**：传播**不进去**（里面的名字有各自的绑定，且闭包经由 cell 晚绑定）。
NESTED_SCOPE_KINDS = frozenset({"funcdef", "classdef", "lambda", "listcomp", "setcomp", "dictcomp", "genexp"})

#: **语句表字段**（body / orelse / finalbody —— 与 ir.KIND_STMT_LISTS 同源）。
KIND_STMT_LIST_KEYS = frozenset({"body", "orelse", "finalbody"})


def propagate_constants(body, safe_names=None) -> list:
    """**局部常量传播**：`x = 10` 之后，同一段直线范围里读 `x` 直接换成常量。

    为什么安全：局部变量是**快速局部**，只有本函数的赋值语句能改它；
    所以"赋值之后、下一次赋值之前"的读一定还是那个值。真正的坑是作用域 ——
    所以只传播 `safe_names`（`binding == "local"` 且不在 cell / closure / del 集合里的名字），
    并且**不进嵌套作用域**（函数 / 类 / lambda / 推导式）。

    身份也不变：替换用的常量与赋值处的常量来自**同一个常量池条目**，
    所以 `x = 1000; y = x` 之后 `y is x` 仍为真。

    替换之后**再折一遍**能折的表达式，并再跑一遍语句级简化 ——
    于是 `x = 10` + `if x > 5:` 会一路塌成只剩命中分支。
    """
    safe = set(safe_names or ())
    # **便宜的预扫**：这个函数里连"给局部赋常量"都没有，就没有传播的机会。
    # 真实模块里绝大多数函数落在这里 —— 省掉一次全量改写（实测前端 -2% 不到）。
    if not _has_const_assign(body, safe):
        return list(body or ())
    return _propagate_list(list(body or ()), {}, safe)


def _has_const_assign(body, safe_names: set, depth: int = 0) -> bool:
    """有没有 `局部 = <常量>` 这种赋值（有才值得跑传播）。

    **只看语句骨架，不进表达式** —— 预扫要是和传播一样贵，就没有意义了。
    """
    if depth > 6:
        return False
    for stmt in body or ():
        if stmt is None or not isinstance(stmt, ir.Node):
            continue
        if stmt.kind == "assign":
            targets = stmt.get("targets") or ()
            if len(targets) == 1:
                target = targets[0]
                if (target is not None and target.kind == "name"
                        and target.get("id") in safe_names):
                    value = stmt.kids[0] if stmt.kids else None
                    if value is not None and value.kind == "const":
                        return True
        for key in KIND_STMT_LIST_KEYS:
            if _has_const_assign(stmt.get(key), safe_names, depth + 1):
                return True
        for handler in stmt.get("handlers") or ():
            if handler is not None and _has_const_assign(handler.kids, safe_names, depth + 1):
                return True
    return False


def _propagate_list(stmts: list, consts: dict, safe_names: set) -> list:
    out: list = []
    for stmt in stmts:
        if stmt is None or not isinstance(stmt, ir.Node):
            out.append(stmt)
            continue
        # 1) 本语句（含子块）里被赋值的名字 -> 先失效（保守：整条语句都不再当常量）
        for name in _assigned_names(stmt, safe_names):
            consts.pop(name, None)
        # 2) 替换读 + 递归子块 + 重新折叠
        stmt = _rewrite(stmt, consts, safe_names)
        # 3) 再跑一遍语句级简化（常量分支 / 不可达 / 恒真 assert）
        for item in simplify_stmt(stmt):
            out.append(item)
            _bind_constant(item, consts, safe_names)
    # 折叠出来的 return/raise 可能让后面的语句变不可达 —— 再剪一次
    return _prune(out)


def _assigned_names(stmt, safe_names: set) -> set:
    """这条语句（含其子块）里被赋值的名字 —— 不进嵌套作用域。"""
    names: set = set()
    for node in _own_nodes(stmt):
        if node.kind == "name" and node.get("ctx") in ("store", "del"):
            names.add(node.get("id"))
        elif node.kind == "delete":
            names.update(node.get("names") or ())
        elif node.kind in ("import", "importfrom"):
            for alias in node.get("names") or ():
                names.add(alias[1] or str(alias[0]).split(".")[0])
        elif node.kind == "handler" and node.get("name"):
            names.add(node.get("name"))
        elif node.kind == "namedexpr":
            names.add(node.get("name"))
    return {name for name in names if name in safe_names}


def _own_nodes(stmt):
    """遍历语句自己的作用域（**不下降**进嵌套作用域）。"""
    stack = [stmt]
    while stack:
        node = stack.pop()
        if node is None or not isinstance(node, ir.Node):
            continue
        yield node
        if node is not stmt and node.kind in NESTED_SCOPE_KINDS:
            continue
        for kid in node.kids:
            stack.extend(ir.subnodes(kid))
        for value in node.data.values():
            stack.extend(ir.subnodes(value))


def _bind_constant(stmt, consts: dict, safe_names: set) -> None:
    """`x = <常量>` -> 记一笔（链式 / 解包 / 属性目标都不记）。"""
    if stmt.kind != "assign":
        return
    targets = stmt.get("targets") or ()
    if len(targets) != 1:
        return
    target = targets[0]
    if target is None or target.kind != "name" or target.get("ctx") != "store":
        return
    name = target.get("id")
    if name not in safe_names:
        return
    value_node = stmt.kids[0] if stmt.kids else None
    if value_node is not None and value_node.kind == "const":
        consts[name] = value_node.get("value")


def _rewrite(node, consts: dict, safe_names: set):
    """就地替换 load + 递归子块 + 重新折叠；返回可能被替换掉的节点。"""
    if node is None or not isinstance(node, ir.Node):
        return node
    if node.kind == "name":
        name = node.get("id")
        if node.get("ctx") == "load" and name in consts:
            return ir.node("const", value=consts[name], span=node.span)
        return node
    if node.kind in NESTED_SCOPE_KINDS:
        return node
    for index, kid in enumerate(node.kids):
        node.kids[index] = _rewrite(kid, consts, safe_names)
    for key, value in list(node.data.items()):
        if key == "keywords":
            node.data[key] = [(arg, _rewrite(child, consts, safe_names)) for arg, child in value]
        elif key == "cases":
            for case in value:
                case["guard"] = _rewrite(case.get("guard"), consts, safe_names)
                # 分支里用**副本**：分支内新记的常量不该漏到 if 之后
                case["body"] = _propagate_list(list(case.get("body") or ()), dict(consts), safe_names)
        elif key in KIND_STMT_LIST_KEYS:
            node.data[key] = _propagate_list(list(value or ()), dict(consts), safe_names)
        elif isinstance(value, list) and value and isinstance(value[0], ir.Node):
            node.data[key] = [_rewrite(child, consts, safe_names) for child in value]
        elif isinstance(value, ir.Node):
            node.data[key] = _rewrite(value, consts, safe_names)
    return _refold(node)


def _refold(node):
    """替换之后**再折一遍**（折叠规则与 builder 共用，避免两套口径）。"""
    from . import builder as _builder

    kind = node.kind
    if kind == "binop" and len(node.kids) == 2 and node.kids[0] is not None and node.kids[1] is not None:
        left, right = node.kids
        if left.kind == "const" and right.kind == "const":
            ok, folded = _builder._fold(node.get("op"), left.get("value"), right.get("value"))
            if ok:
                return _builder._const(folded)
    elif kind == "unaryop" and node.kids:
        ok, folded = _builder._fold_unary(node.get("op"), node.kids[0])
        if ok:
            return _builder._const(folded)
    elif kind == "compare":
        ok, folded = _builder._fold_compare(node.kids, node.get("ops") or [])
        if ok:
            return _builder._const(folded)
    elif kind == "boolop":
        folded = _builder._fold_boolop(node.get("op"), node.kids)
        if folded is not None:
            return folded
    elif kind == "ifexp" and len(node.kids) == 3 and node.kids[0] is not None and node.kids[0].kind == "const":
        return node.kids[1] if node.kids[0].get("value") else node.kids[2]
    elif kind == "joinedstr":
        if all(k.kind == "const" and isinstance(k.get("value"), str) for k in node.kids):
            return _builder._const("".join(k.get("value") for k in node.kids))
    return node


def local_const_names(body, gen) -> set:
    """可以参与常量传播的名字：**所有出现都标注为 local**，且不在 cell / closure / del 集合里。

    为什么要"所有出现"：只要有一处是 global / cell / builtin，就说明它在这个函数里
    不是"普通局部"，传播的假设（只有本函数的赋值能改它）就不成立。
    """
    seen: dict = {}
    for stmt in body or ():
        for node in ir.walk(stmt):
            if node.kind == "name":
                seen.setdefault(node.get("id"), set()).add(node.get("binding"))
    blocked: set = set()
    for attr in ("cell_names", "closure_names", "cells_only", "deleted_locals"):
        blocked |= set(getattr(gen, attr, ()) or ())
    return {name for name, values in seen.items() if values == {"local"} and name not in blocked}



# ---------- 类型事实（类型化 IR 的第一步：**只产事实、不改任何发射路径**）----------
#
# 为什么只到这几档：IR 上真正能**证明**的就是它们 —— 字面量、（同类型）加法、
# `Cls(...)` 构造、以及"类型已知的名字"。再往上（属性读、下标、调用返回值）都需要
# 全程序信息，硬猜只会把不确定性搬到发射阶段。
TY_INT = "int"
TY_STR = "str"
TY_NONE = "none"


def _value_type(node, facts: dict, classes) -> str:
    """值表达式的类型（`int` / `str` / `none` / `cls:名字`）；不知道返回 None。"""
    if node is None:
        return None
    kind = node.kind
    if kind == "const":
        value = node.get("value")
        if isinstance(value, bool):
            return None
        if isinstance(value, int):
            return TY_INT
        if isinstance(value, str):
            return TY_STR
        if value is None:
            return TY_NONE
        return None
    if kind == "name":
        if node.get("ctx") != "load":
            return None
        return facts.get(node.get("id"))
    if kind == "binop" and node.get("op") == "+":
        left = _value_type(node.kids[0], facts, classes)
        right = _value_type(node.kids[1], facts, classes)
        if left is not None and left == right and left in (TY_INT, TY_STR):
            return left
        return None
    if kind == "call" and node.kids:
        func = node.kids[0]
        if func is not None and func.kind == "name" and func.get("id") in classes:
            return "cls:" + func.get("id")
        return None
    return None


def _store_names(node) -> set:
    """子树里所有**写入**位置的名字（解包 / 星号 / 属性目标的值都算）。"""
    if not isinstance(node, ir.Node):
        return set()
    names = set()
    for item in _own_nodes(node):
        if item.kind == "name" and item.get("ctx") in ("store", "del"):
            names.add(item.get("id"))
    return {name for name in names if name}


def _unsupported_assign_shapes(body, params: set, skip: set, values: dict, augs: dict) -> set:
    """这些名字**没有**用「单个名字的简单赋值」写过 —— 它们的类型不该被推断。

    兜底用「凡是 store 位置的名字一律禁用」，再**豁免**那条被理解的 `x = <expr>` 的目标节点 ——
    这样 `+=` / 注解赋值 / 解包 / `for` 目标 / `with ... as` / 海象 / import / except-as / del
    全都自动被挡住，不用逐种形状点名（漏一种就会让推断踩到 #434 那类写入路径）。
    """
    banned: set = set(params) | set(skip)
    blessed: set = set()
    for stmt in body:
        for node in _own_nodes(stmt):
            if node.kind == "assign":
                targets = node.get("targets") or ()
                if len(targets) == 1 and isinstance(targets[0], ir.Node) and targets[0].kind == "name":
                    blessed.add(id(targets[0]))
                    values.setdefault(targets[0].get("id"), []).append(node.kids[0] if node.kids else None)
            elif node.kind == "augassign":
                # **`x += y` 只有 `+` 参与推类型**：其它运算符（-= / *= / //= …）一律不给事实。
                # `+` 的约束交给不动点：`x += <别的类型>` 会把类型改掉（int + float -> float），
                # 但 **str 例外** —— 非 str 的 `+=` 会抛 TypeError，成功路径上类型不变。
                target = node.get("target")
                if node.get("op") == "+" and isinstance(target, ir.Node) and target.kind == "name":
                    blessed.add(id(target))
                    augs.setdefault(target.get("id"), []).append(node.kids[0] if node.kids else None)
                elif isinstance(target, ir.Node):
                    banned.update(_store_names(target))
            elif node.kind == "namedexpr":
                banned.add(node.get("name"))
            elif node.kind in ("import", "importfrom"):
                for alias in node.get("names") or ():
                    banned.add(alias[1] or str(alias[0]).split(".")[0])
            elif node.kind == "handler" and node.get("name"):
                banned.add(node.get("name"))
            elif node.kind == "delete":
                banned.update(node.get("names") or ())
            elif node.kind == "name" and node.get("ctx") in ("store", "del") and id(node) not in blessed:
                banned.add(node.get("id"))
    return {name for name in banned if name}


def annotate_types(body, gen) -> dict:
    """**类型事实**：每个局部在**所有赋值点上**都成立的类型（否则没有条目）。

    做法是最常见的**乐观不动点 + 冲突即放弃**：
      1. 处理过的形状：`x = <字面量>`、`x = y`（y 有事实）、`x = a + b`（同类型 int/str）、
         `x = Cls(...)`（已知类）；
      2. 其它写入形状（for 目标 / 解包 / augassign / with-as / 海象 / import / except-as / del /
         形参 / cell / closure）**一律不给事实** —— 这些正是 #434 那类崩溃的来源；
      3. 每次迭代只增不减，出现 ≥2 种类型就永久判"不确定"，保证终止。

    事实写到 `name` 节点的 `ty` 字段上（**只写确定性结论**），并作为返回值给调用方/诊断用。
    """
    stats = {"types": 0}
    classes = set(getattr(gen, "known_classes", {}) or ())
    params = set()
    for source in ("names", "kwonly"):
        params.update((getattr(gen, "params", {}) or {}).get(source) or ())
    for key in ("vararg", "kwarg"):
        value = (getattr(gen, "params", {}) or {}).get(key)
        if value:
            params.add(value)
    skip = set(getattr(gen, "cell_names", set()) or set()) \
        | set(getattr(gen, "cells_only", set()) or set()) \
        | set(getattr(gen, "closure_names", set()) or set()) \
        | set(getattr(gen, "deleted_locals", set()) or set())

    values: dict = {}
    augs: dict = {}
    banned = _unsupported_assign_shapes(body, params, skip, values, augs)
    values = {name: exprs for name, exprs in values.items() if name not in banned and name != "self"}
    augs = {name: exprs for name, exprs in augs.items() if name in values}

    # **乐观起步 + 逐轮验真**：
    #   第 1 轮把"还看不懂的引用"当**中性**（`x = 3` 先让 `x` 是 int），
    #   之后每轮用上一轮的事实重算，**一旦有任何赋值点给不出同一个类型就把这条事实撤掉**；
    #   轮数上限 = 名字数 + 2（每轮至少撤掉/确认一个，必然收敛）。
    facts: dict = {}
    conflict: set = set()
    for round_index in range(len(values) + 2):
        current: dict = {}
        newly_conflict: set = set()
        for name, exprs in values.items():
            if name in conflict:
                continue
            seen = set()
            unknown = False       # 普通赋值给不出类型（**不可容忍**）
            unknown_aug = False   # `+=` 的右值给不出类型（str 事实可容忍）
            for expr in exprs:
                got = _value_type(expr, facts, classes)
                if got is None:
                    unknown = True
                else:
                    seen.add(got)
            for expr in augs.get(name, ()):
                got = _value_type(expr, facts, classes)
                if got is None:
                    unknown_aug = True
                else:
                    seen.add(got)
            if len(seen) > 1:
                newly_conflict.add(name)
                continue
            if len(seen) != 1:
                continue
            if round_index > 0 and unknown:
                # 第二轮起不再容忍未知：给不出确定类型就撤掉这条事实
                continue
            if round_index > 0 and unknown_aug and seen != {"str"}:
                # `x += <看不懂>`：str 成功路径一定是 str（否则抛 TypeError），其它类型会被改掉
                continue
            current[name] = next(iter(seen))
        conflict |= newly_conflict
        if current == facts:
            break
        facts = current
    if facts:
        for node in ir.walk(ir.node("module", body=list(body))):
            # 名字级事实：读节点与写入节点都标（写节点的意思就是"写进去的值是这个类型"）
            if node.kind == "name" and node.get("ctx") in ("load", "store"):
                got = facts.get(node.get("id"))
                if got is not None:
                    node.data["ty"] = got
    stats["types"] = len(facts)
    gen.type_stats = stats
    return facts

def optimize_body(body, gen) -> list:
    """**IR 优化遍的唯一入口**：名字绑定标注 -> （有候选时）局部常量传播。

    为什么收成一个入口：以前 codegen 里直接串两步，谁也不知道"这个函数到底被优化了什么"。
    现在统计写进 `gen.ir_stats`（测试、诊断、以后接 `crft explain` 都读它）。

    注意：语句级简化（常量分支/不可达剪除）发生在 **builder 构建期**，
    传播遍内部会再跑一次，所以这里不需要重复调用。
    """
    stats = {"annotated": 0, "propagated": 0, "validated": 0}
    gen.ir_stats = stats
    body = list(body or ())
    if not body:
        return body
    safe_names, has_const = annotate_bindings(body, gen)
    stats["annotated"] = len(safe_names)
    if has_const:
        body = propagate_constants(body, safe_names)
        stats["propagated"] = 1
    # **整数事实落到 IR 上**（类型化 IR 的第一刀）：`intflow` 判出来的「可以不装箱」的局部，
    # 在它的每个读节点上标 `int_safe=True`。目前**只标 True、不标 False** ——
    # 所以任何读取方都能「有标注就用、没标注就按老规则」，不会因为缺标注而改变行为。
    # **类型事实**（只产事实、不改发射）：int / str / none / cls:名字。
    # 这一遍是**咨询性**的 —— 出任何问题都当"没有事实"，绝不能因为它让函数回退
    # （曾经因为不认识 `annassign` 的节点形状抛异常，静默把 340 个函数变成回退）。
    try:
        annotate_types(body, gen)
    except Exception:  # noqa: BLE001 - 事实层永不影响编译
        gen.type_stats = {"types": 0}
    int_safe_names = getattr(gen, "int_safe", None)
    if int_safe_names:
        for node in ir.walk(ir.node("module", body=list(body))):
            if node.kind == "name" and node.get("ctx") == "load" and node.get("id") in int_safe_names:
                node.data["int_safe"] = True
    # **结构自检闸**（`CRFT_IR_VALIDATE=1` 打开）：优化遍改坏了形状就当场回退，
    # 而不是等 codegen 里以 IndexError / 静默错位的形式炸出来。
    if ir_validation_enabled():
        problems = ir.validate(ir.node("module", body=list(body)))
        stats["validated"] = 1
        if problems:
            raise Unsupported("IR 校验失败：" + problems[0])
    return body


def ir_validation_enabled() -> bool:
    """IR 结构自检开关（默认关 —— 每次编译多走一遍树，只在门禁/排查时打开）。"""
    return os.environ.get("CRFT_IR_VALIDATE", "0") == "1"