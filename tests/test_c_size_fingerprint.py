"""**C 体积指纹门** —— 生成 C 的字节数被钉在 `tests/golden/c_sizes.json`。

IR 指纹（`test_ir_fingerprint`）只盯**优化后的 IR 形状**，看不到 codegen 的变化；
这一层补上"同样的 IR，吐出来的 C 有没有突然变胖"。第 23 轮那种 +20 KB/模块的回归，
以前只能靠人肉比对。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden" / "c_sizes.json"


def _load_script():
    path = ROOT / "scripts" / "c_size_fingerprint.py"
    spec = importlib.util.spec_from_file_location("c_size_fingerprint", path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "src"))
    spec.loader.exec_module(module)
    return module


class CSizeFingerprintTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.script = _load_script()
        cls.current = cls.script.collect()
        cls.golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def test_c_size_matches_golden(self):
        changes = self.script.diff(self.golden, self.current)
        self.assertEqual(
            changes, [],
            "生成的 C 体积变了（有意改动请跑 python scripts/c_size_fingerprint.py --write）："
            + repr(changes[:10]))

    def test_gate_has_teeth(self):
        """门真的会报体积变化（不是摆设）。"""
        name = next(iter(self.current))
        grown = {key: dict(value) for key, value in self.current.items()}
        grown[name]["bytes"] = grown[name]["bytes"] + 4096
        self.assertTrue(self.script.diff(self.current, grown), "体积变化必须报出来")
        shrunk = {key: dict(value) for key, value in self.current.items()}
        shrunk.pop(name)
        self.assertTrue(self.script.diff(self.current, shrunk), "语料缺失必须报出来")

    def test_golden_covers_all_corpus_files(self):
        """语料有新增就必须重新固化（否则新文件永远不会被体积回归盯上）。"""
        self.assertEqual(
            sorted(row.name for row in self.script.corpus_files()),
            sorted(self.current))
        self.assertGreaterEqual(len(self.current), 25)
        # 编译失败的语料记 -1，不许悄悄算成 0 字节
        self.assertTrue(all(row["bytes"] > 0 for row in self.current.values()), "有语料编译失败")


if __name__ == "__main__":
    unittest.main()
