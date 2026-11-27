"""只有 `onedir` 目标时也要能构建并运行（曾经直接崩在 sha256 上）。

实测踩过：produced[0] 是**目录**，却被当文件算 stat/sha256 -> PermissionError。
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
        print('onedir-only-ok')
        return 0
''')


@unittest.skipUnless(_have_msvc(), '需要 MSVC 工具链')
class OneDirOnlyTest(unittest.TestCase):

    def test_build_and_run_from_other_cwd(self):
        with tempfile.TemporaryDirectory(prefix='cratix_onedir_') as tmp:
            proj = Path(tmp) / 'proj'
            (proj / 'app').mkdir(parents=True)
            (proj / 'app' / '__init__.py').write_text('', encoding='utf-8')
            (proj / 'app' / 'main.py').write_text(APP, encoding='utf-8')
            (proj / 'cratix.toml').write_text(
                '[project]\nname = "ody"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onedir"]\nconsole = true\n\n'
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
            exe = next((proj / 'build').rglob('ody.exe'), None)
            self.assertIsNotNone(exe, 'onedir 产物里应有 ody.exe')
            # **从别的目录运行**：验证不依赖 CWD
            run = subprocess.run([str(exe)], cwd=str(Path(tmp)), capture_output=True,
                                 text=True, encoding='utf-8', errors='replace', timeout=600)
            self.assertEqual(run.returncode, 0, (run.stdout or '') + (run.stderr or ''))
            self.assertIn('onedir-only-ok', run.stdout or '')
            # verify 也要能找到 onedir 产物（以前只认 onefile 布局，会报 "先跑 build"）
            ver = subprocess.run(
                [sys.executable, '-m', 'cratix', 'verify', '--config', 'cratix.toml', '--entry'],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=600,
            )
            vout = (ver.stdout or '') + (ver.stderr or '')
            self.assertEqual(ver.returncode, 0, vout[-600:])
            self.assertIn('onedir-only-ok', vout)


if __name__ == '__main__':
    unittest.main()