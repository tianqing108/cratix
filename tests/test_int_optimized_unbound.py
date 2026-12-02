"""整数优化变量**未绑定**时的读（#454）。

背景 ✅：整数优化把值住在 C 变量里（`iv` 初值 0 ✅、`ib` 标记 ✅）。
名字**可能未绑定**时，读它会拿到 `0` ✅ 而不是抛 `UnboundLocalError` ✅ —— 静默错值 ✅。

#453 试过"把这类名字排除出整数优化" ✅ -> 引出一串访问违例 ✅（已回滚 ✅）；
现在**只补读路径** ✅：`ib` 为假时**先查对象槽是否为 NULL** ✅，是就抛 `UnboundLocalError` ✅。

覆盖 ✅：条件赋值后 `+=` ✅（真/假两支 ✅）、空循环变量 ✅、确定绑定（走快路径 ✅ 真/假两支 ✅）、自赋值 ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_int_conditional(flag):\\n    if flag:\\n        total = 1\\n    total += 1\\n    return total\\n\\n\\ndef op_int_loop_var():\\n    for item in []:\\n        count = item\\n    count += 1\\n    return count\\n\\n\\ndef op_int_bound(flag):\\n    total = 0\\n    if flag:\\n        total = 5\\n    total += 1\\n    return total\\n\\n\\ndef op_int_self_assign():\\n    count = count\\n    return count\\n\"\nCASES = [[\"op_int_conditional\",\"True\"],[\"op_int_conditional\",\"False\"],[\"op_int_loop_var\",\"\"],[\"op_int_bound\",\"True\"],[\"op_int_bound\",\"False\"],[\"op_int_self_assign\",\"\"]]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_int_\"))\nsrc_path = tmp / \"int_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"int_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"int_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\ndef outcome(fn, arg):\n    try:\n        return [\"ok\", repr(fn() if arg == \"\" else fn(arg == \"True\"))]\n    except BaseException as exc:\n        return [\"exc\", type(exc).__name__]\n\nbad = []\nfor name, arg in CASES:\n    expected = outcome(ns[name], arg)\n    actual = outcome(getattr(aot, name), arg)\n    if expected != actual:\n        bad.append({\"op\": name, \"arg\": arg, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(CASES), \"bad\": bad}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class IntOptimizedUnboundTest(unittest.TestCase):

    def test_int_optimized_unbound_reads(self):
        with tempfile.TemporaryDirectory(prefix="cratix_intrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 6, "用例太少")


if __name__ == "__main__":
    unittest.main()
