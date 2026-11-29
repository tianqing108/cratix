"""环境变量文档自检 ✅ —— `docs/env-vars.md` 里写的变量必须在源码里真实存在 ✅。"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "env-vars.md"
SRC_DIRS = (ROOT / "src", ROOT / "scripts")

NAME_RE = re.compile(r"`(CRATIX_[A-Z0-9_]+)`")


def _sources() -> str:
    chunks = []
    for base in SRC_DIRS:
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.suffix.lower() in (".py", ".c", ".h"):
                chunks.append(path.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


class EnvVarsDocTest(unittest.TestCase):

    def test_documented_env_vars_exist_in_source(self):
        self.assertTrue(DOC.is_file(), "docs/env-vars.md 不存在")
        names = sorted(set(NAME_RE.findall(DOC.read_text(encoding="utf-8"))))
        self.assertGreaterEqual(len(names), 15, "文档里的变量太少：%d" % len(names))
        sources = _sources()
        missing = [name for name in names if name not in sources]
        self.assertEqual(missing, [], "文档写了但源码里没有：" + ", ".join(missing))


if __name__ == "__main__":
    unittest.main()
