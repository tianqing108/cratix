"""语料：**match 语句** ✅（字面量/单例/捕获/通配/或 + guard ✅）。"""


def classify(value):
    match value:
        case 0:
            return "zero"
        case 1 | 2:
            return "small"
        case None:
            return "none"
        case other:
            return "other:" + str(other)


def guard_case(value):
    match value:
        case 0:
            return "zero"
        case n if n > 10:
            return "big"
        case _:
            return "small"


def with_block(value):
    match value:
        case 0:
            return 0
        case n:
            total = n * 2
            if total > 10:
                return 99
            return total


def nested_match(value, flag):
    match value:
        case 0:
            match flag:
                case True:
                    return "zero-true"
                case _:
                    return "zero-false"
        case _:
            return "other"


def star_rest(value):
    match value:
        case [*items]:
            return items
        case _:
            return None


def star_split(values):
    match values:
        case []:
            return "empty"
        case [only]:
            return "one:" + str(only)
        case [first, *rest]:
            return "first:" + str(first) + " rest:" + str(rest)
        case _:
            return "other"


def as_binding(value):
    match value:
        case (0 | 1) as small:
            return "small:" + str(small)
        case other as last:
            return "other:" + str(last)


class Point:
    __match_args__ = ("x", "y")

    def __init__(self, x, y):
        self.x = x
        self.y = y


def class_pattern(value):
    match value:
        case Point(0, 1):
            return "pos01"
        case Point(x=0, y=0):
            return "origin"
        case Point(x=x, y=y) if x == y:
            return "diag:" + str(x)
        case Point(x=0):
            return "x-zero:" + str(value.y)
        case _:
            return "other"


def class_extra(value):
    match value:
        case Point(1, 2, 3):
            return "three"
        case _:
            return "other"


def class_attr_error(value):
    match value:
        case Point(z=1):
            return "z"
        case _:
            return "other"


class ConstAttrs:
    T = (1, 2)
    L = [3, 4]
    S = {5, 6}


class DictAttrs:
    D = {"a": 1}


def const_attrs():
    return [str(ConstAttrs.T), str(ConstAttrs.L), str(sorted(ConstAttrs.S)), str(DictAttrs.D)]


class Props:
    def _get(self):
        return 42

    def _set(self, value):
        pass

    # **引用类体里前面定义的方法** ✅（`firstweekday = property(get, set)` 同款 ✅）
    value = property(_get, _set)


def class_method_attr():
    return [type(Props.value).__name__, Props.value.fget(Props())]


GLOBAL_VALUE = "global-42"


class SelfAttr:
    # **同名赋值** ✅：右边在赋值前看不到类属性 ✅ -> 取模块全局 ✅（`codec = codec` 同款）
    GLOBAL_VALUE = GLOBAL_VALUE


def class_self_attr():
    return SelfAttr.GLOBAL_VALUE


def mapping_pattern(value):
    match value:
        case {"kind": "add", "value": v}:
            return "add:" + str(v)
        case {"kind": k}:
            return "kind:" + str(k)
        case {}:
            return "empty-map"
        case _:
            return "other"


def deep_nested(value):
    # **两层嵌套 def** ✅（以前第二层漏登记 ✅ -> 外层整个回退 ✅）
    def level1(add):
        def level2(mul):
            return 5 * mul

        return level2

    return level1(2)(3) + value


def _pair():
    return (10, 20)


class Unpacked:
    # **类体解包赋值** ✅：右边是函数调用 ✅（以前整类回退 ✅）
    left, right = _pair()

    def total(self):
        return self.left + self.right


def class_unpack():
    return [Unpacked.left, Unpacked.right, Unpacked().total()]


class Registry:
    # **类体下标赋值** ✅（`dispatch[type(None)] = save_none` 同款）
    store = {}

    def _value(self):
        return 7

    store["v"] = _value


def class_stmt_assign():
    return [Registry.store["v"](Registry())]


def deep_capture(value):
    # **跨层捕获** ✅：`level2` 读**祖父** `value` ✅（cell 字典父链 ✅）。
    def level1(add):
        def level2(mul):
            return (value + add) * mul

        return level2

    return level1(2)(3)


def mapping_rest(value):
    match value:
        case {"kind": k, **rest}:
            return [k, sorted(rest), sorted(rest.items())]
        case {**all_items}:
            return ["all", sorted(all_items)]


class Mutates:
    # **类体独立表达式** ✅：建类后按源码执行 ✅
    items = [1]
    items.append(2)


def class_expr():
    return list(Mutates.items)


class GenIt:
    # **槽位类 dunder 单独回退** ✅：`__iter__` 是生成器 ✅ -> 只回退这个方法 ✅
    def __init__(self, n):
        self.n = n

    def __iter__(self):
        i = 0
        while i < self.n:
            yield i
            i += 1


def class_dunder_fallback():
    return [list(GenIt(3))]


class DelAttr:
    # **类体 `del`** ✅：建类后删掉属性 ✅
    x = 1
    y = 2
    del x


def class_del():
    return [hasattr(DelAttr, "x"), hasattr(DelAttr, "y"), DelAttr.y]


class Meta(type):
    # **元类本身** ✅：`__new__` 按 CPython 语义套 staticmethod ✅
    def __new__(mcls, name, bases, ns, tag=None):
        cls = super().__new__(mcls, name, bases, ns)
        cls.tag = tag
        return cls

    def describe(cls):
        return cls.__name__ + ":" + str(cls.tag)


class MetaC(metaclass=Meta, tag=7):
    pass


def class_metaclass():
    return [MetaC.tag, MetaC.describe()]


class DupMethod:
    # **重名方法** ✅：只有最后一个留在类上 ✅
    def value(self):
        return 1

    def other(self):
        return 'x'

    def value(self):
        return 2


def class_dup_method():
    return [DupMethod().value(), DupMethod().other()]


class Mat:
    # **矩阵乘 `@`** ✅（以前整函数回退 ✅）
    def __init__(self, value):
        self.value = value

    def __matmul__(self, other):
        return Mat(self.value * 10 + other.value)

    def __imatmul__(self, other):
        self.value = self.value * 100 + other.value
        return self

    def __repr__(self):
        return 'Mat(' + str(self.value) + ')'


def class_matmul():
    m = Mat(1) @ Mat(2)
    n = Mat(3)
    n @= Mat(4)
    return [m.value, n.value]


class DelMethod:
    # **类体 `del` 删方法** ✅（以前只有属性可以 ✅）
    def keep(self):
        return 'keep'

    def drop(self):
        return 'drop'

    del drop


def class_del_method():
    return [hasattr(DelMethod, 'drop'), DelMethod().keep()]


def match_class_value(data):
    # **嵌套类模式** ✅：映射模式的值是 `str()` / `int()` ✅（以前回退 ✅）
    match data:
        case {"kind": str(), "value": int()}:
            return "typed"
        case {"kind": str()}:
            return "kind-only"
        case _:
            return "other"


if True:
    # **模块级控制流里的 def + 它自己的嵌套 def** ✅（两层都要登记 ✅）
    def mdef_outer(value):
        def inner(scale):
            return value * scale

        return inner(3)


def class_mdef_nested():
    return mdef_outer(2)


class PropChain:
    # **property 链** ✅（`@property` + `@x.setter` ✅）—— 以前整类回退 ✅
    def __init__(self):
        self._x = 1

    @property
    def x(self):
        return self._x

    @x.setter
    def x(self, value):
        self._x = value * 2


def class_property_chain():
    obj = PropChain()
    obj.x = 3
    return [obj.x, isinstance(type(obj).x, property)]


def _identity(fn):
    return fn


class PropChain2:
    # **property 链 + 额外装饰器** ✅（pdb/ssl 那种叠法 ✅）
    def __init__(self):
        self._y = 0

    @property
    @_identity
    def y(self):
        return self._y + 1

    @y.setter
    @_identity
    def y(self, value):
        self._y = value * 3


def class_property_chain_extra():
    obj = PropChain2()
    obj.y = 4
    return [obj.y, isinstance(type(obj).y, property)]


def match_builtin_seq_class(data):
    # **内置序列类的单位置子模式** ✅：`list(x)` 绑的是整个 list ✅（pdb 的写法 ✅）
    match data:
        case {"items": list(items), "tag": str(tag)}:
            return [items, tag]
        case {"items": list()}:
            return "empty"
        case _:
            return "other"


def class_sorted_fast(values):
    # **sorted 直译** ✅：返回新列表 ✅、不改入参 ✅
    out = sorted(values)
    out.append(0)
    return [out, list(values)]


def class_str0_methods(text):
    # **无参 str 方法直译** ✅：lower/upper/strip/isalnum ✅
    kept = []
    for ch in text.strip():
        if ch.isalnum():
            kept.append(ch.lower())
    return ["".join(kept), text.upper(), text.islower()]


class CrossOwner:
    def __init__(self, value):
        self.value = value

    def twice(self):
        return self.value * 2


def class_cross_calls(n):
    # **跨类直调** ✅：`owner.twice()` 不再走"属性查找 + 绑定方法" ✅
    owner = CrossOwner(3)
    total = 0
    for i in range(n):
        total = total + owner.value + owner.twice()
    return total


def class_enumerate_loop(items, start):
    # **enumerate 直译循环** ✅：省掉 enumerate 对象 + 每轮元组 ✅
    parts = []
    for index, name in enumerate(items, start):
        parts.append(str(index) + ":" + name)
    return parts


def class_str_split(text):
    # **split()/splitlines()/startswith/endswith 直译** ✅
    words = text.split()
    tail = text.rsplit()
    lines = text.splitlines()
    return [words, tail, lines, text.startswith("a"), text.endswith("z")]


def class_str_list_methods(text, values):
    # **replace/find/index/count + list.sort/reverse 直译** ✅
    values.sort()
    values.reverse()
    return [
        text.replace("a", "x"),
        text.find("b"),
        text.rfind("b"),
        text.count("b"),
        text.index("b"),
        list(values),
    ]


def class_str_case_methods(text):
    # **title/capitalize/casefold/swapcase 直译** ✅
    return [text.title(), text.capitalize(), text.casefold(), text.swapcase()]


def class_dict_items_loop(data):
    # **for k, v in d.items() 直译** ✅：精确 dict 走 PyDict_Next ✅
    parts = []
    for key, value in data.items():
        parts.append(str(key) + "=" + str(value))
    total = 0
    for key, value in data.items():
        if value > 2:
            break
        total = total + value
    return [parts, total]


class MappingLike:
    def items(self):
        return [("x", 1), ("y", 2)]


def class_dict_items_mutation():
    # **迭代中改尺寸** ✅ -> RuntimeError ✅（与 CPython 一致 ✅）
    data = {"a": 1, "b": 2}
    try:
        for key, value in data.items():
            data["c"] = 3
    except RuntimeError as exc:
        return str(exc)
    return "no-error"


def class_dict_items_mapping():
    # **非 dict 的 mapping** ✅：走通用 items() 路径 ✅
    parts = []
    for key, value in MappingLike().items():
        parts.append(str(key) + str(value))
    return parts


def class_slice_index_fast(text, values):
    # **str 常量切片 + list 精确索引** ✅
    return [
        text[:2],
        text[-2:],
        text[1:3],
        text[10:20],
        text[-100:2],
        values[0],
        values[-1],
    ]
