"""自定义元类的差分测试（#441）。

**为什么要测** ✅：`class X(metaclass=M)` 是 AOT 最容易"看着能建、其实行为不对"的地方之一 ✅ ——
`__prepare__` / `__new__` / `__init__` / `__call__` 四个钩子 ✅、子类继承 ✅、`isinstance` 关系 ✅，
任何一处不对都会让用户的类库悄悄变形 ✅。

补充背景 ✅：标准库 `typing` 的 AOT 版本在**载入时**会崩（`_ProtocolMeta.__new__` ✅）✅ ——
但**真实构建里标准库走 `.pyc`** ✅（载荷里 558 个标准库条目都是 pyc ✅），所以不影响用户 ✅；
这里测的是**用户自己写的**元类 ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"LOG = []\\n\\n\\nclass Meta(type):\\n    @classmethod\\n    def __prepare__(mcls, name, bases):\\n        return {'prepared': True}\\n\\n    def __new__(mcls, name, bases, ns):\\n        LOG.append('new:' + name + ':' + str(ns.get('prepared')))\\n        return super().__new__(mcls, name, bases, dict(ns))\\n\\n    def __init__(cls, name, bases, ns):\\n        super().__init__(name, bases, dict(ns))\\n        LOG.append('init:' + name)\\n\\n    def __call__(cls, *args, **kwargs):\\n        LOG.append('call:' + cls.__name__)\\n        return super().__call__(*args, **kwargs)\\n\\n\\nclass WithMeta(metaclass=Meta):\\n    marker = 'ok'\\n\\n    def __init__(self, value=1):\\n        self.value = value\\n\\n\\ndef op_metaclass_hooks():\\n    item = WithMeta(5)\\n    return [type(WithMeta).__name__, WithMeta.marker, item.value, list(LOG)]\\n\\n\\ndef op_metaclass_subclass():\\n    class Child(WithMeta):\\n        extra = 2\\n\\n    item = Child(7)\\n    return [item.marker, item.extra, item.value, type(Child).__name__]\\n\\n\\ndef op_metaclass_isinstance():\\n    item = WithMeta(3)\\n    return [isinstance(item, WithMeta), issubclass(type(item), Meta), isinstance(WithMeta, type)]\\n\"\nFUNCS = [\"op_metaclass_hooks\",\"op_metaclass_subclass\",\"op_metaclass_isinstance\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_meta_\"))\nsrc_path = tmp / \"meta_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"meta_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"meta_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class MetaclassSemanticsTest(unittest.TestCase):

    def test_metaclass_hooks_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_metarun_") as tmp:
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
            self.assertEqual(data.get("fallback") or [], [], "出现回退：" + repr(data.get("fallback")))
            self.assertGreaterEqual(data["checked"], 3, "用例太少")


if __name__ == "__main__":
    unittest.main()
