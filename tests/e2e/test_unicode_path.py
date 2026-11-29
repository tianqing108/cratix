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

    def test_strict_aot_onedir_in_unicode_path(self):
        """**严格 AOT + onedir** 在含空格/中文的路径里也要能构建并启动 ✅。

        这条盯的是另一类路径问题 ✅：AOT 要调 MSVC（命令行里有中文路径 ✅），
        onedir 还要让 stub 从**中文目录**旁置的 payload.zip 里读载荷 ✅。
        """
        with tempfile.TemporaryDirectory(prefix='cratix_uni_aot_') as tmp:
            proj = Path(tmp) / '中文 目录' / 'proj'
            (proj / 'app').mkdir(parents=True)
            (proj / 'app' / '__init__.py').write_text('', encoding='utf-8')
            (proj / 'app' / 'main.py').write_text(APP, encoding='utf-8')
            (proj / 'cratix.toml').write_text(
                '[project]\nname = "uniaot"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onedir"]\nconsole = true\n\n'
                '[compiler]\nbackend = "aot"\nprobe = "off"\nstrict_aot = true\n\n[payload]\n',
                encoding='utf-8',
            )
            env = dict(os.environ)
            env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
            env['PYTHONIOENCODING'] = 'utf-8'
            proc = subprocess.run(
                [sys.executable, '-m', 'cratix', 'build', '--config', 'cratix.toml'],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=1800,
            )
            blob = (proc.stdout or '')[-1500:] + (proc.stderr or '')[-800:]
            self.assertEqual(proc.returncode, 0, blob)
            self.assertIn('AOT 1', proc.stdout or '', blob)
            exe = proj / 'build' / 'public' / 'uniaot_0.1.0' / 'uniaot.exe'
            self.assertTrue(exe.is_file(), '没找到 onedir 产物：' + str(exe))
            self.assertTrue((exe.parent / 'payload.zip').is_file(), 'onedir 缺 payload.zip')
            run = subprocess.run([str(exe)], capture_output=True, text=True,
                                 encoding='utf-8', errors='replace', timeout=600)
            self.assertEqual(run.returncode, 0, (run.stdout or '') + (run.stderr or ''))
            self.assertIn('unicode-ok', run.stdout or '')


if __name__ == '__main__':
    unittest.main()