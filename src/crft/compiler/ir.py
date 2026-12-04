"""crft 自有 IR。

**不用 ast 当 IR** —— ast 是 Python 的语法树，我们要的是"可直接生成 C"的语义树
（常量已折叠 / 名字有绑定标注 / 作用域已标注）。

节点表示：统一的 Node —— kind（节点类型）+ data（该类型的字段）+ kids（位置型子节点）。
复合语句的子语句列表放在 data 里（body / orelse / handlers ...），
位置型子节点只放"必需且有序"的表达式（kids）。

**三条护栏**（本轮补齐，见 tests/test_ir_optimize.py）：

    validate(n)   结构自检（kind 已登记 / 字段合法 / kids 元数 / 语句表里只放语句）；
    walk(n)       通用遍历（**含 data 里的子树**，兼容 None / tuple / dict 载荷）；
    dump/load     IR 快照（JSON 可序列化），给优化遍做单测与 diff。

字段约定见 KIND_FIELDS；kids 元数见 KIND_KIDS；语句表字段见 KIND_STMT_LISTS。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 每种节点类型的 data 字段（"kind": (字段名, ...)）
KIND_FIELDS = {
    # --- 模块 / 语句 ---
    "module": ("body",),
    "import": ("names",),                      # names: [(module, asname|None)]
    "importfrom": ("module", "level", "names", "star"),  # from module import *（star）  # names: [(name, asname|None)]
    "assign": ("targets",),                  # kids: [value]
    "augassign": ("op", "target"),            # kids: [value]
    "expr_stmt": (),                         # kids: [value]
    "return": (),                            # kids: [value] | []
    "if": ("body", "orelse"),                # kids: [test]
    "for": ("body", "orelse"),               # kids: [target, iter]
    "while": ("body", "orelse"),             # kids: [test]
    "break": (),
    "continue": (),
    "pass": (),
    "noop": (),                              # 声明类语句（global/nonlocal）
    "delete": ("names", "targets"),           # del 名字/属性/下标
    "namedexpr": ("name",),                  # 海象运算符 kids: [value]
    "yield": (),                             # 生成器 yield kids: [value|None]（第 40 轮）
    "yieldfrom": (),                         # 生成器 yield from kids: [value]（第 48 轮）
    "await": (),                             # await x kids: [value]（第 52 轮）
    "asyncfor": ("body", "orelse"),           # async for kids: [target, iter]（第 53 轮）
    "raise": (),                             # kids: [exc|None, cause|None]
    "assert": (),                            # kids: [test, msg|None]
    "try": ("body", "handlers", "orelse", "finalbody"),
    "handler": ("name", "type"),              # kids: [body...]
    "with": ("body",),                       # kids: [ctx, vars|None] 成对
    "funcdef": ("name", "params", "flags", "body", "key"),
    "fallback_def": ("source", "filename"),  # 顶层 def（回退）在源码位置 exec
    "exec_stmt": ("source", "filename"),      # 模块级语句回退：按源码整段执行
    "classdef": ("name", "bases", "body", "key"),
    "match": ("cases",),                    # match 语句 kids: [subject]
    # --- 参数 ---
    "params": ("names", "defaults", "kwdefaults", "kwonly", "vararg", "kwarg", "posonly"),
    # --- 表达式 ---
    "const": ("value",),
    "name": ("id", "ctx", "binding", "int_safe", "ty"),   # binding/ty 见 optimize；int_safe 见 intflow
    "attr": ("attr", "ctx"),                 # kids: [value]
    "subscript": ("ctx",),                   # kids: [value, slice]
    "binop": ("op",),                        # kids: [left, right]
    "boolop": ("op",),                       # kids: [values...]
    "unaryop": ("op",),                      # kids: [operand]
    "compare": ("ops",),                     # kids: [left, comparators...]
    "call": ("keywords",),                   # keywords: [(arg|None, value)]
    "ifexp": (),                             # kids: [test, body, orelse]
    "list": (),                              # kids: [elts...]
    "tuple": (),                             # kids: [elts...]
    "dict": (),                              # kids: [key|None, value] 成对
    "set": (),                               # kids: [elts...]
    "listcomp": (),                          # kids: [elt, (target, iter, ifs)...]
    "dictcomp": (),                          # kids: [key, value, (target, iter, ifs)...]
    "setcomp": (),                           # kids: [elt, (target, iter, ifs)...]
    "genexp": ("text", "key"),               # kids: [elt, (target, iter, ifs)...]
    "lambda": ("params", "key"),             # kids: [body]  params/key 是编译期信息
    "joinedstr": (),                         # kids: [values...]
    "formattedvalue": ("conversion", "format_spec"),   # kids: [value]
    "starred": (),                           # kids: [value]
    "slice": (),                             # kids: [lower|None, upper|None, step|None]
}

# **kids 元数**（min, max）—— None 占位也算一个 kid。
# 元数错了在 codegen 里表现为 IndexError / 静默错位，所以在 validate 里提前抓。
KIND_KIDS = {
    "module": (0, 0), "import": (0, 0), "importfrom": (0, 0),
    "assign": (1, 1), "augassign": (1, 1), "expr_stmt": (1, 1),
    "return": (0, 1), "if": (1, 1), "for": (2, 2), "while": (1, 1),
    "break": (0, 0), "continue": (0, 0), "pass": (0, 0), "noop": (0, 0),
    "delete": (0, 0), "namedexpr": (1, 1), "raise": (0, 2), "assert": (1, 2), "yield": (0, 1), "yieldfrom": (1, 1), "await": (1, 1), "asyncfor": (2, 2),
    "try": (0, 0), "handler": (0, None), "with": (0, None),
    "funcdef": (0, 0), "fallback_def": (0, 0), "exec_stmt": (0, 0),
    "classdef": (0, 0), "match": (1, 1), "params": (0, 0),
    "const": (0, 0), "name": (0, 0), "attr": (1, 1), "subscript": (2, 2),
    "binop": (2, 2), "boolop": (2, None), "unaryop": (1, 1), "compare": (2, None),
    "call": (1, None), "ifexp": (3, 3), "list": (0, None), "tuple": (0, None),
    "dict": (0, None), "set": (0, None),
    "listcomp": (1, None), "dictcomp": (2, None), "setcomp": (1, None),
    "genexp": (1, None), "lambda": (1, 1), "joinedstr": (0, None),
    "formattedvalue": (1, 1), "starred": (1, 1), "slice": (3, 3),
}

# **语句表字段**：这些 data 字段里装的是"语句列表"，优化/校验/遍历都按它来。
KIND_STMT_LISTS = {
    "module": ("body",),
    "if": ("body", "orelse"),
    "for": ("body", "orelse"),
    "asyncfor": ("body", "orelse"),
    "while": ("body", "orelse"),
    "try": ("body", "orelse", "finalbody"),
    "with": ("body",),
    "funcdef": ("body",),
    "classdef": ("body",),
}

# **表达式表字段**：data 里装"表达式列表"的（与 kids 的区别只是历史包袱）。
KIND_EXPR_LISTS = {
    "assign": ("targets",),
    "classdef": ("bases",),
    "delete": ("targets",),
}

# **只有这些 kind 是语句**（语句表里不该出现别的）。
STMT_KINDS = frozenset(
    k for k in KIND_FIELDS
    if k not in {
        "module", "params", "const", "name", "attr", "subscript", "binop", "boolop",
        "unaryop", "compare", "call", "ifexp", "list", "tuple", "dict", "set",
        "listcomp", "dictcomp", "setcomp", "genexp", "lambda", "joinedstr",
        "formattedvalue", "starred", "slice",
    }
)


@dataclass
class Node:
    """IR 节点。span=(行, 列)，给诊断与后续行号表用（None = 合成节点）。"""

    kind: str
    data: dict = field(default_factory=dict)
    kids: list = field(default_factory=list)
    span: tuple | None = None

    def get(self, key, default=None):
        return self.data.get(key, default)

    def __repr__(self) -> str:
        return "Node(" + self.kind + (", " + repr(self.data) if self.data else "") + ")"


def node(kind: str, *kids, span=None, **data) -> Node:
    """构造 IR 节点（kids 位置参数 / data 关键字参数 / span 可选）。"""
    if kind not in KIND_FIELDS:
        raise KeyError("未登记的 IR 节点类型：" + kind)
    allowed = KIND_FIELDS[kind]
    for key in data:
        if key not in allowed:
            raise KeyError("IR 节点 " + kind + " 不接受字段 " + key + "（允许：" + str(allowed) + "）")
    return Node(kind, dict(data), list(kids), span)


def subnodes(value):
    """递归产出 value 里出现的所有 Node（兼容 list / tuple / dict / None）。

    这是**通用遍历的地基**：IR 的子树一部分在 kids 里，一部分在 data 里，
    还有推导式的 (target, iter, ifs) 三元组、call.keywords 的 (name, Node)、
    match.cases 的 dict —— 只有吃透这些形态才写得出优化遍。
    """
    stack = [value]
    while stack:
        cur = stack.pop()
        if cur is None:
            continue
        if isinstance(cur, Node):
            yield cur
        elif isinstance(cur, (list, tuple)):
            stack.extend(reversed(cur))
        elif isinstance(cur, dict):
            stack.extend(reversed(list(cur.values())))


def child_nodes(n: Node):
    """n 的直接子节点（kids + data 里的子树），不含自身。"""
    if not isinstance(n, Node):
        return
    for kid in n.kids:
        yield from subnodes(kid)
    for value in n.data.values():
        yield from subnodes(value)


def walk(n: Node):
    """深度优先遍历（含自身；**覆盖 data 里的子树**，跳过 None 占位）。"""
    stack = [n]
    while stack:
        cur = stack.pop()
        if not isinstance(cur, Node):
            continue
        yield cur
        children: list = []
        for kid in cur.kids:
            children.extend(subnodes(kid))
        for value in cur.data.values():
            children.extend(subnodes(value))
        stack.extend(reversed(children))


def validate(n: Node) -> list[str]:
    """结构自检 —— 返回问题列表（空 = 通过）。只在测试/调试里跑，不进热路径。"""
    problems: list[str] = []
    for cur in walk(n):
        where = "IR " + cur.kind + ("@" + repr(cur.span) if cur.span else "")
        allowed = KIND_FIELDS.get(cur.kind)
        if allowed is None:
            problems.append(where + "：未登记的节点类型")
            continue
        for key in cur.data:
            if key not in allowed:
                problems.append(where + "：非法字段 " + str(key))
        lo, hi = KIND_KIDS.get(cur.kind, (0, None))
        if len(cur.kids) < lo or (hi is not None and len(cur.kids) > hi):
            problems.append(where + "：kids 元数 " + str(len(cur.kids)) + " 不在 " + str((lo, hi)))
        for kid in cur.kids:
            problems.extend(_validate_kid(where, kid))
        for key in KIND_STMT_LISTS.get(cur.kind, ()):     # 语句表里只能放语句
            value = cur.data.get(key)
            if value is None:
                continue
            if not isinstance(value, list):
                problems.append(where + "：字段 " + key + " 不是列表")
                continue
            for item in value:
                if not isinstance(item, Node):
                    problems.append(where + "：字段 " + key + " 里有非节点")
                elif item.kind not in STMT_KINDS:
                    problems.append(where + "：字段 " + key + " 里出现非语句 " + item.kind)
        for key in KIND_EXPR_LISTS.get(cur.kind, ()):     # 表达式/目标列表里只能放节点
            value = cur.data.get(key)
            if value is None:
                continue
            if not isinstance(value, list):
                problems.append(where + "：字段 " + key + " 不是列表")
                continue
            for item in value:
                if not isinstance(item, Node):
                    problems.append(where + "：字段 " + key + " 里有非节点 " + type(item).__name__)
        problems.extend(_validate_fields(where, cur))
        if cur.span is not None and (
            not isinstance(cur.span, (tuple, list)) or len(cur.span) < 2
        ):
            problems.append(where + "：span 形态不对")
    return problems


# **字段取值域**：这些字段的合法取值是封闭集合，写错在 codegen 里往往是静默错值。
_CTX_VALUES = frozenset({"load", "store", "del"})
_BINDING_VALUES = frozenset({"local", "cell", "global", "builtin", "comp"})
_TY_VALUES = frozenset({"int", "str", "none"})
_BOOLOP_VALUES = frozenset({"and", "or"})


def _validate_fields(where: str, cur: Node) -> list[str]:
    """**取值域**与**单节点字段形态** —— validate 的第三层（前两层是 kind/kids 元数与语句表）。

    这一层专门抓"形状对、内容错"的问题：历史上 `annassign` 的目标是个 tuple 却被当成节点用，
    直接 AttributeError；`assign.targets` 里混进非节点同样会在 codegen 里炸。
    """
    problems: list[str] = []
    kind = cur.kind
    data = cur.data
    if kind == "name":
        if not isinstance(data.get("id"), str):
            problems.append(where + "：name.id 不是字符串")
        ctx = data.get("ctx")
        if ctx is not None and ctx not in _CTX_VALUES:
            problems.append(where + "：name.ctx 非法 " + repr(ctx))
        binding = data.get("binding")
        if binding is not None and binding not in _BINDING_VALUES:
            problems.append(where + "：name.binding 非法 " + repr(binding))
        ty = data.get("ty")
        if ty is not None and ty not in _TY_VALUES and not str(ty).startswith("cls:"):
            problems.append(where + "：name.ty 非法 " + repr(ty))
        flag = data.get("int_safe")
        if flag is not None and not isinstance(flag, bool):
            problems.append(where + "：name.int_safe 不是布尔")
    elif kind == "attr":
        if not isinstance(data.get("attr"), str):
            problems.append(where + "：attr.attr 不是字符串")
    elif kind == "boolop":
        if data.get("op") not in _BOOLOP_VALUES:
            problems.append(where + "：boolop.op 非法 " + repr(data.get("op")))
    elif kind in ("binop", "unaryop", "augassign"):
        if not isinstance(data.get("op"), str):
            problems.append(where + "：" + kind + ".op 不是字符串")
    elif kind == "compare":
        ops = data.get("ops")
        if not isinstance(ops, (list, tuple)) or any(not isinstance(op, str) for op in ops):
            problems.append(where + "：compare.ops 不是字符串列表")
    elif kind == "call":
        keywords = data.get("keywords")
        if keywords is not None:
            if not isinstance(keywords, list):
                problems.append(where + "：call.keywords 不是列表")
            else:
                for entry in keywords:
                    if not isinstance(entry, (list, tuple)) or len(entry) != 2:
                        problems.append(where + "：call.keywords 条目不是二元组")
                    elif not isinstance(entry[1], Node):
                        problems.append(where + "：call.keywords 条目缺节点")
    elif kind == "augassign":
        target = data.get("target")
        if target is not None and not isinstance(target, Node):
            problems.append(where + "：augassign.target 不是节点 " + type(target).__name__)
    return problems


def _validate_kid(where: str, kid) -> list[str]:
    """kids 允许：Node / None / 推导式三元组 (Node, Node, [Node])。"""
    if kid is None or isinstance(kid, Node):
        return []
    if isinstance(kid, (tuple, list)) and len(kid) == 3:
        target, iterable, ifs = kid
        bad = []
        if not isinstance(target, Node) or not isinstance(iterable, Node):
            bad.append(where + "：推导式子节点三元组形态不对")
        if not isinstance(ifs, list) or any(not isinstance(x, Node) for x in ifs):
            bad.append(where + "：推导式 ifs 不是节点列表")
        return bad
    return [where + "：kids 里出现非法子节点 " + type(kid).__name__]


# ---------- 快照（给优化遍做单测 / diff） ----------

def dump(n, span: bool = True):
    """IR -> 纯 Python 结构（可 json 序列化）。tuple/dict/bytes 用 $ 标签保留形态。"""
    if isinstance(n, Node):
        out = {"kind": n.kind, "kids": [dump(k, span) for k in n.kids],
               "data": {k: dump(v, span) for k, v in n.data.items()}}
        if span and n.span is not None:
            out["span"] = list(n.span)
        return out
    if isinstance(n, tuple):
        return {"$tuple": [dump(v, span) for v in n]}
    if isinstance(n, list):
        return [dump(v, span) for v in n]
    if isinstance(n, dict):
        return {"$dict": [[dump(k, span), dump(v, span)] for k, v in n.items()]}
    if isinstance(n, bytes):
        return {"$bytes": list(n)}
    if isinstance(n, float) and (n != n or n in (float("inf"), float("-inf"))):
        return {"$float": repr(n)}
    # **JSON 表达不了的常量**：`1j`（复数）、`frozenset`、`...`（Ellipsis）。
    # 少了这几条，含 `1j` 的函数就让 `json.dumps(dump(...))` 直接抛 TypeError ——
    # IR 指纹门与 `explain --ir` 的 JSON 输出都会挂（实测）。
    if isinstance(n, complex):
        return {"$complex": [n.real, n.imag]}
    if isinstance(n, frozenset):
        return {"$frozenset": [dump(v, span) for v in n]}
    if n is Ellipsis:
        return {"$ellipsis": True}
    return n


def load(obj):
    """dump 的逆（只还原结构，不重算 span 之外的派生信息）。"""
    if isinstance(obj, dict):
        if "$tuple" in obj:
            return tuple(load(v) for v in obj["$tuple"])
        if "$dict" in obj:
            return {_hashable(load(k)): load(v) for k, v in obj["$dict"]}
        if "$bytes" in obj:
            return bytes(obj["$bytes"])
        if "$float" in obj:
            return float(obj["$float"])
        if "$complex" in obj:
            return complex(obj["$complex"][0], obj["$complex"][1])
        if "$frozenset" in obj:
            return frozenset(load(v) for v in obj["$frozenset"])
        if "$ellipsis" in obj:
            return Ellipsis
        return Node(obj["kind"], {k: load(v) for k, v in obj.get("data", {}).items()},
                    [load(k) for k in obj.get("kids", [])],
                    tuple(obj["span"]) if obj.get("span") else None)
    if isinstance(obj, list):
        return [load(v) for v in obj]
    return obj


def _hashable(value):
    """dump 里的 dict 键可能是 list（不可哈希），还原成 tuple。"""
    if isinstance(value, list):
        return tuple(_hashable(v) for v in value)
    return value
