"""`cratix info` 的工具链段（报问题时可以直接贴）。

不依赖 MSVC/网络：只验证输出里包含 Python 版本、平台、以及工具链小标题。
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
EXAMPLE = ROOT / 'examples' / 'hello'


class InfoToolchainTest(unittest.TestCase):

    def test_info_prints_toolchain(self):
        env = dict(os.environ)
        env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
        proc = subprocess.run(
            [sys.executable, '-m', 'cratix', 'info', '--config', 'cratix.toml'],
            cwd=str(EXAMPLE), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=300,
        )
        out = (proc.stdout or '') + (proc.stderr or '')
        self.assertEqual(proc.returncode, 0, out[-800:])
        self.assertIn('工具链', out)
        self.assertIn('Python  ：', out)
        self.assertIn('平台    ：', out)
        self.assertIn('MSVC    ：', out)
        # Python 版本必须与当前解释器一致（防止打印成别的解释器）
        self.assertIn(sys.version.split()[0], out)


if __name__ == '__main__':
    unittest.main()