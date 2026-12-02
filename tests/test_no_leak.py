"""**内存不随调用次数增长**（#479）。

为什么需要：我们每个调用都会造包装函数 / cells 字典 / 临时元组 —— 这类东西**只有重复上万次**才看得出漏没漏。
原来的测试只看"结果对不对"，**从不看内存**。

口径（自校准，不靠绝对阈值）：

1. 跑 `WARM` 轮预热；
2. 记一次 `PagefileUsage`，跑 `ITER` 轮，再记一次 —— 得 **AOT 增长**；
3. 源码版做**同样的事**，得 **源码增长**；
4. 断言：`AOT 增长 <= 源码增长 + 预算`（预算是给 AOT 的额外容忍，不是绝对上限）。

这样机器忙 / GC 时机不同都不会误报，而"每次调用漏几百字节"在 20000 轮下必然超过预算。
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

ITERATIONS = 20000
WARMUP = 2000
BUDGET_BYTES = 24 * 1024 * 1024

SOURCE = "class Box:\n    def __init__(self, value):\n        self.value = value\n\n    def scaled(self, factor=2):\n        return self.value * factor\n\n\ndef op_closure(n):\n    base = n\n\n    def helper(value, extra=base):\n        return value + extra\n\n    return helper(1)\n\n\ndef op_format(n):\n    return 'value=' + str(n) + '/' + repr([n, n + 1])\n\n\ndef op_container(n):\n    data = {'k': [n, n + 1], 't': (n,)}\n    data['k'].append(n + 2)\n    return len(data['k']) + len(data['t'])\n\n\ndef op_exception(n):\n    try:\n        if n % 2 == 0:\n            raise ValueError('even')\n        return 'odd'\n    except ValueError:\n        return 'caught'\n\n\ndef op_class(n):\n    box = Box(n)\n    return box.scaled() + box.value\n\n\ndef op_annotations(n):\n    import annotationlib\n\n    def helper(value: int) -> str:\n        return str(value)\n\n    return len(annotationlib.get_annotations(helper))\n"

CHILD = "import ctypes, json, sys, tempfile\nfrom ctypes import wintypes\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = json.loads(sys.argv[3])\nITER = int(sys.argv[4])\nWARM = int(sys.argv[5])\n\n\nclass PROCESS_MEMORY_COUNTERS(ctypes.Structure):\n    _fields_ = [\n        ('cb', wintypes.DWORD),\n        ('PageFaultCount', wintypes.DWORD),\n        ('PeakWorkingSetSize', ctypes.c_size_t),\n        ('WorkingSetSize', ctypes.c_size_t),\n        ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),\n        ('QuotaPagedPoolUsage', ctypes.c_size_t),\n        ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),\n        ('QuotaNonPagedPoolUsage', ctypes.c_size_t),\n        ('PagefileUsage', ctypes.c_size_t),\n        ('PeakPagefileUsage', ctypes.c_size_t),\n    ]\n\n\ndef private_bytes():\n    # 显式 argtypes：不写的话 ctypes 会把 64 位句柄/指针截断，返回值恒 0（实测）。\n    counters = PROCESS_MEMORY_COUNTERS()\n    counters.cb = ctypes.sizeof(counters)\n    kernel32 = ctypes.windll.kernel32\n    func = getattr(kernel32, 'K32GetProcessMemoryInfo', None)\n    if func is None:\n        func = ctypes.windll.psapi.GetProcessMemoryInfo\n    func.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]\n    func.restype = wintypes.BOOL\n    handle = kernel32.GetCurrentProcess()\n    if not func(handle, ctypes.byref(counters), counters.cb):\n        raise SystemExit('GetProcessMemoryInfo failed')\n    return int(counters.PagefileUsage)\n\n\ntmp = Path(tempfile.mkdtemp(prefix='cratix_leak_'))\nsrc_path = tmp / 'leak_mod.py'\nsrc_path.write_text(SOURCE, encoding='utf-8')\nmc = driver.compile_module(src_path, 'leak_mod')\nif not mc.module_ok:\n    print(json.dumps({'ok': False, 'reason': mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {'__name__': 'leak_source'}\nexec(compile(SOURCE, str(src_path), 'exec'), ns)\n\nOPS = ['op_closure', 'op_format', 'op_container', 'op_exception', 'op_class', 'op_annotations']\n\n\ndef call(module, name, index):\n    # 源码版是 dict、AOT 版是模块对象 —— 用同一套口径取函数。\n    fn = module[name] if isinstance(module, dict) else getattr(module, name)\n    return fn(index)\n\n\ndef run(module, count):\n    for index in range(count):\n        for name in OPS:\n            call(module, name, index)\n\n\nrun(aot, WARM)\nbaseline = private_bytes()\nrun(aot, ITER)\nafter = private_bytes()\n\nrun(ns, WARM)\nsrc_baseline = private_bytes()\nrun(ns, ITER)\nsrc_after = private_bytes()\n\nprint(json.dumps({\n    'ok': True,\n    'iterations': ITER,\n    'ops': len(OPS),\n    'aot_growth': after - baseline,\n    'src_growth': src_after - src_baseline,\n}, ensure_ascii=False))"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class NoLeakTest(unittest.TestCase):

    def test_memory_does_not_grow_with_calls(self):
        with tempfile.TemporaryDirectory(prefix="cratix_leakrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC), json.dumps(SOURCE),
                 str(ITERATIONS), str(WARMUP)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2500:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            budget = data["src_growth"] + BUDGET_BYTES
            self.assertLessEqual(
                data["aot_growth"], budget,
                "AOT 版内存增长比源码多太多：AOT %d 字节 / 源码 %d 字节 / 预算 %d 字节"
                % (data["aot_growth"], data["src_growth"], BUDGET_BYTES),
            )


if __name__ == "__main__":
    unittest.main()
