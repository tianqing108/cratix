"""裁剪警告的判定（与收集口径一致）。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.build.pipeline import _excluded_import_hits


class TrimWarnTest(unittest.TestCase):

    def test_prefix_semantics(self):
        policy = {"exclude_modules": ["pkg.sub"]}
        self.assertEqual(_excluded_import_hits({"pkg", "pkg.sub", "other"}, policy), ["pkg.sub"])
        policy = {"exclude_modules": ["pkg"]}
        self.assertEqual(_excluded_import_hits({"pkg", "pkg2"}, policy), ["pkg"])

    def test_stdlib_and_packages_are_exact(self):
        policy = {"exclude_stdlib": ["json"], "exclude_packages": ["pluggy"]}
        self.assertEqual(_excluded_import_hits({"json", "jsonish", "pluggy"}, policy), ["json", "pluggy"])

    def test_no_hits(self):
        self.assertEqual(_excluded_import_hits({"json", "os"}, {}), [])


if __name__ == "__main__":
    unittest.main()
