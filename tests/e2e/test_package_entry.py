"""入口定义在包的 `__init__.py` 里（`entry = "app:main"`）也要能打包运行。

示例工程都用 `app.main:main`，这条路径一直没被覆盖过。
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


INIT = textwrap.dedent('''
    def main():
        print('pkg-entry-ok')
        return 0
''')


@unittest.skipUnless(_have_msvc(), '需要 MSVC 工具链')
class PackageEntryTest(unittest.TestCase):

    def test_entry_in_package_init(self):
        with tempfile.TemporaryDirectory(prefix='cratix_pkgentry_') as tmp:
            proj = Path(tmp) / 'proj'
            (proj / 'app').mkdir(parents=True)
            (proj / 'app' / '__init__.py').write_text(INIT, encoding='utf-8')
            (proj / 'cratix.toml').write_text(
                '[project]\nname = "pe"\nversion = "0.1.0"\nentry = "app:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding='utf-8',
            )
            env = dict(os.environ)
            env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
            build = subprocess.run(
                [sys.executable, '-m', 'cratix', 'build', '--config', 'cratix.toml'],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=1800,
            )
            out = (build.stdout or '') + (build.stderr or '')
            self.assertEqual(build.returncode, 0, out[-800:])
            exe = next((proj / 'build').rglob('pe_0.1.0.exe'), None)
            self.assertIsNotNone(exe, '没找到产物')
            run = subprocess.run([str(exe)], capture_output=True, text=True,
                                 encoding='utf-8', errors='replace', timeout=600)
            self.assertEqual(run.returncode, 0, (run.stdout or '') + (run.stderr or ''))
            self.assertIn('pkg-entry-ok', run.stdout or '')


if __name__ == '__main__':
    unittest.main()