"""`cratix init` 不能静默覆盖用户改动（实测踩过的数据丢失）。

默认跳过已存在文件并明确列出；加 --force 才覆盖。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'


class InitSafetyTest(unittest.TestCase):

    def _init(self, cwd, *extra):
        env = dict(os.environ)
        env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
        return subprocess.run(
            [sys.executable, '-m', 'cratix', 'init', '.', '--name', 'x', '--package', 'app'] + list(extra),
            cwd=str(cwd), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=300,
        )

    def test_existing_config_is_preserved(self):
        with tempfile.TemporaryDirectory(prefix='cratix_init_') as tmp:
            proj = Path(tmp)
            self.assertEqual(self._init(proj).returncode, 0)
            config = proj / 'cratix.toml'
            original = config.read_text(encoding='utf-8')
            marker = '# 用户自己改的注释'
            config.write_text(original + chr(10) + marker + chr(10), encoding='utf-8')
            proc = self._init(proj)
            self.assertEqual(proc.returncode, 0)
            self.assertIn('未覆盖', proc.stdout or '')
            self.assertIn(marker, config.read_text(encoding='utf-8'))

    def test_force_overwrites(self):
        with tempfile.TemporaryDirectory(prefix='cratix_init_') as tmp:
            proj = Path(tmp)
            self.assertEqual(self._init(proj).returncode, 0)
            config = proj / 'cratix.toml'
            marker = '# 用户自己改的注释'
            config.write_text(config.read_text(encoding='utf-8') + marker + chr(10), encoding='utf-8')
            proc = self._init(proj, '--force')
            self.assertEqual(proc.returncode, 0)
            self.assertNotIn(marker, config.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()