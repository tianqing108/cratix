"""`while` 循环的差分测试（#431）。

**这条真的崩过** ✅：`while count < 2: count += 1` 的 AOT 版本**访问违例**（0xC0000005 ✅），
而 `while items:`（对象判定 ✅）正常 ✅ —— 触发器是**循环体内对整数优化变量的赋值** ✅。

临时处置 ✅：整数优化在 while 循环体内**一律不启用** ✅（语义不变 ✅，少一点优化 ✅）。
这里锁定 7 种形态 ✅：普通 ✅、`else` ✅、`else` + append ✅、`break` 跳过 `else` ✅、
`continue` ✅、对象判定 ✅、嵌套 while ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_while_plain():\\n    count = 0\\n    while count < 2:\\n        count += 1\\n    return count\\n\\n\\ndef op_while_else():\\n    count = 0\\n    while count < 2:\\n        count += 1\\n    else:\\n        count += 10\\n    return count\\n\\n\\ndef op_while_else_append():\\n    log = []\\n    count = 0\\n    while count < 2:\\n        count += 1\\n        log.append(count)\\n    else:\\n        log.append('else')\\n    return log\\n\\n\\ndef op_while_break_else():\\n    log = []\\n    count = 0\\n    while count < 5:\\n        count += 1\\n        if count == 2:\\n            break\\n    else:\\n        log.append('else')\\n    return [count, log]\\n\\n\\ndef op_while_continue():\\n    seen = []\\n    count = 0\\n    while count < 4:\\n        count += 1\\n        if count % 2 == 0:\\n            continue\\n        seen.append(count)\\n    return seen\\n\\n\\ndef op_while_on_object():\\n    items = [1, 2, 3]\\n    out = []\\n    while items:\\n        out.append(items.pop())\\n    return out\\n\\n\\ndef op_while_nested():\\n    total = 0\\n    outer = 0\\n    while outer < 3:\\n        outer += 1\\n        inner = 0\\n        while inner < 2:\\n            inner += 1\\n            total += outer * inner\\n    return total\\n\"\nFUNCS = [\"op_while_plain\",\"op_while_else\",\"op_while_else_append\",\"op_while_break_else\",\"op_while_continue\",\"op_while_on_object\",\"op_while_nested\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_while_\"))\nsrc_path = tmp / \"while_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"while_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"while_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class WhileLoopSemanticsTest(unittest.TestCase):

    def test_while_shapes_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_whilerun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            # **崩溃会表现为非 0 退出码** ✅（Windows 上是 0xC0000005 ✅）
            self.assertEqual(proc.returncode, 0, blob[-2000:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            self.assertEqual(data.get("fallback") or [], [], "出现回退：" + repr(data.get("fallback")))
            self.assertGreaterEqual(data["checked"], 7, "用例太少")


if __name__ == "__main__":
    unittest.main()
