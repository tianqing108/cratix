"""`collect_project_data`：项目数据文件收集 + 未匹配模式。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.packaging.payload import collect_project_data


class ProjectDataCollectTest(unittest.TestCase):

    def test_collects_matches_and_reports_unmatched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app").mkdir()
            (root / "app" / "data.txt").write_text("hello", encoding="utf-8")
            (root / "app" / "tpl.json").write_text('{"a": 1}', encoding="utf-8")
            (root / "app" / "skip.bin").write_bytes(b"x")
            entries: dict = {}
            result = collect_project_data(
                root, ["app/*.txt", "app/*.json", "nope/*.bin"], entries, lambda *a, **k: None
            )
            self.assertEqual(result["added"], ["app/data.txt", "app/tpl.json"])
            self.assertEqual(result["unmatched"], ["nope/*.bin"])
            self.assertEqual(entries["app/data.txt"], b"hello")
            self.assertEqual(set(entries), {"app/data.txt", "app/tpl.json"})

    def test_empty_patterns(self):
        with tempfile.TemporaryDirectory() as tmp:
            entries: dict = {}
            result = collect_project_data(Path(tmp), [], entries, lambda *a, **k: None)
            self.assertEqual(result, {"added": [], "unmatched": []})
            self.assertEqual(entries, {})


if __name__ == "__main__":
    unittest.main()
