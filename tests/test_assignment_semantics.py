"""赋值形态的差分测试（#433 / #434 / #435）。

这三轮各抓到一个 P0 ✅：

1. `**=` 生成 `PyNumber_InPlacePower(a, b)` —— 这个 API 是**三参**（base, exp, mod）✅，C 编译直接失败 ✅；
2. 链式赋值 `left = right = 7`：`emit_assign` **接管** value 的所有权并置 NULL ✅，
   循环赋第二个目标时拿到 NULL ✅ -> 访问违例 ✅；
3. 复合赋值读**整数优化变量**的对象槽（那个槽是 NULL ✅）✅ —— 已先物化再算 ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_chain_basic():\\n    left = right = 7\\n    return [left, right, left + right]\\n\\n\\ndef op_chain_three():\\n    first = second = third = 'x'\\n    return [first, second, third]\\n\\n\\ndef op_chain_then_aug():\\n    left = right = 7\\n    left += right\\n    left *= 2\\n    return [left, right]\\n\\n\\ndef op_inplace_ops():\\n    value = 7\\n    value *= 2\\n    value //= 3\\n    value -= 1\\n    value **= 2\\n    value %= 5\\n    value <<= 1\\n    value |= 1\\n    return value\\n\\n\\ndef op_aug_on_attr_and_item():\\n    class Holder:\\n        def __init__(self):\\n            self.count = 1\\n\\n    holder = Holder()\\n    holder.count **= 3\\n    data = {'k': 2}\\n    data['k'] **= 2\\n    return [holder.count, data]\\n\\n\\ndef op_annotated_and_walrus():\\n    value: int = 5\\n    value += 2\\n    if (value := value * 2) > 0:\\n        return value\\n    return -1\\n\\n\\ndef op_del_local():\\n    value = 5\\n    del value\\n    try:\\n        return value\\n    except UnboundLocalError as exc:\\n        return ['exc', type(exc).__name__]\\n\\n\\ndef op_loop_counters():\\n    total = 0\\n    for index in range(3):\\n        index += 10\\n        total += index\\n    factor = 1\\n    while factor < 20:\\n        factor *= 3\\n    return [total, factor]\\n\"\nFUNCS = [\"op_chain_basic\",\"op_chain_three\",\"op_chain_then_aug\",\"op_inplace_ops\",\"op_aug_on_attr_and_item\",\"op_annotated_and_walrus\",\"op_del_local\",\"op_loop_counters\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_assign_\"))\nsrc_path = tmp / \"assign_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"assign_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"assign_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class AssignmentSemanticsTest(unittest.TestCase):

    def test_assignment_shapes_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_assignrun_") as tmp:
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
