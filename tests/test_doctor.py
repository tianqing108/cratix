"""`cratix doctor` 的环境体检。

只验证输出结构与退出码语义；不假设某台机器上工具链齐全。
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'


class DoctorTest(unittest.TestCase):

    def test_lists_checks_and_sets_exit_code(self):
        env = dict(os.environ)
        env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
        proc = subprocess.run(
            [sys.executable, '-m', 'cratix', 'doctor'],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=300,
        )
        out = (proc.stdout or '') + (proc.stderr or '')
        for name in ('Python 3.12+', 'Python 头文件', 'MSVC 生成工具', 'stub 源码', '临时目录可写'):
            self.assertIn(name, out)
        # 全过 -> 0；有不过 -> 非 0，且明确说出是哪几条
        if proc.returncode == 0:
            self.assertIn('体检通过', out)
        else:
            self.assertIn('体检未通过', out)


if __name__ == '__main__':
    unittest.main()