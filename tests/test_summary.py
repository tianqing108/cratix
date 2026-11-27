"""构建摘要：人类可读体积 + 每个产物单独一行。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.build.pipeline import _human_bytes, _print_summary


class HumanBytesTest(unittest.TestCase):

    def test_units(self):
        self.assertEqual(_human_bytes(0), "0 B")
        self.assertEqual(_human_bytes(1023), "1023 B")
        self.assertEqual(_human_bytes(1536), "1.5 KB")
        self.assertEqual(_human_bytes(1024 * 1024), "1 MB")
        self.assertEqual(_human_bytes(15537865), "14.8 MB")


class SummaryTest(unittest.TestCase):

    def test_each_artifact_has_own_size(self):
        lines = []
        _print_summary(
            {
                "compiler_class": {"aot": 1, "pyc": 2},
                "entry_count": 100,
                "artifacts": [
                    {"path": "out/a.exe", "bytes": 15537865},
                    {"path": "out/a_dir", "bytes": 2048},
                ],
                "exe_sha256": "deadbeefdeadbeef",
                "timings": {"拼装": 1.5},
                "total_seconds": 2.5,
            },
            lines.append,
        )
        text = "\n".join(lines)
        self.assertIn("out/a.exe  14.8 MB（15537865 字节）", text)
        self.assertIn("out/a_dir  2 KB（2048 字节）", text)
        self.assertIn("sha256：deadbeefdeadbeef", text)


if __name__ == "__main__":
    unittest.main()
