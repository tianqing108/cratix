"""生成器 / 协程的**差分 fuzz** ✅（第 54 轮）。

为什么要有它：生成器状态机已经编掉了 160+ 个标准库函数，而"随机形状 + 随机输入"是唯一
能低成本覆盖到"`yield` 出现在奇怪位置 / `finally` 跨挂起 / `close()` 打断 / 带值 `return`"的办法。

做法：按小文法随机生成生成器函数源码，编译成 .pyd，然后与解释器逐个对比：

- `list(g(*args))` 的完整产出；
- `StopIteration.value`；
- 在随机位置 `close()` 之后，已经产出的部分与 `finally` 是否都被执行。
"""

from __future__ import annotations

import random
import sys
import tempfile
import unittest

from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def _random_generator(rng: random.Random, index: int) -> str:
    """造一个随机的生成器函数 ✅（形状受控，保证是合法 Python）。"""
    n = rng.randint(1, 3)
    step = rng.choice([1, 2, 3])
    lines = ["def gen%d(n):" % index, "    i = 0"]
    shape = rng.choice(["while", "while_if", "while_try", "for", "nested"])
    if shape == "while":
        lines += ["    while i < n:", "        yield i", "        i += %d" % step]
    elif shape == "while_if":
        lines += [
            "    while i < n:",
            "        if i %% %d == 0:" % n,
            "            yield i",
            "        yield i * 10",
            "        i += %d" % step,
        ]
    elif shape == "while_try":
        lines += [
            "    while i < n:",
            "        try:",
            "            yield i",
            "        finally:",
            "            LOG.append(i)",
            "        i += %d" % step,
        ]
    elif shape == "for":
        lines += ["    for k in range(n):", "        yield k * %d" % step]
    else:
        lines += [
            "    while i < n:",
            "        j = 0",
            "        while j < 2:",
            "            yield i * 10 + j",
            "            j += 1",
            "        i += %d" % step,
        ]
    if rng.random() < 0.5:
        lines.append("    return i * 100")
    return chr(10).join(lines)


def _random_module(rng: random.Random, count: int) -> str:
    parts = ["LOG = []", ""]
    for index in range(count):
        parts.append(_random_generator(rng, index))
        parts.append("")
    parts.append("def drive(n):")
    parts.append("    total = 0")
    for index in range(count):
        parts.append("    for v in gen%d(n):" % index)
        parts.append("        total += v")
    parts.append("    return total")
    return chr(10).join(parts) + chr(10)


class GeneratorDifferentialTest(unittest.TestCase):
    """随机生成器 vs 解释器：产出、`StopIteration.value`、`close()` 语义。"""

    def test_random_generators_match_interpreter(self):
        from crft.compiler import driver, loader

        rng = random.Random(20260101)
        mismatches = []
        for round_index in range(6):
            source = _random_module(rng, count=3)
            work = Path(tempfile.mkdtemp(prefix="crft_genfuzz_"))
            path = work / ("mod_genfuzz%d.py" % round_index)
            path.write_text(source, encoding="utf-8")
            module_compile = driver.compile_module(path, "mod_genfuzz%d" % round_index)
            self.assertTrue(module_compile.module_ok,
                            getattr(module_compile, "module_reason", ""))
            pyd = driver.build_pyd(module_compile, work, fingerprint="genfuzz%d" % round_index)
            compiled = loader.load_compiled_module(pyd, module_compile.init_symbol)
            namespace = {}
            exec(compile(source, str(path), "exec"), namespace)
            for n in (0, 1, 4, 7):
                # 1) 完整产出
                for index in range(3):
                    name = "gen%d" % index
                    got = list(getattr(compiled, name)(n))
                    want = list(namespace[name](n))
                    if got != want:
                        mismatches.append((round_index, name, n, got, want))
                # 2) 聚合函数（验���循环里的产出）
                if compiled.drive(n) != namespace["drive"](n):
                    mismatches.append((round_index, "drive", n))
                # 3) StopIteration.value
                for index in range(3):
                    name = "gen%d" % index
                    gen = getattr(compiled, name)(n)
                    while True:
                        try:
                            next(gen)
                        except StopIteration as exc:
                            got_value = exc.value
                            break
                    src_gen = namespace[name](n)
                    while True:
                        try:
                            next(src_gen)
                        except StopIteration as exc:
                            want_value = exc.value
                            break
                    if got_value != want_value:
                        mismatches.append((round_index, name, n, "value", got_value, want_value))
                # 4) close() 语义（finally 是否执行）
                for index in range(3):
                    name = "gen%d" % index
                    for close_after in (1, 2):
                        gen = getattr(compiled, name)(n)
                        compiled.LOG.clear()
                        seen = []
                        for _ in range(close_after):
                            try:
                                seen.append(next(gen))
                            except StopIteration:
                                break
                        gen.close()
                        got_log = list(compiled.LOG)
                        src_gen = namespace[name](n)
                        namespace["LOG"].clear()
                        src_seen = []
                        for _ in range(close_after):
                            try:
                                src_seen.append(next(src_gen))
                            except StopIteration:
                                break
                        src_gen.close()
                        want_log = list(namespace["LOG"])
                        if seen != src_seen or got_log != want_log:
                            mismatches.append((round_index, name, n, "close",
                                               (seen, got_log), (src_seen, want_log)))
        self.assertEqual(mismatches, [], "随机生成器与解释器不一致（前 3 项）：%r" % (mismatches[:3],))


if __name__ == "__main__":
    unittest.main()
