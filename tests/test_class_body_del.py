"""类体里的 `del`（#442）：多个名字不能生成重复声明 ✅。

**这条曾经真的红过** ✅：`del a` 与 `del b, c` 在同一个类体里 ✅，
生成的 C 把 `PyObject *cratix_dk` 声明在**循环外** ✅ -> 同名变量重复声明 ✅ ->
`error C2374: cratix_dk 重定义` ✅（实测：连标准库 `dataclasses` 都编不过 ✅）。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class Cleaned:\\n    first = 1\\n    second = 2\\n    third = 3\\n    del first\\n    del second, third\\n\\n    kept = 'yes'\\n\\n\\nclass Partial:\\n    kept = 1\\n    dropped = 2\\n    del dropped\\n\\n    def method(self):\\n        return 'm'\\n\\n\\ndef op_class_dels():\\n    names = sorted(name for name in vars(Cleaned) if not name.startswith('__'))\\n    return [names, Cleaned.kept, hasattr(Cleaned, 'first')]\\n\\n\\ndef op_class_del_single():\\n    names = sorted(name for name in vars(Partial) if not name.startswith('__'))\\n    return [names, Partial.kept, Partial().method()]\\n\"\nFUNCS = [\"op_class_dels\",\"op_class_del_single\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_dels_\"))\nsrc_path = tmp / \"dels_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"dels_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"dels_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ClassBodyDelTest(unittest.TestCase):

    def test_multiple_dels_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_delsrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 2, "用例太少")


if __name__ == "__main__":
    unittest.main()
