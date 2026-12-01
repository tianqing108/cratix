"""作用域规则的差分测试（#430）。

这些规则**很容易"看起来对、其实不对"** ✅：

- 类体里的推导式**能看到类名**（可迭代对象在类作用域求值）✅；
- 但推导式**内部**看不到类作用域 ✅（`[base * i for i in range(2)]` 在 Python 里是 `NameError` ✅）；
- 循环变量**晚绑定** ✅（`lambda: index` 三个都返回 2 ✅）；
- `nonlocal` 写回外层 ✅、嵌套里的 `global` ✅；
- **可变默认值共享** ✅（`bucket=[]` 跨调用累积 ✅）；
- 默认值**在 def 处只求值一次** ✅（`value=len(counter)` 保持 0 ✅）；
- 推导式里的海象运算符**泄漏到外层作用域** ✅（`match` 在推导式之后仍可读 ✅）。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class Body:\\n    values = [1, 2, 3]\\n    doubled = [v * 2 for v in values]\\n    mapping = {v: v * v for v in values}\\n    unique = {v % 2 for v in values}\\n\\n    def method(self):\\n        return sum(self.doubled)\\n\\n\\ndef op_class_body_comprehension():\\n    return [Body.doubled, Body.mapping, sorted(Body.unique), Body().method()]\\n\\n\\ndef op_class_scope_name_error():\\n    class Inner:\\n        base = 10\\n        scaled = [base * item for item in range(2)]\\n\\n    try:\\n        return ['ok', Inner.scaled]\\n    except NameError as exc:\\n        return ['exc', type(exc).__name__, str(exc)]\\n\\n\\ndef op_late_binding_closures():\\n    funcs = []\\n    for index in range(3):\\n        funcs.append(lambda: index)\\n    return [fn() for fn in funcs]\\n\\n\\ndef op_nonlocal_counter():\\n    total = 0\\n\\n    def bump():\\n        nonlocal total\\n        total += 1\\n        return total\\n\\n    bump()\\n    bump()\\n    return total\\n\\n\\ndef op_global_in_nested():\\n    global CRATIX_SCOPE_PROBE\\n\\n    def bump():\\n        global CRATIX_SCOPE_PROBE\\n        CRATIX_SCOPE_PROBE = 'set'\\n\\n    bump()\\n    return CRATIX_SCOPE_PROBE\\n\\n\\ndef op_mutable_default_shared():\\n    def collect(item, bucket=[]):\\n        bucket.append(item)\\n        return bucket\\n\\n    collect(1)\\n    return collect(2)\\n\\n\\ndef op_default_evaluated_once():\\n    counter = []\\n\\n    def build(value=len(counter)):\\n        return value\\n\\n    counter.append(1)\\n    return [build(), build()]\\n\\n\\ndef op_walrus_scope_leak():\\n    values = [match for item in range(3) if (match := item * 2) > 0]\\n    return [values, match]\\n\"\nFUNCS = [\"op_class_body_comprehension\",\"op_class_scope_name_error\",\"op_late_binding_closures\",\"op_nonlocal_counter\",\"op_global_in_nested\",\"op_mutable_default_shared\",\"op_default_evaluated_once\",\"op_walrus_scope_leak\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_scope_\"))\nsrc_path = tmp / \"scope_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"scope_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"scope_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ScopeSemanticsTest(unittest.TestCase):

    def test_scope_rules_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_scoperun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 8, "用例太少")


if __name__ == "__main__":
    unittest.main()
