"""异常链里"隐式上下文"的现状钉子（#380 / #381）。

CPython 在 `except` 里抛新异常时，会把"正在处理的异常"塞进 `__context__`；
AOT 目前还没有同步解释器的 handled 状态，所以 `__context__` 是 None、
`raise X from None` 的 `__suppress_context__` 也拿不到正确上下文。

这里用 `expectedFailure` 钉住现状：
- 现在必须失败（说明缺口还在）；
- 哪天修好了，unittest 会报 "unexpected success" —— 那时把它改成普通断言即可。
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
class ExceptionContextGapTest(unittest.TestCase):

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

    @unittest.expectedFailure
    def test_implicit_context_matches_source(self):
        reference = self._reference()
        root = Path(tempfile.mkdtemp(prefix="cratix_ctx_gap_"))
        aot = self._build(root)
        self.assertEqual(aot.implicit_context(), reference["implicit_context"]())

    @unittest.expectedFailure
    def test_from_none_matches_source(self):
        reference = self._reference()
        root = Path(tempfile.mkdtemp(prefix="cratix_ctx_gap2_"))
        aot = self._build(root)
        self.assertEqual(aot.from_none_suppresses(), reference["from_none_suppresses"]())


if __name__ == "__main__":
    unittest.main()
