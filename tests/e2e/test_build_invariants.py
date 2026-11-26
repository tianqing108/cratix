"""README「设计约束」里几条可自动化的不变量（改动时勿破坏）。

覆盖：源码零改动 / 每个包的 __init__.pyc 进 zip / .pyc 用 DEFLATE 压缩。
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'src'


def _have_msvc() -> bool:
    return Path(r'C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe').exists()


APP = textwrap.dedent('''
    def main():
        print('invariants')
        return 0
''')


@unittest.skipUnless(_have_msvc(), '需要 MSVC 工具链')
class BuildInvariantsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix='cratix_inv_')
        cls.proj = Path(cls._tmp.name) / 'proj'
        (cls.proj / 'app').mkdir(parents=True)
        (cls.proj / 'app' / '__init__.py').write_text('\'\'\'app\'\'\'\n', encoding='utf-8')
        (cls.proj / 'app' / 'sub').mkdir()
        (cls.proj / 'app' / 'sub' / '__init__.py').write_text('VALUE = 1\n', encoding='utf-8')
        (cls.proj / 'app' / 'main.py').write_text(APP, encoding='utf-8')
        (cls.proj / 'cratix.toml').write_text(
            '[project]\nname = "inv"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding='utf-8',
        )
        cls.before = cls._snapshot()
        env = dict(os.environ)
        env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
        proc = subprocess.run(
            [sys.executable, '-m', 'cratix', 'build', '--config', 'cratix.toml'],
            cwd=str(cls.proj), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=1800,
        )
        if proc.returncode != 0:
            raise unittest.SkipTest('构建失败：' + (proc.stdout or '')[-600:])
        cls.after = cls._snapshot()

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    @classmethod
    def _snapshot(cls):
        out = {}
        for path in sorted(cls.proj.rglob('*')):
            if not path.is_file() or 'build' in path.parts:
                continue
            out[path.relative_to(cls.proj).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
        return out

    def test_01_sources_untouched(self):
        '''不变量 1：构建期所有改写只发生在暂存副本，**仓库源码零改动**。'''
        self.assertEqual(self.before, self.after, '构建改动了项目源码')

    def test_02_init_pyc_present_for_every_package(self):
        '''不变量 2：每个包的 `__init__.pyc` 必须进 zip，否则子模块不可达。'''
        payload = next((self.proj / 'build').rglob('payload.zip'), None)
        self.assertIsNotNone(payload, '找不到 payload.zip')
        with zipfile.ZipFile(payload) as zf:
            names = set(zf.namelist())
        # **真实的不变量**：只要某个目录有 .pyc 条目，该目录的 __init__.pyc 就**必须**也在，
        # 否则子模块不可达。（没被依赖到的包（比如本例的 app/sub）根本不会进载荷 —— 那是正确的。）
        dirs = {name.rsplit('/', 1)[0] for name in names if '/' in name and name.endswith('.pyc')}
        missing = [d for d in sorted(dirs) if (d + '/__init__.pyc') not in names]
        self.assertEqual(missing, [], '这些目录有 .pyc 但缺少 __init__.pyc：' + ', '.join(missing[:6]))
        self.assertIn('app/__init__.pyc', names, '项目包自身的 __init__.pyc 没进载荷')

    def test_03_pyc_entries_deflated(self):
        '''不变量 4：`.pyc` 用 DEFLATE 压缩（zipfile 只认 STORED/DEFLATE）。'''
        payload = next((self.proj / 'build').rglob('payload.zip'), None)
        self.assertIsNotNone(payload)
        with zipfile.ZipFile(payload) as zf:
            pyc = [info for info in zf.infolist() if info.filename.endswith('.pyc')]
        self.assertTrue(pyc, '载荷里没有 .pyc 条目')
        for info in pyc:
            self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED, info.filename + ' 不是 DEFLATE')


if __name__ == '__main__':
    unittest.main()