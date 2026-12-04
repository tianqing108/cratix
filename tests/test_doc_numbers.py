"""**同一组数字在文档里必须一致**（#487 / #488）。

为什么需要：README 里覆盖率出现过 **97.1%** 与 **97.2%** 两种说法（同一份文件、同一批数字），
读者不知道该信哪个；这类漂移**单测抓不到**、渲染也看不出来。

口径（不做环境依赖 —— 只比"文档内部是否自洽"或"文档 ↔ 仓库"）：

1. README 里 stdlib / pip 的函数 AOT 百分比**各出现多次**时，必须完全一致；
2. `docs/aot-coverage.md` 里的函数 AOT 数必须与 README 是同一个数；
3. README 里写的"**N 项测试**"必须等于**实际用例数**（#488，每加用例都会变）。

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

    def test_ir_doc_test_count_matches_suite(self):
        """`docs/ir-optimization.md` 里写的 IR 单测数必须等于实际用例数（防漂移）。"""
        import unittest as _unittest
        text = _read(ROOT / "docs" / "ir-optimization.md")
        import re as _re
        match = _re.search(r"含 IR 单测 (\d+) 项", text)
        self.assertIsNotNone(match, "文档里没写 IR 单测数")
        loader = _unittest.TestLoader()
        suite = loader.loadTestsFromNames(["tests.test_ir_optimize", "tests.test_ir_fingerprint"])
        self.assertEqual(int(match.group(1)), suite.countTestCases())

    def test_stdlib_percentages_agree(self):
        text = _read(README)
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

    def test_readme_test_count_matches_suite(self):
        """README 里写的"**N 项测试**"必须等于实际用例数（#488）。

        为什么需要：这个数**每加一个用例就变** —— 手改文档必然漏；漏了以后读者对"质量门"的规模就没概念。
        """
        total = unittest.TestLoader().discover(
            str(ROOT / "tests"), top_level_dir=str(ROOT),
        ).countTestCases()
        text = _read(README)
        found = re.findall(r"\*\*([0-9]+) 项测试\*\*", text)
        self.assertTrue(found, "README 里没找到 \"**N 项测试**\"")
        for value in sorted(set(found)):
            self.assertEqual(int(value), total, "README 写 %s 项测试，实际 %d 项" % (value, total))


if __name__ == "__main__":
    unittest.main()
