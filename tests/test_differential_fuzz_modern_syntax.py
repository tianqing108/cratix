"""现代语法（3.10–3.13）差分模糊测试（#416）。

覆盖：海象运算符（含推导式里）、f-string 嵌套/对齐/转换、位置-only 参数、
`except*` + `ExceptionGroup`、`@dataclass(slots=True, frozen=True, kw_only=True)`、
`match` 类模式 + guard、PEP 604 联合类型与内建泛型注解、缺参数的错误文案。

**已知差**：缺**多个**参数时 CPython 会列全（`missing 2 required positional arguments:
'a' and 'b'`），我们只报第一个；单参数缺失已对齐（见 #415）。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"import sys\\n\\n\\ndef op_walrus():\\n    values = [1, 2, 3, 4]\\n    found = []\\n    while (item := values.pop(0)) < 3:\\n        found.append(item)\\n    return [found, item, values, [y for x in (1, 2, 3) if (y := x * 2) > 2]]\\n\\n\\ndef op_fstring_nested():\\n    width = 6\\n    name = \\\"ok\\\"\\n    return [f\\\"{name:>{width}}\\\", f\\\"{f'{name}'}\\\", f\\\"{name!r}\\\", f\\\"{'a' + 'b'}\\\"]\\n\\n\\ndef only_positional(a, /, b, *, c=3):\\n    return a + b + c\\n\\n\\ndef op_call_shapes():\\n    return [only_positional(1, 2), only_positional(1, 2, c=4)]\\n\\n\\ndef op_missing_single_argument():\\n    try:\\n        only_positional(1)\\n    except TypeError as exc:\\n        return [type(exc).__name__, str(exc)]\\n    return [\\\"no-error\\\"]\\n\\n\\ndef op_except_star():\\n    log = []\\n    try:\\n        raise ExceptionGroup(\\\"two\\\", [ValueError(\\\"v\\\"), TypeError(\\\"t\\\")])\\n    except* ValueError as group:\\n        log.append(\\\"value:\\\" + str(len(group.exceptions)))\\n    except* TypeError as group:\\n        log.append(\\\"type:\\\" + str(len(group.exceptions)))\\n    return log\\n\\n\\ndef op_dataclass_options():\\n    from dataclasses import dataclass\\n\\n    @dataclass(slots=True, frozen=True, kw_only=True)\\n    class Point:\\n        x: int\\n        y: int = 0\\n\\n    point = Point(x=1, y=2)\\n    caught = \\\"none\\\"\\n    try:\\n        point.x = 5\\n    except Exception as exc:\\n        caught = type(exc).__name__\\n    return [point.x, point.y, caught, repr(point)]\\n\\n\\ndef op_match_class_and_guard():\\n    class Event:\\n        __match_args__ = (\\\"kind\\\", \\\"value\\\")\\n\\n        def __init__(self, kind, value):\\n            self.kind = kind\\n            self.value = value\\n\\n    results = []\\n    for event in (Event(\\\"click\\\", 3), Event(\\\"key\\\", 0), Event(\\\"move\\\", 7)):\\n        match event:\\n            case Event(\\\"click\\\", value) if value > 0:\\n                results.append(\\\"click:\\\" + str(value))\\n            case Event(kind, 0):\\n                results.append(\\\"zero:\\\" + kind)\\n            case Event(kind, value):\\n                results.append(kind + \\\":\\\" + str(value))\\n    return results\\n\\n\\ndef op_union_and_generics():\\n    def describe(value: int | str) -> str:\\n        return \\\"int\\\" if isinstance(value, int) else \\\"str\\\"\\n\\n    items: list[int] = [1, 2]\\n    return [describe(1), describe(\\\"a\\\"), describe(items[0]), sum(items)]\\n\"\nFUNCS = [\"op_walrus\",\"op_fstring_nested\",\"op_call_shapes\",\"op_missing_single_argument\",\"op_except_star\",\"op_dataclass_options\",\"op_match_class_and_guard\",\"op_union_and_generics\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_modern_\"))\nsrc_path = tmp / \"modern_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"modern_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"modern_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ModernSyntaxFuzzTest(unittest.TestCase):

    def test_modern_syntax_matches_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_modernrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 8, "用例太少")


if __name__ == "__main__":
    unittest.main()
