"""严格模式白名单（--strict-aot-allow）的回归测试。

锁住三条行为：
1. 没有白名单 -> 构建失败，报「2 个函数回退」；
2. 白名单只覆盖其中一类 -> 仍失败，但报「1 个函数回退」且打印「放行 1 处」；
3. 两类都覆盖 -> 构建成功。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    vswhere = Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe")
    return vswhere.exists()


APP = textwrap.dedent(
    '''
    """一个生成器 + 一个 async 方法（两类回退）。"""


    def _passthrough(fn):
        return fn
    
    
    # **装饰过的生成器**：装饰器要按源码位置安装 -> 仍然回退（第 59 轮换样例）
    @_passthrough
    def gen(n):
        for i in range(n):
            yield i


    class Thing:
        def __init__(self):
            self.x = 1

        @property
        def value(self):
            return self.x

        async def fetch(self):
            # **`async with` 循环体里有 return** -> 仍然回退（第 59 轮换样例）
            async with self as handle:
                return handle.x


    def main():
        return sum(gen(3))
    '''
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StrictAllowTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="crft_allow_")
        cls.proj = Path(cls._tmp.name) / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text('"""app"""\n', encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "crft.toml").write_text(
            '[project]\nname = "allowprobe"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _build(self, *extra):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "crft", "build", "--config", "crft.toml",
             "--backend", "aot", "--strict-aot"] + list(extra),
            cwd=str(self.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        return proc, (proc.stdout or "") + (proc.stderr or "")

    def test_01_no_allow_fails_with_two(self):
        proc, out = self._build()
        self.assertNotEqual(proc.returncode, 0, out[-1500:])
        self.assertIn("2 个函数回退", out)

    def test_02_partial_allow_still_fails_with_one(self):
        proc, out = self._build("--strict-aot-allow", "生成器")
        self.assertNotEqual(proc.returncode, 0, out[-1500:])
        self.assertIn("放行 1 处", out)
        self.assertIn("1 个函数回退", out)

    def test_03_full_allow_succeeds(self):
        proc, out = self._build("--strict-aot-allow", "生成器", "--strict-aot-allow", "async")
        self.assertEqual(proc.returncode, 0, out[-1500:])
        self.assertIn("放行 2 处", out)


if __name__ == "__main__":
    unittest.main()