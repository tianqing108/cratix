"""标准库类机制（dataclass / enum / NamedTuple / total_ordering / property）的差分模糊测试。

这些是真实代码里最常见的"类配方"，走的是装饰器 + 元类 + 属性协议的组合路径。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"import enum\\nimport functools\\nfrom dataclasses import dataclass, field, replace\\nfrom typing import NamedTuple\\n\\n\\n@dataclass\\nclass Item:\\n    name: str\\n    qty: int = 1\\n    tags: list = field(default_factory=list)\\n\\n    def total(self):\\n        return self.qty * len(self.name)\\n\\n\\n@dataclass(frozen=True, order=True)\\nclass Point:\\n    x: int\\n    y: int\\n\\n\\nclass Color(enum.Enum):\\n    RED = 1\\n    GREEN = 2\\n\\n    def label(self):\\n        return self.name.lower()\\n\\n\\nclass Flags(enum.IntFlag):\\n    A = 1\\n    B = 2\\n    C = 4\\n\\n\\n@functools.total_ordering\\nclass Version:\\n    def __init__(self, value):\\n        self.value = value\\n\\n    def __eq__(self, other):\\n        return self.value == other.value\\n\\n    def __lt__(self, other):\\n        return self.value < other.value\\n\\n\\nclass Box:\\n    def __init__(self, value):\\n        self._value = value\\n\\n    @property\\n    def value(self):\\n        return self._value\\n\\n    @value.setter\\n    def value(self, value):\\n        self._value = value * 2\\n\\n\\nclass Pair(NamedTuple):\\n    left: int\\n    right: int\\n\\n    def total(self):\\n        return self.left + self.right\\n\\n\\ndef op_dataclass_defaults():\\n    first = Item(\\\"ab\\\")\\n    second = Item(\\\"abc\\\", 3, [\\\"x\\\"])\\n    return [first.name, first.qty, first.tags, second.total(), first.total()]\\n\\n\\ndef op_dataclass_replace():\\n    first = Item(\\\"ab\\\", 2, [\\\"t\\\"])\\n    changed = replace(first, qty=5)\\n    return [changed.qty, changed.name, first.qty, changed is first]\\n\\n\\ndef op_dataclass_order():\\n    values = [Point(2, 1), Point(1, 5), Point(1, 2)]\\n    ordered = sorted(values)\\n    return [(p.x, p.y) for p in ordered] + [values[0] > values[1], values[1] < values[2], values[1] <= Point(1, 5)]\\n\\n\\ndef op_dataclass_frozen():\\n    point = Point(1, 2)\\n    try:\\n        point.x = 9\\n        return \\\"mutated\\\"\\n    except Exception as exc:\\n        return [type(exc).__name__, point.x]\\n\\n\\ndef op_enum_basics():\\n    return [Color.RED.name, Color.RED.value, Color(2).label(), Color.GREEN.label(), list(Color)]\\n\\n\\ndef op_enum_lookup_error():\\n    try:\\n        Color(5)\\n        return \\\"ok\\\"\\n    except Exception as exc:\\n        return type(exc).__name__\\n\\n\\ndef op_intflag_ops():\\n    both = Flags.A | Flags.B\\n    return [int(both), bool(both & Flags.B), bool(both & Flags.C), (both | Flags.C).value, both.name]\\n\\n\\ndef op_total_ordering():\\n    first = Version(1)\\n    second = Version(2)\\n    return [first < second, first <= second, first > second, first >= second, first == Version(1), sorted([second, first])[0].value]\\n\\n\\ndef op_property_setter():\\n    box = Box(3)\\n    before = box.value\\n    box.value = 4\\n    return [before, box.value, box._value]\\n\\n\\ndef op_namedtuple():\\n    pair = Pair(1, 4)\\n    left, right = pair\\n    return [pair.left, pair.right, pair.total(), list(pair), left + right, pair._asdict()[\\\"left\\\"]]\\n\\n\\ndef op_asdict_fields():\\n    from dataclasses import asdict, fields, is_dataclass\\n\\n    item = Item(\\\"ab\\\", 2, [\\\"t\\\"])\\n    return [asdict(item), [f.name for f in fields(item)], is_dataclass(item), is_dataclass(Item)]\\n\\n\\n@dataclass\\nclass Range:\\n    start: int\\n    stop: int\\n    length: int = -1\\n\\n    def __post_init__(self):\\n        if self.length < 0:\\n            self.length = abs(self.stop - self.start)\\n\\n\\n@dataclass\\nclass Base1:\\n    kind: str = \\\"base\\\"\\n\\n\\n@dataclass\\nclass Derived(Base1):\\n    extra: int = 0\\n\\n    def describe(self):\\n        return self.kind + \\\":\\\" + str(self.extra)\\n\\n\\nclass Mode(enum.StrEnum):\\n    READ = \\\"read\\\"\\n    WRITE = enum.auto()\\n\\n\\nclass Counter:\\n    def __init__(self):\\n        self.calls = 0\\n\\n    @functools.cached_property\\n    def heavy(self):\\n        self.calls += 1\\n        return self.calls * 10\\n\\n    @functools.lru_cache(maxsize=8)\\n    def double(self, value):\\n        self.calls += 1\\n        return value * 2\\n\\n\\ndef op_post_init():\\n    auto = Range(3, 8)\\n    explicit = Range(0, 10, 4)\\n    return [auto.length, explicit.length, auto.start, explicit.stop]\\n\\n\\ndef op_dataclass_inheritance():\\n    base = Base1()\\n    derived = Derived(\\\"x\\\", 7)\\n    return [base.kind, derived.kind, derived.extra, derived.describe()]\\n\\n\\ndef op_strenum_auto():\\n    return [Mode.READ.value, Mode.WRITE.value, str(Mode.READ), Mode.READ == \\\"read\\\", list(Mode)]\\n\\n\\ndef op_cached_property():\\n    counter = Counter()\\n    first = counter.heavy\\n    second = counter.heavy\\n    return [first, second, counter.calls]\\n\\n\\ndef op_lru_cache_method():\\n    counter = Counter()\\n    return [counter.double(4), counter.double(4), counter.double(5), counter.calls]\\n\"\nFUNCS = [\"op_dataclass_defaults\", \"op_dataclass_replace\", \"op_dataclass_order\", \"op_dataclass_frozen\", \"op_enum_basics\", \"op_enum_lookup_error\", \"op_intflag_ops\", \"op_total_ordering\", \"op_property_setter\", \"op_namedtuple\", \"op_asdict_fields\", \"op_post_init\", \"op_dataclass_inheritance\", \"op_strenum_auto\", \"op_cached_property\", \"op_lru_cache_method\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_stdlibcls_\"))\nsrc_path = tmp / \"stdlibcls_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"stdlibcls_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"stdlibcls_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StdlibClassFuzzTest(unittest.TestCase):

    def test_stdlib_class_recipes_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_stdlibclsrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2000:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            self.assertGreaterEqual(data["checked"], 15, "用例太少")
            # **这些类配方都在支持范围内** -> 不许回退（回退就是悄悄降级）。
            # **`StrEnum` 的元类组合目前走源码回退**（语义正确，只是没加速）——
            # 其余类配方都必须 AOT ✅。
            self.assertLessEqual(set(data.get("fallback") or []), {"Mode"},
                             "标准库类配方出现非预期回退：" + repr(data.get("fallback")[:10]))


if __name__ == "__main__":
    unittest.main()
