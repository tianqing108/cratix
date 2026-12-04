"""语料：**语句组合** ✅ + **类特性** ✅ —— 差分测试用（源码版当基准 ✅）。"""

STATE = 0


class Base:
    def __init__(self, value):
        self.value = value

    def describe(self):
        return "base:" + str(self.value)

    def __repr__(self):
        return "Base(" + str(self.value) + ")"


class Derived(Base):
    def __init__(self, value, extra):
        super().__init__(value)
        self.extra = extra

    def describe(self):
        return super().describe() + "+" + str(self.extra)

    def total(self):
        return self.value + self.extra

    @classmethod
    def build(cls, value):
        return cls(value, value * 2)

    @staticmethod
    def helper(value):
        return value + 100


class Comparable:
    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return isinstance(other, Comparable) and self.value == other.value

    def __repr__(self):
        return "Comparable(" + str(self.value) + ")"


def for_else(values):
    total = 0
    for item in values:
        if item > 5:
            total = -1
            break
        total += item
    else:
        total += 1000
    return total


def while_else(values):
    count = 0
    total = 0
    while count < len(values):
        if values[count] < 0:
            total = -1
            break
        total += values[count]
        count += 1
    else:
        total += 500
    return total


def nested_try(values):
    log = []
    try:
        try:
            log.append("inner")
            if values and values[0] == 1:
                raise ValueError("inner-boom")
            log.append("inner-ok")
        except ValueError:
            log.append("inner-caught")
            raise
        finally:
            log.append("inner-finally")
    except ValueError as exc:
        log.append("outer:" + str(exc))
    finally:
        log.append("outer-finally")
    return log


def try_in_loop(values):
    total = 0
    caught = 0
    for item in values:
        try:
            if item < 0:
                raise ValueError("neg")
            total += item
        except ValueError:
            caught += 1
            continue
        finally:
            total += 1
    return total, caught


def finally_overrides(values):
    try:
        return "from-try"
    finally:
        values.append("finally-ran")


def multiple_with(left, right):
    class Guard:
        def __init__(self, name, log):
            self.name = name
            self.log = log

        def __enter__(self):
            self.log.append("enter:" + self.name)
            return self.name

        def __exit__(self, exc_type, exc, tb):
            self.log.append("exit:" + self.name)
            return False

    log = []
    with Guard("a", log) as first, Guard("b", log) as second:
        log.append("body:" + first + second)
    return log


def chained_calls(text):
    words = text.split()
    lowered = [word.lower() for word in words]
    cleaned = "-".join(lowered).strip("-")
    return cleaned.upper(), cleaned.replace("-", "_"), cleaned.split("-")


def assert_ok(values):
    assert isinstance(values, list), "必须是列表"
    assert len(values) >= 0
    return len(values)


def global_write(delta):
    global STATE
    STATE += delta
    return STATE


def class_features():
    derived = Derived.build(3)
    return [
        derived.describe(),
        derived.total(),
        Derived.helper(1),
        repr(derived),
        isinstance(derived, Base),
        Derived(1, 2) == Derived(1, 2),
        repr(Comparable(7)),
        Comparable(7) == Comparable(7),
        Comparable(7) == Comparable(8),
    ]


def dict_of_lists(keys, values):
    grouped = {}
    for index, key in enumerate(keys):
        grouped.setdefault(key, []).append(values[index])
    return sorted((key, sorted(items)) for key, items in grouped.items())


def nested_mutation():
    matrix = [[0] * 2 for _ in range(2)]
    for row in range(2):
        for column in range(2):
            matrix[row][column] = row * 2 + column
    return matrix


def truthiness(values):
    checks = []
    for item in values:
        if item:
            checks.append(1)
        else:
            checks.append(0)
    return checks


def temp_reuse_mix(seed):
    """**临时量复用**的形状：直线赋值 + 循环 + 双分支（各自读写同一批局部）。"""
    a = seed + 1
    b = a * 2
    c = b - 3
    d = c + a
    total = 0
    for i in range(3):
        total = total + a + b + c + d
    if total > 100:
        total = total - 1
    else:
        total = total + 1
    while total > 1000:
        total = total - 7
    return total, a, b, c, d


def len_sum(items, text, mapping, pair, blob):
    """**`len(局部名字)` 进整数流**：累加器全程不装箱（`crft_len_ll` 快路径）。"""
    total = 0
    total = total + len(items)
    total = total + len(text)
    total = total + len(mapping)
    total = total + len(pair)
    total = total + len(blob)
    return total


def len_subclass(items):
    """子类重写了 `__len__` -> 快路径必须让路（`PyList_CheckExact` 不成立）。"""
    total = 0
    total = total + len(items)
    return total


def int_while_bound(items):
    """**整数条件比较**：`while i < n` 两边都是整数局部 -> 直接比 C 值。"""
    n = len(items)
    i = 0
    total = 0
    while i < n:
        total = total + i
        i = i + 1
    if n:
        total = total + 1
    return total


def fold_arith(k):
    """**常量折叠 / 常量分支**的语料（构建期就该折成常量，IR 里不该留下 binop/if）。"""
    a = 2 + 3 * 4
    b = (1 << 10) - 1
    c = 7 % 4
    d = -5 + 2
    e = 100 // 7
    f = ~3
    g = a + b + c + d + e + f
    if 2 < 3:
        g = g + 1
    else:
        g = g - 1
    if True:
        g = g + 1
    if False:
        g = g - 1
    while False:
        g = g + 1000
    return g + k


def str_append_build(n, extra):
    """**str 类型事实 -> 原地追加**：`s = s + t` 与 `s += t` 都该走 `PyUnicode_Append`。"""
    s = ""
    i = 0
    while i < n:
        s += "-"
        s = s + "x"
        i = i + 1
    s += extra
    return s


class ChainLeaf:
    def __init__(self, v):
        self.v = v


class ChainBox:
    def __init__(self, leaf):
        self.leaf = leaf

    def total(self, n):
        """**链式属性读**：`self.leaf.v` 走槽位快路径（带类型守卫）。"""
        acc = 0
        i = 0
        while i < n:
            acc = acc + self.leaf.v
            i = i + 1
        return acc


def chain_read(n):
    """链式属性读的**入口**（语料差分用）：`box.leaf.v` 与 `box.total(n)`。"""
    box = ChainBox(ChainLeaf(3))
    return box.total(n) + box.leaf.v


def div_mod_mix(n):
    """**整数流里的 `//` 与 `%`**：地板语义（负数也要对）、除数为 0 走装箱回退。"""
    total = 0
    i = 0 - n
    while i < 0:
        total = total + i // 3
        total = total + i % 7
        i = i + 1
    return total


def div_by_zero_guard(n):
    """除数为 0 时必须抛 `ZeroDivisionError`（C 值路径要能退回去）。"""
    total = 0
    i = 0
    step = n % 3
    while i < 3:
        total = total + i // step
        i = i + 1
    return total


def aug_int_loop(n):
    """**复合赋值的 C 值路径**：`+=` / `-=` / `*=` / `//=` / `%=` 全程不装箱。"""
    total = 0
    i = 0
    while i < n:
        total += i
        total -= 1
        total *= 2
        total //= 3
        total %= 10007
        i += 1
    return total


def aug_overflow(n):
    """复合赋值也要能**溢出回退**（进位到任意精度，值必须仍然正确）。"""
    x = 1
    i = 0
    while i < n:
        x *= 1000003
        i += 1
    return x


def param_int_loop(n):
    """**整型参数 + 入口守卫**：`n` 是参数，只在"精确 int 且装得进 int64"时走 C 值。"""
    total = 0
    i = 0
    while i < n:
        total += i
        i += 1
    return total


def param_aug_down(n):
    """参数被复合赋值（`n -= 1`）：第 24 轮的 C 值路径让它也能不装箱。"""
    total = 0
    while n > 0:
        total += n
        n -= 1
    return total


def list_store_loop(n):
    """**列表下标写入**：`xs[i] = v` 走 `PyList_CheckExact` + 直接写槽位（带负索引/越界语义）。"""
    xs = [0, 0, 0, 0, 0, 0, 0, 0]
    i = 0
    while i < n:
        xs[i % 8] = i
        i = i + 1
    xs[-1] = 99
    return xs[0] + xs[7]


def list_slice_loop(n):
    """**常量切片**：`xs[1:4]` 走 `PyList_GetSlice`（负边界自己折算 —— C API 不折算）。"""
    xs = [1, 2, 3, 4, 5, 6, 7, 8]
    total = 0
    i = 0
    while i < n:
        total = total + len(xs[1:4]) + len(xs[-3:-1]) + len(xs[2:])
        i = i + 1
    return total


def tuple_slice_loop(n, pair):
    """**元组常量切片**：`pair[1:4]` 走 `PyTuple_GetSlice`（返回的必须是 tuple，不是 list）。"""
    total = 0
    i = 0
    while i < n:
        part = pair[1:4]
        total = total + len(part) + part[0]
        tail = pair[-2:]
        total = total + len(tail)
        i = i + 1
    return total


def percent_format_loop(n):
    """**字面量格式串的 `%`**：走 `PyUnicode_Format`（跳过槽位分派）。"""
    total = 0
    i = 0
    while i < n:
        text = "i=%d half=%.1f" % (i, i / 2)
        total = total + len(text)
        i = i + 1
    return total


def bit_ops_loop(n):
    """**位运算进整数流**（`& | ^ << >>`）：全程 C 值，溢出/负移位数退回装箱。"""
    acc = 0
    x = 1
    i = 0
    while i < n:
        x = (x << 1) & 65535
        acc = acc + (x ^ i)
        acc = acc + (x >> 2)
        acc = acc | 1
        i = i + 1
    return acc


def shift_overflow(n):
    """左移溢出必须退回任意精度（`1 << 100` 装不进 int64）。"""
    x = 1
    i = 0
    while i < n:
        x = x << 10
        i = i + 1
    return x


def value_level_int(n):
    """**值级整数事实**：三元表达式 / `int(x)` 恒等 / `~x` 都留在 C 值里。"""
    acc = 0
    i = 0
    while i < n:
        acc = acc + (i if i & 1 else -i)
        acc = acc + int(i) * 2
        acc = acc + (~i)
        i = i + 1
    return acc


def list_elem_sum(n):
    """**列表元素的整数推测**：`xs[j]` 带 `PyList_CheckExact` + `PyLong_CheckExact` 双守卫。"""
    xs = []
    i = 0
    while i < n:
        xs.append(i * 3)
        i = i + 1
    total = 0
    j = 0
    while j < n:
        total = total + xs[j]
        j = j + 1
    return total


def list_elem_mixed(n):
    """列表里混进**非整数**时必须退回装箱（值要仍然正确）。"""
    xs = [1, 2.5, 3]
    total = 0
    j = 0
    while j < 3:
        total = total + xs[j]
        j = j + 1
    return total