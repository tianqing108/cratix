"""`.pyc` 规范化（#424）：跨进程稳定的字节。

标准库是在**每进程唯一的临时目录**（`<key>.tmp.<pid>.<time_ns>`）里编的，
`co_filename` 于是带上那串目录名 —— 两分空缓存构建出的整包 sha256 因此不同。
`_canonicalize_pyc(dfile=...)` 把 `co_filename`（含嵌套 code）换成稳定值，
同时把 code 里的字符串驻留规范化（与 #423 的 `meta.marshal` 同一思路）。

真正的验收是 e2e（两份空缓存 -> 同 sha256），这里只钉住函数级行为。
"""
from __future__ import annotations

import marshal
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cratix.packaging.payload import _canonical_code, _canonicalize_pyc  # noqa: E402


def _fake_pyc(code: types.CodeType) -> bytes:
    """拼一个 UNCHECKED_HASH 形态的 pyc（magic + flags + hash + marshal）。"""
    return b"CRTX" + (1).to_bytes(4, "little") + b"0" * 8 + marshal.dumps(code)


class CanonicalCodeTest(unittest.TestCase):

    def test_filename_is_replaced_recursively(self):
        code = compile("def inner():\n    return 1\n", "<t>", "exec")
        self.assertEqual(_canonical_code(code).co_filename, code.co_filename)
        replaced = _canonicalize_pyc(_fake_pyc(code), dfile="<stdlib>/x.py")
        new_code = marshal.loads(replaced[16:])
        self.assertEqual(new_code.co_filename, "<stdlib>/x.py")
        nested = [item for item in new_code.co_consts if isinstance(item, types.CodeType)]
        self.assertEqual(len(nested), 1, "应该有内层 code")
        self.assertEqual(nested[0].co_filename, "<stdlib>/x.py")

    def test_canonical_code_is_stable(self):
        code = compile("x = 'abc'\ndef f():\n    return x\n", "<t>", "exec")
        first = marshal.dumps(_canonical_code(code))
        second = marshal.dumps(_canonical_code(code))
        self.assertEqual(first, second)
        # 规范化不改变语义：文件名/常量值/名字都还在
        canon = _canonical_code(code)
        self.assertEqual(canon.co_consts, code.co_consts)
        self.assertEqual(canon.co_names, code.co_names)

    def test_broken_pyc_is_returned_unchanged(self):
        blob = b"\x00" * 32
        self.assertEqual(_canonicalize_pyc(blob), blob)
        self.assertEqual(_canonicalize_pyc(b"short"), b"short")


if __name__ == "__main__":
    unittest.main()
