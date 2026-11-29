"""引导模块的**极简 zip 读取器** ✅ —— 不导入 zipfile ✅，行为与 zipfile 一致 ✅。"""
from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

import marshal
import os

from cratix.runtime import cratix_bootstrap
from cratix.runtime.cratix_bootstrap import _read_zip_member


class MinimalZipTest(unittest.TestCase):

    def test_reads_deflated_and_stored_members(self):
        with tempfile.TemporaryDirectory(prefix="cratix_zip_") as tmp:
            path = Path(tmp) / "payload.zip"
            payload = "{\"a\": 1, \"b\": [1, 2, 3], \"c\": \"中文\"}".encode("utf-8")
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr(zipfile.ZipInfo("meta.json"), payload, compress_type=zipfile.ZIP_DEFLATED)
                zf.writestr(zipfile.ZipInfo("stored.txt"), b"hello", compress_type=zipfile.ZIP_STORED)
                zf.writestr("pad/x.txt", b"x" * 100)
            self.assertEqual(_read_zip_member(path, "meta.json"), payload)
            self.assertEqual(_read_zip_member(path, "stored.txt"), b"hello")
            self.assertEqual(_read_zip_member(path, "pad/x.txt"), b"x" * 100)

    def test_missing_member_raises(self):
        with tempfile.TemporaryDirectory(prefix="cratix_zip2_") as tmp:
            path = Path(tmp) / "p.zip"
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("a.txt", b"a")
            with self.assertRaises(KeyError):
                _read_zip_member(path, "nope.txt")

    def test_prefixed_zip_like_onefile(self):
        # **onefile 形态** ✅：zip 前面粘着 exe 字节 ✅（偏移要按 concat 修正 ✅）。
        with tempfile.TemporaryDirectory(prefix="cratix_zip3_") as tmp:
            inner = Path(tmp) / "inner.zip"
            with zipfile.ZipFile(inner, "w") as zf:
                zf.writestr("meta.json", b"{\"x\": 1}", compress_type=zipfile.ZIP_DEFLATED)
            combined = Path(tmp) / "app.exe"
            combined.write_bytes(b"MZ" + b"\x00" * 1024 + inner.read_bytes())
            self.assertEqual(_read_zip_member(combined, "meta.json"), b"{\"x\": 1}")


class MetaLoadTest(unittest.TestCase):

    def _payload(self, tmp, files):
        path = Path(tmp) / "payload.zip"
        with zipfile.ZipFile(path, "w") as zf:
            for name, blob in files.items():
                zf.writestr(name, blob, compress_type=zipfile.ZIP_STORED)
        return path

    def test_prefers_meta_marshal(self):
        with tempfile.TemporaryDirectory(prefix="cratix_meta_") as tmp:
            path = self._payload(tmp, {
                "meta.marshal": marshal.dumps({"from": "marshal"}),
                "meta.json": b'{"from": "json"}',
            })
            old = os.environ.get("CRATIX_PAYLOAD")
            os.environ["CRATIX_PAYLOAD"] = str(path)
            try:
                cratix_bootstrap._META = None
                meta = cratix_bootstrap._load_meta()
            finally:
                cratix_bootstrap._META = None
                if old is None:
                    os.environ.pop("CRATIX_PAYLOAD", None)
                else:
                    os.environ["CRATIX_PAYLOAD"] = old
            self.assertEqual(meta, {"from": "marshal"})

    def test_falls_back_to_meta_json(self):
        with tempfile.TemporaryDirectory(prefix="cratix_meta2_") as tmp:
            path = self._payload(tmp, {"meta.json": b'{"from": "json", "n": 1}'})
            old = os.environ.get("CRATIX_PAYLOAD")
            os.environ["CRATIX_PAYLOAD"] = str(path)
            try:
                cratix_bootstrap._META = None
                meta = cratix_bootstrap._load_meta()
            finally:
                cratix_bootstrap._META = None
                if old is None:
                    os.environ.pop("CRATIX_PAYLOAD", None)
                else:
                    os.environ["CRATIX_PAYLOAD"] = old
            self.assertEqual(meta, {"from": "json", "n": 1})


if __name__ == "__main__":
    unittest.main()