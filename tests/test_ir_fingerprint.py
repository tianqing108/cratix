"""**IR 指纹门** —— 优化后的 IR 形状被钉在 `tests/golden/ir_fingerprint.json`。

为什么要有它：折叠 / 语句简化 / 常量传播 / 站点过滤这些改动**不改语义**，
却会悄悄改变生成的 IR（进而改变 C 与性能）。以前只能靠"盯着输出看"。
指纹把它们变成评审里**可读的 diff**：要么确认是有意改动（`--write` 重生成），
要么当场发现回归。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden" / "ir_fingerprint.json"


def _load_script():
    path = ROOT / "scripts" / "ir_fingerprint.py"
    spec = importlib.util.spec_from_file_location("ir_fingerprint", path)
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(ROOT / "src"))
    spec.loader.exec_module(module)
    return module


class IrFingerprintTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.script = _load_script()
        cls.current = cls.script.collect()
        cls.golden = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def test_fingerprint_matches_golden(self):
        changes = self.script._diff(self.golden, self.current)
        self.assertEqual(
            changes, [],
            "优化后的 IR 形状变了（有意改动请跑 python scripts/ir_fingerprint.py --write）："
            + repr(changes[:10]),
        )

    def test_golden_covers_enough_functions(self):
        # 防"快照悄悄缩水"：语料一旦漏编，指纹门会假绿。
        self.assertGreaterEqual(len(self.current), 250, "指纹覆盖的函数太少了")
        self.assertEqual(len(self.current), len(self.golden))

    def test_gate_has_teeth(self):
        """指纹门真的会报差异（不是摆设）：拿当前快照和"少一个函数"的比。"""
        shrunk = dict(self.current)
        shrunk.pop(next(iter(shrunk)))
        self.assertTrue(self.script._diff(shrunk, self.current), "少一个函数必须报出来")
        changed = dict(self.current)
        first = next(iter(changed))
        changed[first] = dict(changed[first], n=changed[first]["n"] + 1)
        self.assertTrue(self.script._diff(self.current, changed), "节点数变化必须报出来")

    def test_ir_snapshot_roundtrips(self):
        """`dump` / `load` 必须**无损**（指纹门就是靠它做的）：431+ 个函数逐个往返。

        这条抓到过一个真 bug：`frozenset` / 复数 / `...` 三种常量没被编码，
        任何含 `1j` 的函数都会让 `json.dumps(dump(...))` 抛 TypeError。
        """
        from crft.compiler import driver, ir as ir
        checked = 0
        # 直接走编译结果（比指纹更原始：指纹已经丢掉一部分字段）
        for path in self.script._corpus_files():
            module_compile = driver.compile_module(path, "rt_" + path.stem)
            for gen in (module_compile.functions or ()):
                body = list(getattr(gen, "body", ()) or ())
                if not body:
                    continue
                node = ir.node("module", body=body)
                first = ir.dump(node)
                again = ir.load(json.loads(json.dumps(first)))
                self.assertEqual(ir.dump(again), first, gen.func_name + " 的 IR 往返不一致")
                checked += 1
        self.assertGreaterEqual(checked, 250, "往返检查覆盖的函数太少了")

    def test_ir_snapshot_handles_exotic_constants(self):
        """`1j` / `frozenset` / `...` / NaN / bytes 这些常量要能进 JSON 快照。"""
        from crft.compiler import ir as ir
        cases = [
            complex(1, 2), float("nan"), float("inf"), b"\x00\x01",
            frozenset({1, 2}), Ellipsis, (1, "a", None), {"k": [1, (2, 3)]},
        ]
        for value in cases:
            node = ir.node("const", value=value)
            first = ir.dump(node)
            again = ir.load(json.loads(json.dumps(first)))
            self.assertEqual(ir.dump(again), first, repr(value))

    def test_complex_literal_in_function_is_dumpable(self):
        """含 `1j` 的函数必须能生成 JSON 快照（曾经直接 TypeError）。"""
        import tempfile
        from crft.compiler import driver, ir as ir
        source = "def f():\n    return 1j\n\n\ndef g():\n    z = 2 + 3j\n    return z\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mod_complex.py"
            path.write_text(source, encoding="utf-8")
            mc = driver.compile_module(path, "mod_complex")
        self.assertTrue(mc.module_ok, getattr(mc, "module_reason", ""))
        for gen in mc.functions:
            body = list(getattr(gen, "body", ()) or ())
            if not body:
                continue
            json.dumps(ir.dump(ir.node("module", body=body)))

    def test_int_facts_visible_in_fingerprint(self):
        # 第 11~13 轮的整数事实必须能在指纹里看见（否则这个门抓不到那类回归）
        self.assertTrue(any(row["i"] for row in self.current.values()), "没有任何函数带整数读")


if __name__ == "__main__":
    unittest.main()
