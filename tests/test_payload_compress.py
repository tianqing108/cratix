"""载荷条目压缩策略（`entry_compress_type`）。"""
from __future__ import annotations

import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.packaging import payload


class EntryCompressTypeTest(unittest.TestCase):

    def test_stored_entries(self):
        for name in ("native/zlib1.dll", "entry.txt", "meta.json"):
            self.assertEqual(payload.entry_compress_type(name), zipfile.ZIP_STORED, name)

    def test_pyc_and_metadata_are_deflate(self):
        self.assertEqual(payload.entry_compress_type("stdlib/json/__init__.pyc"), zipfile.ZIP_DEFLATED)
        # importlib.metadata 在产物里用 zipfile 读 METADATA：ZSTD 需要 compression.zstd 模块，可能不在
        self.assertEqual(
            payload.entry_compress_type("pluggy-1.7.0.dist-info/METADATA"), zipfile.ZIP_DEFLATED
        )

    def test_binaries_are_zstd(self):
        self.assertEqual(payload.entry_compress_type("python314.dll"), zipfile.ZIP_ZSTANDARD)
        self.assertEqual(payload.entry_compress_type("pluggy/__init__.py"), zipfile.ZIP_ZSTANDARD)


if __name__ == "__main__":
    unittest.main()
