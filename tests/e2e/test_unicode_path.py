"""含**空格与中文**的路径：构建 + 运行都要正常。

真实用户目录里带空格/中文很常见，这类路径最容易被 C 侧的窄字符 API 弄坏。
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
SRC = ROOT / 'src'


def _have_msvc() -> bool:
    return Path(r'C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe').exists()


APP = textwrap.dedent('''
    def main():
        print('unicode-ok')
        return 0
''')


@unittest.skipUnless(_have_msvc(), '需要 MSVC 工具链')
class UnicodePathTest(unittest.TestCase):

    def test_build_and_run_in_path_with_space_and_chinese(self):
        with tempfile.TemporaryDirectory(prefix='cratix_uni_') as tmp:
            proj = Path(tmp) / '路径 测试' / 'proj'
            (proj / 'app').mkdir(parents=True)
            (proj / 'app' / '__init__.py').write_text('\'\'\'app\'\'\'\n', encoding='utf-8')
            (proj / 'app' / 'main.py').write_text(APP, encoding='utf-8')
            (proj / 'cratix.toml').write_text(
                '[project]\nname = "uni"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding='utf-8',
            )
            env = dict(os.environ)
            env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
            proc = subprocess.run(
                [sys.executable, '-m', 'cratix', 'build', '--config', 'cratix.toml'],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=1800,
            )
            self.assertEqual(proc.returncode, 0, (proc.stdout or '')[-800:] + (proc.stderr or '')[-400:])
            exe = next((proj / 'build').rglob('uni_0.1.0.exe'), None)
            self.assertIsNotNone(exe, '没找到产物')
            run = subprocess.run([str(exe)], capture_output=True, text=True,
                                 encoding='utf-8', errors='replace', timeout=600)
            self.assertEqual(run.returncode, 0, (run.stdout or '') + (run.stderr or ''))
            self.assertIn('unicode-ok', run.stdout or '')


if __name__ == '__main__':
    unittest.main()