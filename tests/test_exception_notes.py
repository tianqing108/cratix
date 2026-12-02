"""AOT 异常位置提示（`cratix AOT: 模块:函数`）的回归测试（#205 / #312）。

AOT 函数的栈帧**不在** traceback 里 ✅ —— 这是 `docs/limitations.md` 写明的限制 ✅。
弥补手段是：异常**未被捕获**地穿过编译函数时 ✅，给异常 `add_note("cratix AOT: 模块:函数")` ✅，
于是用户能看到一条**从内到外的调用链** ✅（虽然不是真 traceback ✅）。

这份测试钉住三条口径 ✅：

1. **正常路径零开销** ✅ —— 没有异常就没有 note ✅；
2. **note 是"异常离开某一帧时"加的** ✅ —— 所以即使调用方随后 `try/except` 吃掉 ✅，那条 note 也已经在异常上了 ✅
   （旧文案"已捕获的异常不加"**说错了** ✅ —— 这轮改正 ✅，测试也跟着钉住真实语义 ✅）；
3. **未捕获的异常按内->外顺序带 note** ✅ —— 源码侧没有这个 note ✅（差异是**有意**的 ✅）。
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

SOURCE = "def boom(value):\n    return 1 / value\n\n\ndef ok():\n    return boom(2)\n\n\ndef caught():\n    try:\n        return boom(0)\n    except ZeroDivisionError as exc:\n        return [type(exc).__name__, list(getattr(exc, '__notes__', []))]\n\n\ndef uncaught():\n    return boom(0)\n"

CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = json.loads(sys.argv[3])\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_notes_'))\nsrc_path = tmp / 'notes_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'notes_mod')\nif not mc.module_ok:\n    print(json.dumps({'ok': False, 'reason': mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {'__name__': 'notes_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\nout = {}\nout['ok_value'] = aot.ok() == ns['ok']()\nout['caught_aot'] = aot.caught()\nout['caught_src'] = ns['caught']()\ntry:\n    aot.uncaught()\n    out['aot_notes'] = ['<no exception>']\nexcept ZeroDivisionError as exc:\n    out['aot_notes'] = list(getattr(exc, '__notes__', []))\ntry:\n    ns['uncaught']()\n    out['src_notes'] = ['<no exception>']\nexcept ZeroDivisionError as exc:\n    out['src_notes'] = list(getattr(exc, '__notes__', []))\nprint(json.dumps({'ok': True, 'data': out}, ensure_ascii=False))"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ExceptionNotesTest(unittest.TestCase):

    def test_notes(self):
        with tempfile.TemporaryDirectory(prefix="cratix_notesrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC), json.dumps(SOURCE)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2500:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            d = data["data"]
            # 1) 正常路径
            self.assertTrue(d["ok_value"], "正常路径结果应与源码一致")
            # 2) 被调用方 try/except 吃掉的异常：note 已经在异常上了（离开 boom 时加的）
            self.assertEqual(d["caught_src"], ["ZeroDivisionError", []], "源码侧不该有 note")
            self.assertEqual(
                d["caught_aot"],
                ["ZeroDivisionError", ["cratix AOT: notes_mod:boom"]],
                "已捕获的异常也带着离开那一帧的 note：" + repr(d["caught_aot"]),
            )
            # 3) 未捕获：AOT 带内->外两条 note，源码没有
            self.assertEqual(d["src_notes"], [], "源码侧不该有 note")
            self.assertEqual(
                d["aot_notes"],
                ["cratix AOT: notes_mod:boom", "cratix AOT: notes_mod:uncaught"],
                "未捕获异常应带内->外的 AOT 位置提示：" + repr(d["aot_notes"]),
            )


if __name__ == "__main__":
    unittest.main()
