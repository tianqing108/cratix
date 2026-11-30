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
        for key in ('modules', 'fallbacks', 'aot', 'fallback', 'ratio', 'reasons', 'top_reasons'):
            self.assertIn(key, data)
        # **top_reasons**：前 N 条，条数不超过 --top（默认 10）。
        self.assertLessEqual(len(data['top_reasons']), 10)
        self.assertEqual(data['fallback'], 0)
        self.assertAlmostEqual(data['ratio'], 1.0, places=3)
        names = [m['module'] for m in data['modules']]
        self.assertIn('stats.app', names)
        app = next(m for m in data['modules'] if m['module'] == 'stats.app')
        self.assertGreater(app['aot'], 0)

    def test_module_level_fallback_is_located_in_json(self):
        """模块级回退（例如语法错误）也要在 JSON 里指出**是哪个模块**。"""
        import tempfile
        import textwrap
        with tempfile.TemporaryDirectory(prefix='cratix_explain_') as tmp:
            proj = Path(tmp) / 'proj'
            (proj / 'pkg').mkdir(parents=True)
            (proj / 'pkg' / '__init__.py').write_text('', encoding='utf-8')
            (proj / 'pkg' / 'app.py').write_text(
                'import pkg.broken\n\n\ndef main():\n    return 0\n', encoding='utf-8')
            (proj / 'pkg' / 'broken.py').write_text('def broken(:\n    return 1\n', encoding='utf-8')
            (proj / 'cratix.toml').write_text(
                textwrap.dedent('''
                    [project]
                    name = "ex"
                    version = "0.1.0"
                    entry = "pkg.app:main"
                    [compiler]
                    backend = "pyc"
                    probe = "off"
                '''), encoding='utf-8')
            env = dict(os.environ)
            env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
            proc = subprocess.run(
                [sys.executable, '-m', 'cratix', 'explain', '--config', 'cratix.toml', '--json'],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=300,
            )
        self.assertEqual(proc.returncode, 0, (proc.stderr or '')[-600:])
        data = json.loads(proc.stdout)
        self.assertTrue(data['module_fallbacks'], '模块级回退应出现在 module_fallbacks 里')
        broken = next(item for item in data['module_fallbacks'] if item['module'] == 'pkg.broken')
        self.assertIn('语法错误', broken['reason'])
        row = next(m for m in data['modules'] if m['module'] == 'pkg.broken')
        self.assertFalse(row['module_ok'])
        self.assertIn('语法错误', row['module_reason'])

    def test_human_output_has_no_json(self):
        proc = self._run()
        self.assertEqual(proc.returncode, 0)
        self.assertIn('合计：AOT', proc.stdout)
        with self.assertRaises(json.JSONDecodeError):
            json.loads(proc.stdout)


if __name__ == '__main__':
    unittest.main()