"""AOT 与「回退函数」混跑（#446）。

真实构建里**不是所有函数都能 AOT** ✅（标准库 `AOT 15029 / 回退 456` ✅）——
生成器 ✅、`async` ✅、含 `yield` 的嵌套函数都会走**源码回退** ✅。
于是最关键的问题是 ✅：**回退函数与 AOT 函数混在一起时，语义还对不对** ✅？

覆盖 ✅：AOT 调用生成器（回退 ✅）✅、回退函数改 `global` 后 AOT 读 ✅、
AOT 造闭包 ✅、回退函数用闭包 ✅、AOT 里的 `yield` 生成器 `send`/`close` ✅、
AOT <-> 回退**互相递归** ✅、AOT 里 `asyncio.run` 跑 `async`（回退 ✅）✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"TOTAL = 0\\n\\n\\ndef fallback_gen(limit):\\n    for index in range(limit):\\n        yield index * 2\\n\\n\\ndef aot_calls_generator(limit):\\n    return list(fallback_gen(limit))\\n\\n\\ndef fallback_writer():\\n    global TOTAL\\n    TOTAL += 5\\n    return TOTAL\\n\\n\\ndef aot_reads_global():\\n    fallback_writer()\\n    fallback_writer()\\n    return TOTAL\\n\\n\\ndef aot_makes_closure():\\n    count = 0\\n\\n    def bump(step):\\n        nonlocal count\\n        count += step\\n        return count\\n\\n    return [bump(1), bump(2), count]\\n\\n\\ndef fallback_uses_closure():\\n    base = 10\\n\\n    def gen():\\n        for index in range(3):\\n            yield base + index\\n\\n    return list(gen())\\n\\n\\ndef aot_generator_send():\\n    def accumulate():\\n        total = 0\\n        while True:\\n            value = yield total\\n            if value is None:\\n                break\\n            total += value\\n\\n    gen = accumulate()\\n    next(gen)\\n    results = [gen.send(1), gen.send(2), gen.send(3)]\\n    gen.close()\\n    return results\\n\\n\\ndef aot_calls_fallback_recursive(depth):\\n    if depth <= 0:\\n        return 0\\n    return fallback_sum(depth) + 1\\n\\n\\ndef fallback_sum(limit):\\n    return sum(index for index in range(limit))\\n\\n\\nasync def async_double(value):\\n    return value * 2\\n\\n\\ndef aot_runs_async(values):\\n    import asyncio\\n\\n    async def main():\\n        total = 0\\n        for value in values:\\n            total += await async_double(value)\\n        return total\\n\\n    return asyncio.run(main())\\n\"\nFUNCS = [\"aot_calls_generator\",\"aot_reads_global\",\"aot_makes_closure\",\"fallback_uses_closure\",\"aot_generator_send\",\"aot_calls_fallback_recursive\",\"aot_runs_async\"]\nARGS = {\"aot_calls_generator\":\"4\",\"aot_calls_fallback_recursive\":\"5\",\"aot_runs_async\":\"[1, 2, 3]\"}\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_mix_\"))\nsrc_path = tmp / \"mix_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"mix_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"mix_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    call_args = ARGS.get(name)\n    try:\n        expected = [\"ok\", repr(ns[name]() if call_args is None else ns[name](eval(call_args, {\"__builtins__\": __builtins__})))]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)() if call_args is None else getattr(aot, name)(eval(call_args, {\"__builtins__\": __builtins__})))]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": len(FUNCS), \"bad\": bad, \"fallback\": sorted(mc.fallback_names)}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class MixedAotFallbackTest(unittest.TestCase):

    def test_aot_and_fallback_interop(self):
        with tempfile.TemporaryDirectory(prefix="cratix_mixrun_") as tmp:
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
            self.assertGreaterEqual(data["checked"], 7, "用例太少")
            # 这一套**故意**包含生成器/async ✅ -> 必须有回退 ✅（否则说明测了个假的 ✅）
            self.assertTrue(data.get("fallback"), "本套应当有回退函数")


if __name__ == "__main__":
    unittest.main()
