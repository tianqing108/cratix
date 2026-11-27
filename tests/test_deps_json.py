"""`cratix deps --json` 的结构化输出。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
EXAMPLE = ROOT / 'examples' / 'stats'


class DepsJsonTest(unittest.TestCase):

    def test_json_shape(self):
        env = dict(os.environ)
        env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
        proc = subprocess.run(
            [sys.executable, '-m', 'cratix', 'deps', '--config', 'cratix.toml', '--json'],
            cwd=str(EXAMPLE), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=300,
        )
        self.assertEqual(proc.returncode, 0, (proc.stderr or '')[-600:])
        data = json.loads(proc.stdout)
        for key in ('modules', 'module_count', 'file_count', 'unresolved', 'include_modules'):
            self.assertIn(key, data)
        self.assertEqual(data['module_count'], len(data['modules']))
        files = {m['module']: m['file'] for m in data['modules']}
        self.assertEqual(files.get('stats.app'), 'stats/app.py')


if __name__ == '__main__':
    unittest.main()