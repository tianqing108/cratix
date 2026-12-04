"""**整数流分析** ✅ —— 找出"**可以只用 C 的 \`long long\` 表示**"的局部变量 ✅。

为什么需要它 ✅：M5 的下一档性能（GEO 1.25 -> 1.5+ ✅）只能靠**整数局部不装箱** ✅。
但 Python 的 \`int\` 是**任意精度** ✅，直接换成 \`long long\` 会静默改变语义 ✅。
所以先把"**值域可证有界**"的变量挑出来 ✅，剩下的一律保持装箱 ✅。

判定规则（保守 ✅，宁可少 ✅ 不可错 ✅）：

一个局部 \`x\` 是 **int-safe** 当且仅当：

1. 它**不是**参数 ✅ 不是 global ✅ 不是 nonlocal ✅ 不是 cell 里的 ✅；
2. 每一次赋值都是：
   - \`x = <int 表达式>\` ✅（含初始化 ✅），或
   - \`x += / -= / *= <int 表达式>\` ✅；
3. \`<int 表达式>\` 只由这些东西组成 ✅：**小整数字面量** ✅、**别的 int-safe 变量** ✅、
   \`+ - *\` ✅、一元 \`-\` ✅（**除法和取模不算** ✅ —— 地板除要额外证明 ✅）；
4. 它**没有**被用在：属性/下标赋值目标 ✅ \`del\` ✅ \`for\` 目标（\`range\` 除外 ✅）✅
   \`with ... as\` ✅ 参数位置 ✅ 推导式目标 ✅ lambda 默认值 ✅；
5. 表达式里出现的整数字面量都能装进 int64 ✅。

**溢出怎么办** ✅：分析本身**不**保证不溢出 ✅ —— 它只回答"**表示形式可以换**" ✅。
真正落地时还要**再加一层**：循环次数上界（\`range\` 的界）与字面量上界相乘不进位 ✅，
或者逐操作做 \`__builtin_*_overflow\` 式检查并回退 ✅。见 ROADMAP 的"M5 下一步" ✅。
"""
from __future__ import annotations

import ast

# **能装进 int64 的字面量** ✅
INT64_MAX = (1 << 63) - 1
INT64_MIN = -(1 << 63)

# **可以作为 int 表达式的二元运算符** ✅（除法/取模要额外证明 ✅ 先不算 ✅）
# **可以作为 int 表达式的二元运算符**：`//` 与 `%` 对整数一定返回整数（除零/溢出走装箱回退，
# 语义仍是 `ZeroDivisionError` / 任意精度），所以可以进整数流；`/` 不行（结果是 float）。
_INT_BINOPS = (
    ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod,
    # **位运算也一定返回整数**（第 37 轮起）：`&` / `|` / `^` / `<<` / `>>` 对整数不改变类型。
    # 溢出/负数移位数在 codegen 里守卫，守不住就退回装箱（语义不变）。
    ast.BitAnd, ast.BitOr, ast.BitXor, ast.LShift, ast.RShift,
)

# **复合赋值**只认 codegen 真的做了 C 值路径的那几个（否则打 tag 反而每轮多一次装箱）。
_INT_AUG_OPS = (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod)


def _literal_ok(node) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
        and INT64_MIN <= node.value <= INT64_MAX
    )


def _len_of_pure(node) -> bool:
    """`len(<局部名字>)` ✅ —— **内置 `len`** 且实参是纯名字（重复求值也无副作用）✅。

    为什么只收名字：`emit_int_assign` 的 C 值路径若判"不可用"会**重算一遍装箱版本**
    （见 codegen.emit_int_assign 的注释）✅ —— `len(f())` 这种实参有副作用，重算就变了语义 ✅。
    名字重复读是安全的（读未绑定会先抛 UnboundLocalError ✅）。
    """
    if not isinstance(node, ast.Call) or node.keywords or len(node.args) != 1:
        return False
    func = node.func
    if not (isinstance(func, ast.Name) and func.id == "len"):
        return False
    arg = node.args[0]
    return isinstance(arg, ast.Name)


# **能当整数来源的内置调用**：名称 -> (需要的实参个数, 实参必须是 int 表达式吗)
# len/ord 的实参可以是别的类型（长度/码点仍然是精确 int）；abs/min/max 必须自己就是整数。
_INT_CALLS = {"len": (1, False), "ord": (1, False), "abs": (1, True), "min": (2, True), "max": (2, True)}


def _int_call_ok(node, safe: set) -> bool:
    """`len(x)` / `ord(x)` / `abs(x)` / `min(a, b)` / `max(a, b)` 能否算整数表达式。

    **实参一律要求「纯」**（名字或字面量）：C 值路径判不可用时会重算一遍装箱版本，
    实参有副作用就会被算两次（与 `_len_of_pure` 同一条理由）。
    """
    if not isinstance(node, ast.Call) or node.keywords or len(node.args) != 1:
        if not isinstance(node, ast.Call) or node.keywords:
            return False
    func = node.func
    if not (isinstance(func, ast.Name) and func.id in _INT_CALLS):
        return False
    arity, need_int = _INT_CALLS[func.id]
    if len(node.args) != arity:
        return False
    for arg in node.args:
        pure = isinstance(arg, ast.Name) or _literal_ok(arg)
        if not pure:
            return False
        if need_int and not (isinstance(arg, ast.Name) and arg.id in safe):
            # abs/min/max 的结果类型取决于实参：只有整数实参才保证是整数
            if not _literal_ok(arg):
                return False
    return True


def _is_int_expr(node, safe: set) -> bool:
    """`node` 是不是"**只由 safe 变量 + 小整数字面量 + 加减乘 + `len(名字)`**"组成的表达式 ✅。"""
    if _literal_ok(node):
        return True
    if isinstance(node, ast.Name):
        return node.id in safe
    if _len_of_pure(node):
        return True
    if _int_call_ok(node, safe):
        return True
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return _is_int_expr(node.operand, safe)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Invert):
        # **`~x`**（第 38 轮）：对整数结果仍是整数（`~5 == -6`，与 C 的 `~` 一致 ✅）。
        return _is_int_expr(node.operand, safe)
    if isinstance(node, ast.BinOp) and isinstance(node.op, _INT_BINOPS):
        return _is_int_expr(node.left, safe) and _is_int_expr(node.right, safe)
    if isinstance(node, ast.IfExp):
        # **`a if c else b`**：两个分支都是整数 -> 结果一定是整数 ✅（条件本身不参与类型）。
        return _is_int_expr(node.body, safe) and _is_int_expr(node.orelse, safe)
    if isinstance(node, ast.Subscript):
        # **`xs[i]`**（第 39 轮）：容器 + 下标都是**纯名字/常量**时才当作可能的整数来源。
        # 之所以要求"纯"：codegen 的推测路径要读一次接收者/下标，退回装箱时还要再读一次，
        # 只有纯表达式重读两遍才无害 ✅（运行时还有 `PyList_CheckExact` + `PyLong_CheckExact` 双守卫）。
        pure = (ast.Name, ast.Constant)
        return isinstance(node.value, pure) and isinstance(node.slice, pure)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "int" \
            and not node.keywords and len(node.args) == 1:
        # **`int(x)`**：实参本来就是整数时是恒等 ✅（实参不是整数时这条不成立，所以要求实参可判整数）。
        return _is_int_expr(node.args[0], safe)
    return False


def _walk_own(node):
    """遍历 `node` 的**自己**的语句/表达式 ✅（不进嵌套函数/类/lambda ✅）。"""
    todo = list(ast.iter_child_nodes(node))
    while todo:
        child = todo.pop()
        yield child
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        todo.extend(ast.iter_child_nodes(child))


def analyze_int_locals(func_node, locals_: set, allow_params: bool = False) -> dict:
    """返回 `{"safe": [...], "blocked": {名字: 原因}}` ✅。

    `allow_params=True` 时参数也参与（默认关）：参数可能是任意对象，所以 codegen 必须先发
    **入口守卫**（精确 int 且装得进 int64 才置 tag），否则读路径自动退回装箱 —— 语义一致，只是慢。
    """
    if func_node is None:
        return {"safe": [], "blocked": {}}
    args = func_node.args
    params = set()
    for item in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
        params.add(item.arg)
    for item in (args.vararg, args.kwarg):
        if item is not None:
            params.add(item.arg)

    if allow_params:
        # **只放普通位置/仅关键字参数**：`*args` / `**kwargs` 是 tuple / dict，永远不是 int。
        candidates = set(locals_) - {name for name in (args.vararg, args.kwarg) if name is not None}
        candidates.discard("self")
        candidates.discard("_crft_cells")
    else:
        candidates = set(locals_) - params
    blocked: dict = {}

    def block(name: str, reason: str) -> None:
        candidates.discard(name)
        blocked.setdefault(name, reason)


    # **第 4 条** ✅：被用在"不能换表示"的位置 ✅
    for sub in _walk_own(func_node):
        if isinstance(sub, ast.For) and isinstance(sub.target, ast.Name):
            iter_node = sub.iter
            is_range = (
                isinstance(iter_node, ast.Call)
                and isinstance(iter_node.func, ast.Name)
                and iter_node.func.id == "range"
            )
            if not is_range:
                block(sub.target.id, "非 range 的 for 目标")
        elif isinstance(sub, (ast.With, ast.AsyncWith)):
            for item in sub.items:
                if item.optional_vars is not None:
                    for name in ast.walk(item.optional_vars):
                        if isinstance(name, ast.Name):
                            block(name.id, "with ... as 目标")
        elif isinstance(sub, ast.Delete):
            for target in sub.targets:
                for name in ast.walk(target):
                    if isinstance(name, ast.Name):
                        block(name.id, "del 目标")
        elif isinstance(sub, (ast.comprehension,)):
            block_target = sub.target
            for name in ast.walk(block_target):
                if isinstance(name, ast.Name):
                    block(name.id, "推导式目标")
        elif isinstance(sub, ast.Attribute) and isinstance(sub.ctx, ast.Store):
            for name in ast.walk(sub.value):
                if isinstance(name, ast.Name):
                    block(name.id, "属性赋值目标")
        elif isinstance(sub, ast.Subscript) and isinstance(sub.ctx, ast.Store):
            for name in ast.walk(sub.value):
                if isinstance(name, ast.Name):
                    block(name.id, "下标赋值目标")
        elif isinstance(sub, ast.ExceptHandler) and sub.name:
            block(sub.name, "except ... as 目标")

    # **第 2/3 条** ✅：每次赋值都要是 int 表达式 ✅（反复迭代到不动点 ✅）
    # **已经被"赋值语句"这一层处理过的目标节点** ✅ —— 否则下面那个通用的
    # "Name 且是 Store" 又会把它们当成"其它赋值形状" ✅ -> 一个都判不出来 ✅（实测 ✅）
    # **链式赋值**（`left = right = 7` ✅）先挡掉整数优化（#434 ✅ 实测访问违例 ✅）：
    # 这种形态走的写入路径没有维护"只住 C 值"的 tag/槽位不变式 ✅ ->
    # 后续按装箱读时槽位是 NULL ✅ -> 崩 ✅。等写入路径统一了再放开 ✅。
    for sub in _walk_own(func_node):
        if isinstance(sub, ast.Assign) and len(sub.targets) > 1:
            for target in sub.targets:
                for node_name in ast.walk(target):
                    if isinstance(node_name, ast.Name):
                        block(node_name.id, "链式赋值目标（#434）")

    handled: set = set()
    for sub in _walk_own(func_node):
        if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name):
            handled.add(id(sub.targets[0]))
        elif isinstance(sub, ast.AugAssign) and isinstance(sub.target, ast.Name):
            handled.add(id(sub.target))
        elif isinstance(sub, ast.For) and isinstance(sub.target, ast.Name):
            # **`for i in range(...)` 的目标** ✅ 是我们的"整数来源" ✅ 不算"别的赋值形状" ✅
            iter_node = sub.iter
            if (
                isinstance(iter_node, ast.Call)
                and isinstance(iter_node.func, ast.Name)
                and iter_node.func.id == "range"
            ):
                handled.add(id(sub.target))
    safe: set = set()
    changed = True
    while changed:
        changed = False
        for name in list(candidates):
            if name in safe:
                continue
            ok = True
            for sub in _walk_own(func_node):
                if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Name) \
                        and sub.targets[0].id == name:
                    if not _is_int_expr(sub.value, safe | {name}):
                        ok = False
                        break
                elif isinstance(sub, ast.AugAssign) and isinstance(sub.target, ast.Name) \
                        and sub.target.id == name:
                    if not isinstance(sub.op, _INT_AUG_OPS) or not _is_int_expr(sub.value, safe | {name}):
                        ok = False
                        break
                elif isinstance(sub, ast.Name) and sub.id == name and isinstance(sub.ctx, ast.Store) \
                        and id(sub) not in handled:
                    # 别的赋值形状（解包 / 海象 / for 目标 ✅）一律保守 ✅
                    ok = False
                    break
            if ok:
                safe.add(name)
                changed = True
    for name in candidates - safe:
        blocked.setdefault(name, "赋值不是纯整数表达式")

    # **只在"逃逸"位置用到的不装箱没意义** ✅ ——
    # 它们每次使用都要 `PyLong_FromLongLong` 造对象 ✅，反而多一个 tag 分支 ✅。
    # 所以要求：至少有一次**整数上下文**使用 ✅（与别的 int-safe 名字/字面量做 `+ - *` 或比较 ✅）。
    used_in_int: set = set()
    for sub in _walk_own(func_node):
        # **`x += 2`** ✅ —— `x` 自己就在做整数加法 ✅，算"整数上下文" ✅
        if isinstance(sub, ast.AugAssign) and isinstance(sub.op, _INT_AUG_OPS) \
                and isinstance(sub.target, ast.Name) and sub.target.id in safe:
            used_in_int.add(sub.target.id)
        if isinstance(sub, ast.BinOp) and isinstance(sub.op, _INT_BINOPS):
            sides = [sub.left, sub.right]
            if any(_is_int_expr(side, safe) for side in sides):
                for side in sides:
                    if isinstance(side, ast.Name) and side.id in safe:
                        used_in_int.add(side.id)
        elif isinstance(sub, ast.Compare) and sub.comparators:
            sides = [sub.left, sub.comparators[0]]
            if any(_is_int_expr(side, safe) for side in sides):
                for side in sides:
                    if isinstance(side, ast.Name) and side.id in safe:
                        used_in_int.add(side.id)
    for name in list(safe):
        if name not in used_in_int:
            safe.discard(name)
            blocked.setdefault(name, "只在逃逸位置使用（不装箱没收益）")

    if allow_params:
        # **参数要有"锚点"**：函数里必须先有一个**非参数的**整数局部（`i = 0` 这类），
        # 否则 `def add(a, b): return a + b` 那种"两个参数互相证明"会把参数也当整数 ——
        # 一旦调用方传 float/str，每个读都多一个 tag 分支（第 23 轮实测 `add` 1.60x -> 1.29x）。
        core = {name for name in safe if name not in params}
        if not core:
            for name in list(safe):
                if name in params:
                    safe.discard(name)
                    blocked.setdefault(name, "参数没有整数锚点（函数里没有非参数整数局部）")
        # **复合赋值**：`+= -= *= //= %=` 已经有 C 值路径（第 24 轮），这些参数可以留着；
        # 其它运算符（`<<=` / `**=` / `|=` …）仍然走"物化 + InPlace"，打 tag 只会多一次装箱。
        c_ops = {ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod}
        bad_aug = {
            sub.target.id
            for sub in _walk_own(func_node)
            if isinstance(sub, ast.AugAssign) and isinstance(sub.target, ast.Name)
            and not isinstance(sub.op, tuple(c_ops))
        }
        for name in list(safe):
            if name in params and name in bad_aug:
                safe.discard(name)
                blocked.setdefault(name, "参数被不支持的复合赋值（走物化路径，打 tag 更慢）")

    return {"safe": sorted(safe), "blocked": blocked}
