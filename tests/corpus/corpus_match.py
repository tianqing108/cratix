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
