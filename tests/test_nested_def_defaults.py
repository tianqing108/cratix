"""嵌套 def 的默认值必须在**外层**求值 —— 非字面量默认值的回归测试（#148）。

实测 bug：`for i in ...: def make(i=i): ...` 在 AOT 里会把默认值当成内层参数的自引用，
运行期 `PyNumber_Multiply(NULL, 2)` 访问违例（0xC0000005）。
口径：这类外层函数**整函数回退**（语义正确优先），但绝不能崩。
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


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


SOURCE = "def run(items):\n    fns = []\n    for i in range(3):\n        def make(i=i):\n            return i * 2\n        fns.append(make)\n    return [f() for f in fns] + list(items)\n\n\ndef constant_default(items):\n    def double(v=2):\n        return v * len(items)\n    return double()"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class NestedDefDefaultsTest(unittest.TestCase):

    def test_non_literal_default_does_not_crash_and_matches_source(self):
        # **不能用 TemporaryDirectory** ✅：Windows 上已加载的 .pyd 删不掉 ✅（WinError 5 ✅）。
        root = Path(tempfile.mkdtemp(prefix="cratix_ndef_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(root, ignore_errors=True))
        if True:
            src_path = root / "ndef_mod.py"
            src_path.write_text(SOURCE, encoding="utf-8")
            source_ns = {}
            exec(compile(SOURCE, str(src_path), "exec"), source_ns)
            mc = driver.compile_module(src_path, "ndef_mod")
            self.assertTrue(mc.module_ok, mc.module_reason)
            pyd = driver.build_pyd(mc, root)
            aot = loader.load_compiled_module(pyd, mc.init_symbol)
            # 非字面量默认值：允许回退（正确性优先），但必须不崩且结果一致。
            expected = source_ns["run"]([7])
            self.assertEqual(aot.run([7]), expected)
            # 字面量默认值：仍要 AOT（不能一刀切回退）。
            self.assertIn("constant_default", mc.supported_names)
            self.assertEqual(aot.constant_default([1, 2, 3]), source_ns["constant_default"]([1, 2, 3]))
            # #153 起：**非字面量默认值也 AOT**（def 语句处求值 -> 这个 def 专属的 cell 字典 ->
            # 缺省时才取），所以这里一个回退都不许有。
            reasons = [plan.reason for plan in mc.plans if not plan.supported]
            self.assertEqual(reasons, [])
            self.assertIn("run", mc.supported_names)
            # 循环里的 def 必须**各自记住当次的值**（不是共享同一份）。
            self.assertEqual(aot.run([]), [0, 2, 4])


if __name__ == "__main__":
    unittest.main()