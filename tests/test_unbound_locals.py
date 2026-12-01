"""未绑定局部的**判定精度**（#452）。

#451 给**每次局部读**都加了 NULL 检查（正确但慢 2.7%），#452 改成**数据流判定**：
只有「**可能未绑定**」的名字才查。这份测试盯的正是"判定不能判过头"✅ ——
下面每个形状都**必须**被判定为"可能未绑定"✅（否则会静默出错值 ✅ 或访问违例 ✅）：

| 形状 | 为什么危险 |
| --- | --- |
| `if flag: value = 1` 之后 `return value` | 分支可能不执行 |
| `for item in []:` 之后 `return item` | 循环体可能一次都不跑 |
| `try: value = 1` / `except: pass` 之后读 | 异常路径没赋值 |
| `while c < 0: value = ...` 之后读 | 循环体可能不执行 |
| `del value` 之后读 | 显式解绑 |
| `value = value` / `value += 1` | 读发生在赋值之前 |

同时也要确认**没有判过头**✅：形参 ✅、以及"确定先赋值"的局部走快路径 ✅（`op_param_ok` / `op_definitely_assigned` 正常返回 ✅）。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_conditional_assign(flag):\\n    if flag:\\n        value = 1\\n    return value\\n\\n\\ndef op_loop_target_empty():\\n    for item in []:\\n        pass\\n    return item\\n\\n\\ndef op_try_then_read():\\n    try:\\n        value = 1\\n    except ValueError:\\n        pass\\n    return value\\n\\n\\ndef op_while_body_assign():\\n    counter = 0\\n    while counter < 0:\\n        value = counter\\n        counter += 1\\n    return value\\n\\n\\ndef op_del_then_read():\\n    value = 1\\n    del value\\n    return value\\n\\n\\ndef op_self_assign():\\n    value = value\\n    return value\\n\\n\\ndef op_augassign_unbound():\\n    value += 1\\n    return value\\n\\n\\ndef op_param_ok(value):\\n    return value + 1\\n\\n\\ndef op_definitely_assigned():\\n    value = 2\\n    doubled = value * 2\\n    return doubled\\n\\n\\ndef op_with_target():\\n    class Manager:\\n        def __enter__(self):\\n            return 'bound'\\n\\n        def __exit__(self, *args):\\n            return False\\n\\n    with Manager() as handle:\\n        pass\\n    return handle\\n\"\nCASES = [[\"op_conditional_assign\",\"False\"],[\"op_loop_target_empty\",\"\"],[\"op_try_then_read\",\"\"],[\"op_while_body_assign\",\"\"],[\"op_del_then_read\",\"\"],[\"op_self_assign\",\"\"],[\"op_augassign_unbound\",\"\"],[\"op_param_ok\",\"41\"],[\"op_definitely_assigned\",\"\"],[\"op_with_target\",\"\"]]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_unb_\"))\nsrc_path = tmp / \"unb_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"unb_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"unb_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\ndef outcome(fn):\n    try:\n        return [\"ok\", repr(fn())]\n    except BaseException as exc:\n        return [\"exc\", type(exc).__name__]\n\nbad = []\nfor name, arg in CASES:\n    sf = ns[name]\n    af = getattr(aot, name)\n    expected = outcome(lambda f=sf, a=arg: f() if a == \"\" else f(eval(a, {\"__builtins__\": __builtins__})))\n    actual = outcome(lambda f=af, a=arg: f() if a == \"\" else f(eval(a, {\"__builtins__\": __builtins__})))\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(CASES), \"bad\": bad}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class UnboundLocalPrecisionTest(unittest.TestCase):

    def test_unbound_flow_shapes(self):
        with tempfile.TemporaryDirectory(prefix="cratix_unbrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 10, "用例太少")


if __name__ == "__main__":
    unittest.main()
