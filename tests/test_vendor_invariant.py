"""不变量 7：`stub/stub.c` 是 cratix 自有文件，`vendor_sync` 用标记校验保护它。

这里不跑真正的同步（会动一大堆 vendored 文件），只校验**标记本身**：
1. 必备改造标记都在；
2. 上游标识一个都不该出现（改名必须生效）；
3. `vendor_sync` 确实把 `stub/stub.c` 列进了「不覆盖」清单。
"""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUB_C = ROOT / 'src' / 'cratix' / 'stub' / 'stub.c'
VENDOR_SYNC = ROOT / 'scripts' / 'vendor_sync.py'


def _load_vendor_sync():
    spec = importlib.util.spec_from_file_location('cratix_vendor_sync', VENDOR_SYNC)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class StubCInvariantTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.text = STUB_C.read_text(encoding='utf-8', errors='replace')
        cls.vendor = _load_vendor_sync()

    def test_01_required_markers_present(self):
        missing = [m for m in self.vendor.STUB_C_REQUIRED if m not in self.text]
        self.assertEqual(missing, [], 'stub.c 缺少改造标记：' + ', '.join(missing))

    def test_02_upstream_names_absent(self):
        found = [m for m in self.vendor.STUB_C_FORBIDDEN if m in self.text]
        self.assertEqual(found, [], 'stub.c 里还有上游标识：' + ', '.join(found))

    def test_03_vendor_sync_keeps_stub_c(self):
        # vendor_sync 的排除清单里必须有 stub/stub.c，否则同步会把我们的改动冲掉
        exclude = getattr(self.vendor, 'EXCLUDE', None)
        self.assertIsNotNone(exclude, 'vendor_sync 里找不到 EXCLUDE 清单')
        self.assertIn('stub/stub.c', exclude, 'EXCLUDE 里没有 stub/stub.c')


if __name__ == '__main__':
    unittest.main()