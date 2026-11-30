"""`except` 里 AOT 看不到异常状态：`sys.exc_info()` 全是 None（#392）。

源码：`except ValueError: sys.exc_info()[0]` 是 `ValueError` 类、`[1]` 是实例、`[2]` 是 traceback。
AOT：三个都是 None —— 因为我们的 handler 分派把异常**只**存在自己的 C 变量里，
没有同步解释器的 `exc_info`。

影响（真实代码常见）：`logging.exception(...)`、`traceback.print_exc()`、
`sys.exc_info()` 这些"读解释器异常状态"的写法在 AOT 函数里会拿不到东西；
`raise ... from X` 的 `__context__` 也是同一个根因（#380 ✅ / #391 ✅）。

用 `expectedFailure` 钉住：修好后会报 unexpected success。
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


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class HandlerExceptionStateGapTest(unittest.TestCase):

    @unittest.expectedFailure
    def test_handler_sees_exception_state(self):
        reference = {}
        exec(compile(SOURCE, "excstate_mod.py", "exec"), reference)
        root = Path(tempfile.mkdtemp(prefix="cratix_excstate_"))
        src_path = root / "excstate_mod.py"
        src_path.write_text(SOURCE, encoding="utf-8")
        mc = driver.compile_module(src_path, "excstate_mod")
        pyd = driver.build_pyd(mc, root)
        aot = loader.load_compiled_module(pyd, mc.init_symbol)
        self.assertEqual(aot.exc_info_state(), reference["exc_info_state"]())


if __name__ == "__main__":
    unittest.main()
