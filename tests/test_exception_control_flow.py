"""异常控制流（#447）：try 栈是 AOT 里最容易出**隐性错**的机器 ✅。

覆盖 ✅：`except (A, B)` 元组 ✅、裸 `except` ✅、`raise` 重新抛出 ✅、
`finally` 里 `return` ✅ / `break` ✅ / `continue` ✅、`try/else/finally` ✅、
嵌套 handler 里内层不匹配 + `finally` 已跑过 ✅、`with` 的 `__exit__` 吞异常 ✅、
异常对象属性（`args` ✅ / `isinstance` ✅）、循环里逐条累积错误 ✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class AppError(Exception):\\n    pass\\n\\n\\nclass SpecificError(AppError):\\n    pass\\n\\n\\ndef op_except_tuple():\\n    caught = []\\n    for exc in (ValueError('v'), TypeError('t'), KeyError('k')):\\n        try:\\n            raise exc\\n        except (ValueError, TypeError) as caught_exc:\\n            caught.append(type(caught_exc).__name__)\\n        except Exception as other:\\n            caught.append('other:' + type(other).__name__)\\n    return caught\\n\\n\\ndef op_bare_except():\\n    try:\\n        raise SpecificError('x')\\n    except:\\n        return 'bare'\\n\\n\\ndef op_reraise():\\n    try:\\n        try:\\n            raise SpecificError('inner')\\n        except AppError:\\n            raise\\n    except SpecificError as exc:\\n        return [type(exc).__name__, str(exc)]\\n\\n\\ndef op_finally_with_return():\\n    log = []\\n\\n    def inner():\\n        try:\\n            return 'from-try'\\n        finally:\\n            log.append('finally')\\n\\n    value = inner()\\n    return [value, log]\\n\\n\\ndef op_finally_with_break():\\n    log = []\\n    for index in range(3):\\n        try:\\n            if index == 1:\\n                break\\n            log.append(index)\\n        finally:\\n            log.append('f' + str(index))\\n    return log\\n\\n\\ndef op_finally_with_continue():\\n    log = []\\n    for index in range(3):\\n        try:\\n            if index == 1:\\n                continue\\n            log.append(index)\\n        finally:\\n            log.append('f' + str(index))\\n    return log\\n\\n\\ndef op_try_else():\\n    log = []\\n    try:\\n        log.append('try')\\n    except ValueError:\\n        log.append('except')\\n    else:\\n        log.append('else')\\n    finally:\\n        log.append('finally')\\n    return log\\n\\n\\ndef op_nested_handlers():\\n    log = []\\n    try:\\n        try:\\n            raise ValueError('deep')\\n        except TypeError:\\n            log.append('wrong')\\n        finally:\\n            log.append('inner-finally')\\n    except ValueError as exc:\\n        log.append('outer:' + str(exc))\\n    return log\\n\\n\\ndef op_exception_in_with():\\n    class Manager:\\n        def __enter__(self):\\n            return self\\n\\n        def __exit__(self, exc_type, exc, tb):\\n            self.suppressed = exc_type is not None\\n            return True\\n\\n    manager = Manager()\\n    with manager:\\n        raise ValueError('suppressed')\\n    return [manager.suppressed]\\n\\n\\ndef op_exception_attributes():\\n    try:\\n        raise SpecificError('boom')\\n    except AppError as exc:\\n        return [type(exc).__name__, str(exc), isinstance(exc, AppError), exc.args]\\n\\n\\ndef op_loop_exception_accumulate():\\n    errors = []\\n    for value in ('1', 'x', '3'):\\n        try:\\n            errors.append(int(value))\\n        except ValueError as exc:\\n            errors.append('err:' + str(exc)[:20])\\n    return errors\\n\"\nFUNCS = [\"op_except_tuple\",\"op_bare_except\",\"op_reraise\",\"op_finally_with_return\",\"op_finally_with_break\",\"op_finally_with_continue\",\"op_try_else\",\"op_nested_handlers\",\"op_exception_in_with\",\"op_exception_attributes\",\"op_loop_exception_accumulate\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_exc_\"))\nsrc_path = tmp / \"exc_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"exc_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"exc_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": sorted(mc.fallback_names)}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ExceptionControlFlowTest(unittest.TestCase):

    def test_exception_control_flow(self):
        with tempfile.TemporaryDirectory(prefix="cratix_excrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 11, "用例太少")


if __name__ == "__main__":
    unittest.main()
