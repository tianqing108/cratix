"""`except` 里的异常状态：AOT 现在与源码一致（#392 / #404）。

本轮修好 ✅（用 `PyErr_SetExcInfo` 设**完整三元组**，见 ROADMAP #404）：
- handler 里 `sys.exc_info()` 的 **kind / value** 与源码一致 ✅；
- `except` 里抛新异常 -> `__context__` **自动**指向正在处理的异常 ✅（`raise X from None` 的
  `__suppress_context__` 也随之正确 ✅）。

**traceback 仍然不同**（源码有帧、AOT 没有）—— 这是已知限制（#205：AOT 帧不进 traceback），
不是新缺口；所以这里只比 kind / value ✅。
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
import sys


def exc_info_state():
    try:
        raise ValueError("inner")
    except ValueError:
        kind, value, tb = sys.exc_info()
        return [getattr(kind, "__name__", None), getattr(value, "__class__", type(None)).__name__, tb is not None]
"""


CONTEXT_SOURCE = """
def implicit_context():
    try:
        raise ValueError("inner")
    except ValueError:
        raise KeyError("outer")


def probe():
    try:
        implicit_context()
    except KeyError as exc:
        return [type(exc.__context__).__name__, exc.__suppress_context__]
"""


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


def _build(source: str, stem: str, root: Path):
    src_path = root / (stem + ".py")
    src_path.write_text(source, encoding="utf-8")
    mc = driver.compile_module(src_path, stem)
    pyd = driver.build_pyd(mc, root)
    return loader.load_compiled_module(pyd, mc.init_symbol)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class HandlerExceptionStateTest(unittest.TestCase):

    def test_handler_sees_kind_and_value(self):
        reference = {}
        exec(compile(SOURCE, "excstate_mod.py", "exec"), reference)
        aot = _build(SOURCE, "excstate_mod", Path(tempfile.mkdtemp(prefix="cratix_excstate_")))
        expected = reference["exc_info_state"]()
        actual = aot.exc_info_state()
        # 只比 kind / value（traceback 是已知限制 #205）。
        self.assertEqual(actual[:2], expected[:2])

    def test_implicit_context_matches_source(self):
        reference = {}
        exec(compile(CONTEXT_SOURCE, "ctxbasic_mod.py", "exec"), reference)
        aot = _build(CONTEXT_SOURCE, "ctxbasic_mod", Path(tempfile.mkdtemp(prefix="cratix_ctxbasic_")))
        self.assertEqual(aot.probe(), reference["probe"]())


if __name__ == "__main__":
    unittest.main()
