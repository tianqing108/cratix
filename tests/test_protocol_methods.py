"""协议方法（dunder）的差分测试（#445）。

为什么要测 ✅：CPython 的**特殊方法查找走类型**（不走实例 `__dict__` ✅）✅，
AOT 里这些调用点有的是**内联快路径** ✅（`len` / `in` / 迭代 / 比较 ✅）——
快路径一旦漏掉自定义 dunder ✅，语义就悄悄变了 ✅。

覆盖 ✅：`__iter__`/`__next__` ✅、`__contains__`/`__len__`/`__getitem__`（含负索引 ✅）✅、
`__lt__` 排序 ✅、`__eq__`/`__hash__`（字典键 ✅、集合去重 ✅）✅、`__bool__` ✅、`__call__`（含作 `key=` ✅）✅、
`reversed`（旧式 `__len__`+`__getitem__` 协议 ✅）✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class Counter:\\n    def __init__(self, limit):\\n        self.limit = limit\\n        self.current = 0\\n\\n    def __iter__(self):\\n        return self\\n\\n    def __next__(self):\\n        if self.current >= self.limit:\\n            raise StopIteration\\n        self.current += 1\\n        return self.current\\n\\n\\ndef op_iter_protocol():\\n    return list(Counter(3))\\n\\n\\nclass Container:\\n    def __init__(self, items):\\n        self.items = items\\n\\n    def __contains__(self, needle):\\n        return needle in self.items\\n\\n    def __len__(self):\\n        return len(self.items)\\n\\n    def __getitem__(self, index):\\n        return self.items[index]\\n\\n\\ndef op_container_protocol():\\n    box = Container(['a', 'b'])\\n    return ['a' in box, 'z' in box, len(box), box[1], box[-1]]\\n\\n\\nclass Ordered:\\n    def __init__(self, rank):\\n        self.rank = rank\\n\\n    def __lt__(self, other):\\n        return self.rank < other.rank\\n\\n    def __repr__(self):\\n        return 'O' + str(self.rank)\\n\\n\\ndef op_sorting_dunder():\\n    items = [Ordered(3), Ordered(1), Ordered(2)]\\n    items.sort()\\n    return [repr(item) for item in items]\\n\\n\\nclass Hashing:\\n    def __init__(self, key):\\n        self.key = key\\n\\n    def __eq__(self, other):\\n        return isinstance(other, Hashing) and self.key == other.key\\n\\n    def __hash__(self):\\n        return hash(self.key)\\n\\n\\ndef op_hash_eq():\\n    first, second = Hashing('k'), Hashing('k')\\n    mapping = {first: 1}\\n    return [first == second, hash(first) == hash(second), mapping[second], len({first, second})]\\n\\n\\nclass Truthy:\\n    def __init__(self, flag):\\n        self.flag = flag\\n\\n    def __bool__(self):\\n        return self.flag\\n\\n\\ndef op_bool_dunder():\\n    yes, no = Truthy(True), Truthy(False)\\n    return [bool(yes), bool(no), 'truthy' if yes else 'falsy', 'truthy' if no else 'falsy']\\n\\n\\nclass Callable:\\n    def __init__(self, base):\\n        self.base = base\\n\\n    def __call__(self, add):\\n        return self.base + add\\n\\n\\ndef op_call_dunder():\\n    fn = Callable(10)\\n    return [fn(5), callable(fn), sorted([3, 1, 2], key=fn)]\\n\\n\\nclass Reversible:\\n    def __init__(self, items):\\n        self.items = items\\n\\n    def __len__(self):\\n        return len(self.items)\\n\\n    def __getitem__(self, index):\\n        return self.items[index]\\n\\n\\ndef op_reversed_protocol():\\n    return list(reversed(Reversible([1, 2, 3])))\\n\"\nFUNCS = [\"op_iter_protocol\",\"op_container_protocol\",\"op_sorting_dunder\",\"op_hash_eq\",\"op_bool_dunder\",\"op_call_dunder\",\"op_reversed_protocol\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_proto_\"))\nsrc_path = tmp / \"proto_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"proto_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"proto_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": sorted(mc.fallback_names)}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ProtocolMethodsTest(unittest.TestCase):

    def test_dunder_protocols(self):
        with tempfile.TemporaryDirectory(prefix="cratix_protorun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 7, "用例太少")


if __name__ == "__main__":
    unittest.main()
