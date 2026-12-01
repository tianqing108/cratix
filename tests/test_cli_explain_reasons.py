"""`cratix explain` 对回退原因的**构成拆分**（#421）。

覆盖率里的"回退"混着两类东西：

- **设计性回退**：生成器 / async / `yield from` —— 语义正确，只是没有加速；
- **真缺口**：函数体过大、重名方法、元类、模块级语句等。

混在一起看，97% 的覆盖率读起来像"3% 是 bug"。所以 `explain` 现在把两者分开数。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cratix.cli import _design_fallback_count  # noqa: E402


class DesignFallbackCountTest(unittest.TestCase):

    def test_counts_generators_and_async(self):
        reasons = {
            "生成器": 192,
            "async 方法": 142,
            "yield": 33,
            "表达式类型：YieldFrom": 9,
            "函数体过大": 5,
            "类属性值不是常量：fast": 1,
        }
        self.assertEqual(_design_fallback_count(reasons), 192 + 142 + 33 + 9)

    def test_empty_and_none(self):
        self.assertEqual(_design_fallback_count({}), 0)
        self.assertEqual(_design_fallback_count(None), 0)

    def test_other_reasons_are_not_counted(self):
        reasons = {"函数体过大": 3, "重名方法": 2, "模块级语句回退": 11}
        self.assertEqual(_design_fallback_count(reasons), 0)


if __name__ == "__main__":
    unittest.main()
