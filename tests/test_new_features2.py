"""第二批**新近支持的语义**回归测试。

覆盖 ✅：
1. 模块级注解（`x: int` 进 `__annotations__` ✅）
2. `from __future__ import annotations`：绑定 `annotations` 名字 ✅ + **不提前求值** ✅ + 注解存字符串 ✅
3. `from pkg import 子模块`：属性取不到时**回退去导入子模块** ✅
4. `try` 的 handler 上限（>4）与深层嵌套（12 层内）✅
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


def _build(tmp: Path, source_text: str, module_name: str):
    source = tmp / (module_name.split(".")[-1] + ".py")
    source.write_text(textwrap.dedent(source_text), encoding="utf-8")
    mc = driver.compile_module(source, module_name)
    assert mc.module_ok, mc.module_reason
    pyd = driver.build_pyd(mc, tmp / "out")
    return mc, loader.load_compiled_module(pyd, mc.init_symbol)


class ModuleAnnotationsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cratix_ann_"))
        cls.mc, cls.mod = _build(cls.tmp, '''
        """模块级注解。"""

        count: int = 3
        label: str
        ''', "ann_mod")

    def test_annotations_recorded(self):
        ann = getattr(self.mod, "__annotations__", None)
        self.assertIsNotNone(ann, "缺少 __annotations__")
        self.assertIn("count", ann)
        self.assertIn("label", ann)
        self.assertIs(ann["label"], str, "注解应该被求值成类型对象")


class FutureAnnotationsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cratix_fut_"))
        # `Undefined` 故意不存在 ✅：如果"提前求值注解"就会 ImportError/NameError ✅
        cls.mc, cls.mod = _build(cls.tmp, '''
        """future 注解。"""
        from __future__ import annotations

        value: Undefined = 5
        ''', "fut_mod")

    def test_name_bound(self):
        self.assertTrue(hasattr(self.mod, "annotations"), "缺少 from __future__ 绑定的 annotations 名字")

    def test_not_evaluated(self):
        """模块能导入就说明**没有提前求值** ✅（`Undefined` 并不存在 ✅）。"""
        self.assertEqual(self.mod.value, 5)

    def test_annotations_are_strings(self):
        ann = getattr(self.mod, "__annotations__", {}) or {}
        self.assertEqual(ann.get("value"), "Undefined", "future 注解应该存成字符串")


class SubmoduleImportTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cratix_sub_"))
        pkg = cls.tmp / "subpkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text('"""包。"""\n', encoding="utf-8")
        (pkg / "sub.py").write_text("VALUE = 42\n", encoding="utf-8")
        cls.caller = cls.tmp
        if str(cls.tmp) not in sys.path:
            sys.path.insert(0, str(cls.tmp))
        try:
            cls.mc, cls.mod = _build(cls.tmp, '''
            """from pkg import 子模块。"""
            from subpkg import sub


            def read():
                return sub.VALUE
            ''', "subpkg.user_mod")
        finally:
            pass

    def test_submodule_attribute(self):
        self.assertEqual(self.mod.read(), 42)


class ManyHandlersTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cratix_h_"))
        cls.mc, cls.mod = _build(cls.tmp, '''
        """6 个 handler + 9 层 try 嵌套（旧上限是 4 / 8）。"""


        def many(value):
            out = []
            try:
                if value > 0:
                    raise ValueError("x")
                out.append(0)
            except ValueError:
                out.append(1)
            except KeyError:
                out.append(2)
            except TypeError:
                out.append(3)
            except IndexError:
                out.append(4)
            except OSError:
                out.append(5)
            except Exception:
                out.append(6)
            return out


        def deep(value):
            depth = 0
            try:
                try:
                    try:
                        try:
                            try:
                                try:
                                    try:
                                        try:
                                            try:
                                                depth = value + 1
                                            finally:
                                                depth = depth + 0
                                        finally:
                                            depth = depth + 0
                                    finally:
                                        depth = depth + 0
                                finally:
                                    depth = depth + 0
                            finally:
                                depth = depth + 0
                        finally:
                            depth = depth + 0
                    finally:
                        depth = depth + 0
                finally:
                    depth = depth + 0
            finally:
                depth = depth + 0
            return depth
        ''', "handlers_mod")

    def test_many_handlers(self):
        bad = [p for p in self.mc.plans if not p.supported and p.name == "many"]
        self.assertEqual(bad, [], "many 走了回退：" + (bad[0].reason if bad else ""))
        self.assertEqual(self.mod.many(1), [1])
        self.assertEqual(self.mod.many(0), [0])

    def test_deep_nesting(self):
        bad = [p for p in self.mc.plans if not p.supported and p.name == "deep"]
        self.assertEqual(bad, [], "deep 走了回退：" + (bad[0].reason if bad else ""))
        self.assertEqual(self.mod.deep(4), 5)


if __name__ == "__main__":
    unittest.main()
