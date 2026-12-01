"""类与 `with` 的语义差分（#444）。

覆盖 ✅：多继承 MRO 与 `super()` 链 ✅、`__slots__`（含拒绝新属性 ✅）、描述符 `__set_name__` / `__get__` ✅、
`with` 多管理器与 `as` ✅、`with` 内异常 ✅、`raise ... from` 的 `__cause__` ✅、property + setter ✅、
类体里的 `for` 与派生量 ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class Base:\\n    def name(self):\\n        return 'base'\\n\\n    def shared(self):\\n        return 'base-shared'\\n\\n\\nclass Mixin:\\n    def extra(self):\\n        return 'mixin'\\n\\n    def shared(self):\\n        return 'mixin-shared'\\n\\n\\nclass Combined(Mixin, Base):\\n    def name(self):\\n        return 'combined->' + super().name()\\n\\n    def shared(self):\\n        return 'combined->' + super().shared()\\n\\n\\ndef op_mro_super():\\n    item = Combined()\\n    return [item.name(), item.shared(), item.extra(), [cls.__name__ for cls in Combined.__mro__]]\\n\\n\\nclass Slotted:\\n    __slots__ = ('value',)\\n\\n    def __init__(self, value):\\n        self.value = value\\n\\n\\ndef op_slots():\\n    item = Slotted(3)\\n    try:\\n        item.other = 1\\n    except AttributeError as exc:\\n        message = type(exc).__name__\\n    else:\\n        message = 'no-error'\\n    return [item.value, message, hasattr(item, '__dict__')]\\n\\n\\nclass Descriptor:\\n    def __set_name__(self, owner, name):\\n        self.public = name.upper()\\n\\n    def __get__(self, instance, owner=None):\\n        return 'got:' + self.public\\n\\n\\nclass WithDescriptor:\\n    field = Descriptor()\\n\\n\\ndef op_descriptor():\\n    return [WithDescriptor().field, WithDescriptor.field]\\n\\n\\nclass Managed:\\n    def __init__(self, name):\\n        self.name = name\\n\\n    def __enter__(self):\\n        return self.name\\n\\n    def __exit__(self, exc_type, exc, tb):\\n        return False\\n\\n\\ndef op_with_multiple():\\n    with Managed('a') as first, Managed('b') as second:\\n        inside = first + second\\n    return [first, second, inside]\\n\\n\\ndef op_with_exception():\\n    seen = []\\n    with Managed('x') as value:\\n        seen.append(value)\\n        try:\\n            raise ValueError('boom')\\n        except ValueError as exc:\\n            seen.append(str(exc))\\n    return seen\\n\\n\\ndef op_raise_from():\\n    try:\\n        try:\\n            raise ValueError('inner')\\n        except ValueError as exc:\\n            raise RuntimeError('outer') from exc\\n    except RuntimeError as exc:\\n        cause = exc.__cause__\\n        return [type(exc).__name__, str(exc), type(cause).__name__, str(cause)]\\n\\n\\ndef op_property_setter():\\n    class WithProperty:\\n        def __init__(self):\\n            self._value = 0\\n\\n        @property\\n        def value(self):\\n            return self._value\\n\\n        @value.setter\\n        def value(self, new):\\n            self._value = new * 2\\n\\n    item = WithProperty()\\n    item.value = 5\\n    return [item.value, item._value]\\n\\n\\ndef op_class_body_control():\\n    class Built:\\n        values = []\\n        for index in range(3):\\n            values.append(index * 2)\\n        total = sum(values)\\n\\n    return [Built.values, Built.total]\\n\"\nFUNCS = [\"op_mro_super\",\"op_slots\",\"op_descriptor\",\"op_with_multiple\",\"op_with_exception\",\"op_raise_from\",\"op_property_setter\",\"op_class_body_control\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_cls_\"))\nsrc_path = tmp / \"cls_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"cls_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"cls_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": sorted(mc.fallback_names)}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ClassAndWithSemanticsTest(unittest.TestCase):

    def test_class_and_with_shapes(self):
        with tempfile.TemporaryDirectory(prefix="cratix_clsrun_") as tmp:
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
