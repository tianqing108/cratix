"""异常与清理语义的差分模糊测试（try/else/finally / with / 异常链 / bare raise）。

这块最容易出"静默语义偏移"：finally 覆盖 return、__exit__ 吞掉异常、
`raise ... from` 的 __cause__、循环里的 break/continue 与 finally 的顺序。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"class Ctx:\\n    def __init__(self, log, name, suppress=False, boom=False):\\n        self.log = log\\n        self.name = name\\n        self.suppress = suppress\\n        self.boom = boom\\n\\n    def __enter__(self):\\n        self.log.append(\\\"enter:\\\" + self.name)\\n        return self.name\\n\\n    def __exit__(self, exc_type, exc, tb):\\n        self.log.append(\\\"exit:\\\" + self.name + \\\":\\\" + (exc_type.__name__ if exc_type else \\\"none\\\"))\\n        if self.boom:\\n            raise ValueError(\\\"boom:\\\" + self.name)\\n        return self.suppress\\n\\n\\nclass MyError(Exception):\\n    pass\\n\\n\\nclass SubError(MyError):\\n    def __init__(self, note):\\n        super().__init__(note)\\n        self.note = note\\n\\n\\ndef op_try_else_finally():\\n    log = []\\n    try:\\n        log.append(\\\"try\\\")\\n    except ValueError:\\n        log.append(\\\"except\\\")\\n    else:\\n        log.append(\\\"else\\\")\\n    finally:\\n        log.append(\\\"finally\\\")\\n    return log\\n\\n\\ndef op_except_chain():\\n    log = []\\n    for action in (\\\"ok\\\", \\\"value\\\", \\\"key\\\", \\\"other\\\"):\\n        try:\\n            if action == \\\"value\\\":\\n                raise ValueError(\\\"v\\\")\\n            if action == \\\"key\\\":\\n                raise KeyError(\\\"k\\\")\\n            if action == \\\"other\\\":\\n                raise RuntimeError(\\\"r\\\")\\n            log.append(\\\"ok\\\")\\n        except (KeyError, RuntimeError) as exc:\\n            log.append(\\\"multi:\\\" + type(exc).__name__)\\n        except ValueError as exc:\\n            log.append(\\\"value:\\\" + str(exc))\\n        finally:\\n            log.append(\\\"done:\\\" + action)\\n    return log\\n\\n\\ndef op_with_suppress():\\n    log = []\\n    with Ctx(log, \\\"a\\\", suppress=True):\\n        log.append(\\\"body\\\")\\n        raise ValueError(\\\"x\\\")\\n    log.append(\\\"after\\\")\\n    return log\\n\\n\\ndef op_with_propagate():\\n    log = []\\n    try:\\n        with Ctx(log, \\\"b\\\"):\\n            raise MyError(\\\"m\\\")\\n    except MyError as exc:\\n        log.append(\\\"caught:\\\" + str(exc))\\n    return log\\n\\n\\ndef op_exit_raises():\\n    log = []\\n    try:\\n        with Ctx(log, \\\"c\\\", boom=True):\\n            log.append(\\\"body\\\")\\n    except ValueError as exc:\\n        log.append(\\\"boom:\\\" + str(exc))\\n    return log\\n\\n\\ndef op_nested_with():\\n    log = []\\n    with Ctx(log, \\\"outer\\\"):\\n        with Ctx(log, \\\"inner\\\", suppress=True):\\n            log.append(\\\"inner-body\\\")\\n            raise KeyError(\\\"k\\\")\\n        log.append(\\\"after-inner\\\")\\n    return log\\n\\n\\ndef op_raise_from():\\n    try:\\n        try:\\n            raise ValueError(\\\"cause\\\")\\n        except ValueError as exc:\\n            raise RuntimeError(\\\"wrap\\\") from exc\\n    except RuntimeError as exc:\\n        return [type(exc).__name__, str(exc), type(exc.__cause__).__name__, str(exc.__cause__)]\\n\\n\\ndef op_raise_from_none():\\n    try:\\n        raise ValueError(\\\"c\\\")\\n    except ValueError:\\n        try:\\n            raise RuntimeError(\\\"clean\\\") from None\\n        except RuntimeError as exc:\\n            return [exc.__cause__, exc.__suppress_context__, type(exc.__context__).__name__]\\n\\n\\ndef op_bare_reraise():\\n    log = []\\n    try:\\n        try:\\n            raise SubError(\\\"s\\\")\\n        except MyError:\\n            log.append(\\\"inner\\\")\\n            raise\\n    except SubError as exc:\\n        log.append(\\\"caught:\\\" + exc.note)\\n    return log\\n\\n\\ndef op_finally_overrides_return():\\n    def inner():\\n        try:\\n            return \\\"try\\\"\\n        finally:\\n            return \\\"finally\\\"\\n\\n    return inner()\\n\\n\\ndef op_finally_swallows():\\n    log = []\\n\\n    def inner():\\n        try:\\n            raise ValueError(\\\"x\\\")\\n        finally:\\n            log.append(\\\"cleanup\\\")\\n\\n    try:\\n        inner()\\n    except ValueError:\\n        log.append(\\\"caught\\\")\\n    return log\\n\\n\\ndef op_loop_break_finally():\\n    log = []\\n    for index in range(4):\\n        try:\\n            if index == 1:\\n                continue\\n            if index == 3:\\n                break\\n            log.append(\\\"body:\\\" + str(index))\\n        finally:\\n            log.append(\\\"fin:\\\" + str(index))\\n    return log\\n\\n\\ndef op_exception_attrs():\\n    try:\\n        raise SubError(\\\"note\\\")\\n    except SubError as exc:\\n        return [type(exc).__name__, str(exc), exc.args[0], exc.note, isinstance(exc, MyError)]\\n\\n\\ndef op_assert_and_ok():\\n    log = []\\n    try:\\n        assert 1 == 2, \\\"never\\\"\\n    except AssertionError as exc:\\n        log.append(\\\"assert:\\\" + str(exc) or \\\"empty\\\")\\n    try:\\n        assert True\\n        log.append(\\\"pass\\\")\\n    except AssertionError:\\n        log.append(\\\"bad\\\")\\n    return log\\n\"\n\nFUNCS = [\"op_try_else_finally\",\"op_except_chain\",\"op_with_suppress\",\"op_with_propagate\",\"op_exit_raises\",\"op_nested_with\",\"op_raise_from\",\"op_bare_reraise\",\"op_finally_overrides_return\",\"op_finally_swallows\",\"op_loop_break_finally\",\"op_exception_attrs\",\"op_assert_and_ok\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_excfuzz_\"))\nsrc_path = tmp / \"excfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"excfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"excfuzz_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ExceptionFuzzTest(unittest.TestCase):

    def test_exception_and_cleanup_semantics(self):
        with tempfile.TemporaryDirectory(prefix="cratix_excfuzzrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 12, "用例太少")
            # **已知回退**（#406）：`op_raise_from_none` 的形状是"except 里再套 try" ✅ ——
            # 那条语句顺序 bug（#405）还没修 ✅，所以这个函数**整体回退源码** ✅（语义 100% 正确 ✅）。
            self.assertLessEqual(set(data.get("fallback") or []), {"op_raise_from_none"},
                                 "异常/清理用例出现非预期回退：" + repr(data.get("fallback")[:10]))


if __name__ == "__main__":
    unittest.main()
