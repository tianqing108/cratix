"""构建期入口属性静态检查（只抓明显拼写错误，动态注入要跳过）。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.build.pipeline import _validate_entry_attr


def _cfg(attr: str):
    return SimpleNamespace(entry="app.main:" + attr, entry_attr=attr)


class EntryAttrTest(unittest.TestCase):

    def _check(self, source: str, attr: str = "main"):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "main.py"
            path.write_text(source, encoding="utf-8")
            _validate_entry_attr(_cfg(attr), path)

    def test_missing_attr_raises(self):
        with self.assertRaises(SystemExit) as ctx:
            self._check("def ok():\n    return 1\n")
        self.assertIn("入口属性在源码里找不到", str(ctx.exception))

    def test_defined_forms_pass(self):
        cases = [
            "def main():\n    return 0\n",
            "async def main():\n    return 0\n",
            "class main:\n    pass\n",
            "main = lambda: 0\n",
            "from other import main\n",
            "from other import x as main\n",
            "if True:\n    def main():\n        return 0\n",
            "with open('x') as f:\n    main = f\n",
        ]
        for source in cases:
            with self.subTest(source=source):
                self._check(source)

    def test_dynamic_injection_skips(self):
        cases = [
            "def __getattr__(name):\n    return 1\n",
            "from other import *\n",
            "exec('main = 1')\n",
            "globals()['main'] = 1\n",
            "setattr(object, 'main', 1)\n",
        ]
        for source in cases:
            with self.subTest(source=source):
                self._check(source)  # 不抛 -> 跳过静态检查

    def test_syntax_error_skips(self):
        self._check("def broken(:\n    pass\n")


if __name__ == "__main__":
    unittest.main()
