"""`@dataclass` + `__post_init__`：AOT 写（槽位）与 Python 读（属性协议）的**视图不一致**（#388）。

实测（Round 163）：

```python
@dataclass
class R:
    a: int
    b: int
    ln: int = -1
    def __post_init__(self):
        if self.ln < 0:
            self.ln = abs(self.b - self.a)
```

AOT 内部读 `R(3, 8).ln` 得 5（走槽位）；但同一对象从 Python 层读 `obj.ln` 得 -1（走属性协议）。
根因方向：`__post_init__`（AOT 编译）把值写进**实例槽位**，而 Python 层的读走成员描述符/实例字典，
两条写路径没有对齐（Round 162 修的是"槽位为空时回退属性协议"，只解决了**读**这一半）。

用 `expectedFailure` 钉住：修好会报 unexpected success。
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
from dataclasses import dataclass


@dataclass
class Range:
    start: int
    stop: int
    length: int = -1

    def __post_init__(self):
        if self.length < 0:
            self.length = abs(self.stop - self.start)


def aot_read():
    return Range(3, 8).length
"""


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class DataclassWriteConsistencyGapTest(unittest.TestCase):

    @unittest.expectedFailure
    def test_python_view_sees_aot_write(self):
        root = Path(tempfile.mkdtemp(prefix="cratix_dcwrite_"))
        src_path = root / "dcwrite_mod.py"
        src_path.write_text(SOURCE, encoding="utf-8")
        mc = driver.compile_module(src_path, "dcwrite_mod")
        pyd = driver.build_pyd(mc, root)
        aot = loader.load_compiled_module(pyd, mc.init_symbol)
        # AOT 内部读（走槽位）已经是 5。
        self.assertEqual(aot.aot_read(), 5)
        # 同一形状的对象，从 Python 层读必须是 5（现在读到 -1）。
        self.assertEqual(aot.Range(3, 8).length, 5)


if __name__ == "__main__":
    unittest.main()
