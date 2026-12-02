"""应用清单的渲染（#469 / #475）：纯 Python 单测，不编 C。

`build_stub` 会把这份 XML 写进 `.rc` 再编进 exe —— 这里只钉**文本契约**：
DPI 感知、长路径、以及三种 UAC 级别（含"未知值回落 asInvoker"）。
"""
from __future__ import annotations

import unittest

from cratix.packaging.stubbuild import _manifest_xml


class ManifestXmlTest(unittest.TestCase):

    def test_default_is_as_invoker(self):
        xml = _manifest_xml()
        self.assertIn('level="asInvoker"', xml)
        self.assertIn("dpiAwareness", xml)
        self.assertIn("longPathAware", xml)
        self.assertIn("permonitorv2", xml)
        self.assertTrue(xml.startswith("<?xml"), "清单必须以 XML 声明开头")
        self.assertIn("</assembly>", xml)

    def test_admin_and_highest(self):
        self.assertIn('level="requireAdministrator"', _manifest_xml("admin" if False else "requireAdministrator"))
        self.assertIn('level="highestAvailable"', _manifest_xml("highestAvailable"))

    def test_unknown_level_falls_back(self):
        # **未知值不许静默变成空 level** —— 必须回落到 asInvoker（清单写坏会让进程起不来）
        xml = _manifest_xml("whatever")
        self.assertIn('level="asInvoker"', xml)
        self.assertNotIn("whatever", xml)


if __name__ == "__main__":
    unittest.main()
