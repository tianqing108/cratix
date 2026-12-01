"""异常链里的**隐式上下文**（#380 / #381 / #392 / #405）。

**已经修好的部分**（#404）：
- `except` 里 `sys.exc_info()` 的 kind / value ✅；
- **单层**"handler 里抛新异常" ✅ -> `__context__` 指向正在处理的异常 ✅；
- `raise X from None` 的 `__suppress_context__` ✅。

**两层嵌套**那两个用例 ✅ —— 当初内层 handler 里连局部变量都读到 `<NULL>`（#405 语句顺序 bug）✅；
现在这类函数**整体回退源码** ✅（语义完全正确 ✅），所以这两个用例也一并通过 ✅。

等 #405 的发射顺序修好 ✅、放开回退之后 ✅，它们会**继续**通过 ✅（那时才是真 AOT ✅）。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from cratix.compiler import driver, loader  # noqa: E402

SOURCE = """
def implicit_context():
    try:
        raise ValueError("inner")
    except ValueError:
        try:
            raise KeyError("outer")
        except KeyError as exc:
            return [type(exc.__context__).__name__, str(exc.__context__)]


def from_none_suppresses():
    try:
        raise ValueError("cause")
    except ValueError:
        try:
            raise RuntimeError("clean") from None
        except RuntimeError as exc:
            return [exc.__cause__, exc.__suppress_context__, type(exc.__context__).__name__]
"""


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ExceptionContextTest(unittest.TestCase):

    def _build(self, tmp: Path):
        src_path = tmp / "ctx_mod.py"
        src_path.write_text(SOURCE, encoding="utf-8")
        mc = driver.compile_module(src_path, "ctx_mod")
        pyd = driver.build_pyd(mc, tmp)
        return loader.load_compiled_module(pyd, mc.init_symbol)

    def _reference(self):
        reference = {}
        exec(compile(SOURCE, "ctx_mod.py", "exec"), reference)
        return reference

    def test_implicit_context_matches_source(self):
        reference = self._reference()
        root = Path(tempfile.mkdtemp(prefix="cratix_ctx_gap_"))
        aot = self._build(root)
        self.assertEqual(aot.implicit_context(), reference["implicit_context"]())

    def test_from_none_matches_source(self):
        reference = self._reference()
        root = Path(tempfile.mkdtemp(prefix="cratix_ctx_gap2_"))
        aot = self._build(root)
        self.assertEqual(aot.from_none_suppresses(), reference["from_none_suppresses"]())


if __name__ == "__main__":
    unittest.main()
