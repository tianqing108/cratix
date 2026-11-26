"""**新近支持的语义**回归测试 —— 枚举 / `Generic[T]` / `finally` 里套 `try`。

都是这几轮补上的能力 ✅，必须有自动化覆盖 ✅（否则下次重构悄悄退回去没人知道 ✅）。
每个用例都是"**编得过 + 跑得对**" ✅（只编得过不算 ✅）。
"""
from __future__ import annotations

import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.compiler import driver, loader  # noqa: E402


class _Base(unittest.TestCase):
    SOURCE = ""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cratix_new_"))
        source = cls.tmp / "new_mod.py"
        source.write_text(textwrap.dedent(cls.SOURCE), encoding="utf-8")
        cls.mc = driver.compile_module(source, "new_mod")
        assert cls.mc.module_ok, cls.mc.module_reason
        pyd = driver.build_pyd(cls.mc, cls.tmp)
        cls.mod = loader.load_compiled_module(pyd, cls.mc.init_symbol)

    def assertAot(self, name):
        """该函数必须**没有回退** ✅（避免"功能对但其实是源码 exec"的假通过 ✅）。"""
        bad = [p for p in self.mc.plans if not p.supported and p.name == name]
        self.assertEqual(bad, [], "函数 " + name + " 走了回退：" + (bad[0].reason if bad else ""))


class EnumTest(_Base):
    SOURCE = '''
    """枚举：成员必须在建类前进命名空间 ✅（#195 ✅）。"""
    import enum


    class Color(enum.Enum):
        RED = 1
        GREEN = 2

        def label(self):
            return self.name.lower()


    class Size(enum.IntEnum):
        SMALL = 1
        BIG = 2


    def pick(value):
        return Color(value).label()


    def size_name(value):
        return Size(value).name
    '''

    def test_members_and_lookup(self):
        self.assertAot("pick")
        self.assertEqual(self.mod.pick(1), "red")
        self.assertEqual(self.mod.pick(2), "green")
        self.assertEqual(list(self.mod.Color.__members__), ["RED", "GREEN"])

    def test_int_enum(self):
        self.assertEqual(self.mod.size_name(2), "BIG")
        self.assertEqual(self.mod.Size.BIG.value, 2)


class GenericBaseTest(_Base):
    SOURCE = '''
    """带下标的基类：`Generic[T]` 靠 __mro_entries__ + __orig_bases__ ✅（#196 ✅）。"""
    from typing import Generic, TypeVar

    T = TypeVar("T")


    class Box(Generic[T]):
        def __init__(self, value):
            self.value = value

        def get(self):
            return self.value


    def unbox(value):
        return Box(value).get()
    '''

    def test_generic_class(self):
        self.assertAot("unbox")
        self.assertEqual(self.mod.unbox(7), 7)
        self.assertEqual(self.mod.Box("x").get(), "x")


class FinallyWithTryTest(_Base):
    SOURCE = '''
    """finally 体里套 try ✅：分派表要按副本复制 ✅（#202 ✅）。"""


    def with_continue(n):
        total = 0
        for i in range(n):
            try:
                if i == 1:
                    continue
                total = total + i
            finally:
                try:
                    total = total + 0
                except Exception:
                    pass
        return total


    def with_return(value):
        log = []
        try:
            return value + 1
        finally:
            try:
                log.append(7)
            except Exception:
                log.append(-1)


    def with_raise(value):
        out = []
        try:
            if value > 0:
                raise ValueError(str(value))
            out.append(1)
        finally:
            try:
                out.append(9)
            except Exception:
                pass
        return out
    '''

    def test_continue(self):
        self.assertAot("with_continue")
        self.assertEqual(self.mod.with_continue(4), 5)

    def test_return(self):
        self.assertAot("with_return")
        self.assertEqual(self.mod.with_return(3), 4)

    def test_raise(self):
        self.assertAot("with_raise")
        self.assertEqual(self.mod.with_raise(0), [1, 9])
        with self.assertRaises(ValueError):
            self.mod.with_raise(5)


if __name__ == "__main__":
    unittest.main()
