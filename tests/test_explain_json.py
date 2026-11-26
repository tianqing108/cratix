"""`cratix explain --json` 的结构化输出（给 CI/工具用）。

只依赖 examples/stats（100% AOT），不打包、不编译原生代码。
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


class ExplainJsonTest(unittest.TestCase):

    def _run(self, *extra):
        env = dict(os.environ)
        env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
        return subprocess.run(
            [sys.executable, '-m', 'cratix', 'explain', '--config', 'cratix.toml'] + list(extra),
            cwd=str(EXAMPLE), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=600,
        )

    def test_json_shape(self):
        proc = self._run('--json')
        self.assertEqual(proc.returncode, 0, (proc.stderr or '')[-600:])
        data = json.loads(proc.stdout)
        for key in ('modules', 'fallbacks', 'aot', 'fallback', 'ratio', 'reasons'):
            self.assertIn(key, data)
        self.assertEqual(data['fallback'], 0)
        self.assertAlmostEqual(data['ratio'], 1.0, places=3)
        names = [m['module'] for m in data['modules']]
        self.assertIn('stats.app', names)
        app = next(m for m in data['modules'] if m['module'] == 'stats.app')
        self.assertGreater(app['aot'], 0)

    def test_human_output_has_no_json(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0)
        self.assertIn('合计：AOT', proc.stdout)
        with self.assertRaises(json.JSONDecodeError):
            json.loads(proc.stdout)


if __name__ == '__main__':
    unittest.main()