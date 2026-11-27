"""verify 选择产物：**先按配置的 name/version 精确找**，再退回最新。

实测：name 带 `../` 时构建把产物写到 build/（public 之外），public 里还躺着旧产物，
按 mtime 取"最新"会验错对象（还 PASS）。
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.cli import _pick_exe


class PickExeTest(unittest.TestCase):

    def _cfg(self, out: Path, name: str, version: str):
        return SimpleNamespace(out_dir=out, name=name, version=version)

    def test_exact_product_beats_newer_stale_artifact(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "build" / "public"
            out.mkdir(parents=True)
            mine = out / "new_2.0.exe"
            mine.write_bytes(b"mine")
            stale = out / "old_1.0.exe"
            stale.write_bytes(b"stale")
            later = time.time() + 30
            os.utime(stale, (later, later))  # 旧产物反而"更新"
            self.assertEqual(_pick_exe(self._cfg(out, "new", "2.0"), ""), mine)

    def test_onedir_exact_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "build" / "public"
            (out / "new_2.0").mkdir(parents=True)
            exe = out / "new_2.0" / "new.exe"
            exe.write_bytes(b"dir")
            self.assertEqual(_pick_exe(self._cfg(out, "new", "2.0"), ""), exe)

    def test_fallback_to_newest_when_no_exact_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "build" / "public"
            out.mkdir(parents=True)
            first = out / "a.exe"
            first.write_bytes(b"a")
            second = out / "b.exe"
            second.write_bytes(b"b")
            later = time.time() + 30
            os.utime(second, (later, later))
            picked = _pick_exe(self._cfg(out, "nope", "9"), "")
            self.assertEqual(picked, second)

    def test_explicit_path_wins_and_missing_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "given.exe"
            exe.write_bytes(b"x")
            self.assertEqual(_pick_exe(None, str(exe)), exe.resolve())
            self.assertIsNone(_pick_exe(None, str(Path(tmp) / "missing.exe")))

    def test_explicit_onedir_directory_picks_single_exe(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "new_2.0"
            d.mkdir()
            exe = d / "new.exe"
            exe.write_bytes(b"x")
            self.assertEqual(_pick_exe(None, str(d)), exe)

    def test_explicit_directory_without_exe_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "empty"
            d.mkdir()
            self.assertIsNone(_pick_exe(None, str(d)))

    def test_explicit_directory_with_multiple_exes_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "multi"
            d.mkdir()
            (d / "a.exe").write_bytes(b"a")
            (d / "b.exe").write_bytes(b"b")
            self.assertIsNone(_pick_exe(None, str(d)))

    def test_cfg_none_without_explicit_returns_none(self):
        self.assertIsNone(_pick_exe(None, ""))


if __name__ == "__main__":
    unittest.main()
