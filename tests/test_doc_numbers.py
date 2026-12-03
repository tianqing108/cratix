"""**同一组数字在文档里必须一致**（#487）。

为什么需要：README 里覆盖率出现过 **97.1%** 与 **97.2%** 两种说法（同一份文件、同一批数字），
读者不知道该信哪个；这类漂移**单测抓不到**、渲染也看不出来。

口径（不做环境依赖 ✅ —— 只比"文档内部是否自洽" ✅）：

1. README 里 stdlib / pip 的函数 AOT 数与百分比**各出现多次**时，必须**完全一致**；
2. `docs/aot-coverage.md` 里的函数 AOT 数必须与 README **同一个数**。

不校验的：耗时（每轮都在变，见 README 的质量门一节）、模块数（改代码会变）。
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
COVERAGE = ROOT / "docs" / "aot-coverage.md"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class DocNumbersTest(unittest.TestCase):

    def test_stdlib_percentages_agree(self):
        text = _read(README)
        # 形如 `函数 AOT **15011 / 97.1%**` 与 `stdlib 97.1%`
        found = set(re.findall(r"stdlib[^0-9]{0,6}([0-9]{2}\.[0-9])%", text))
        found |= set(re.findall(r"函数 AOT \*\*[0-9]+ / ([0-9]{2}\.[0-9])%\*\*", text))
        self.assertTrue(found, "README 里没找到 stdlib 覆盖率百分比")
        self.assertEqual(len(found), 1, "README 里 stdlib 覆盖率有两种说法：" + repr(sorted(found)))

    def test_pip_percentages_agree(self):
        text = _read(README)
        found = set(re.findall(r"pip[^0-9]{0,8}([0-9]{2}\.[0-9])%", text))
        found |= set(re.findall(r"函数 AOT [0-9]+ / ([0-9]{2}\.[0-9])%", text))
        self.assertTrue(found, "README 里没找到 pip 覆盖率百分比")
        self.assertEqual(len(found), 1, "README 里 pip 覆盖率有两种说法：" + repr(sorted(found)))

    def test_aot_numbers_match_coverage_doc(self):
        readme = _read(README)
        doc = _read(COVERAGE)
        readme_numbers = set(re.findall(r"函数 AOT \*\*([0-9]+)", readme))
        doc_numbers = set(re.findall(r"\| \*\*函数 AOT\*\* \| \*\*([0-9]+)\*\* \|", doc))
        self.assertTrue(readme_numbers, "README 里没找到函数 AOT 数")
        self.assertTrue(doc_numbers, "覆盖率文档里没找到函数 AOT 数")
        self.assertTrue(
            readme_numbers & doc_numbers,
            "README 与覆盖率文档的函数 AOT 数对不上：README %r / 文档 %r"
            % (sorted(readme_numbers), sorted(doc_numbers)),
        )


if __name__ == "__main__":
    unittest.main()
