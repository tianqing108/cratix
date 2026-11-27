"""控制台应用启动失败时**必须立刻退出**，不能弹窗卡住。

实测踩过：控制台应用入口导入失败 -> MessageBox 无限等待 -> 进程残留还会锁住构建目录。
修复后：有控制台就不弹窗，stderr 打 traceback 并以 3 退出。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'src'


def _have_msvc() -> bool:
    return Path(r'C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe').exists()


BROKEN_INIT = 'raise RuntimeError("boom-init")\n'
APP = 'def main():\n    print("never")\n    return 0\n'


@unittest.skipUnless(_have_msvc(), '需要 MSVC 工具链')
class ConsoleFailFastTest(unittest.TestCase):

    def test_import_failure_exits_quickly(self):
        with tempfile.TemporaryDirectory(prefix='cratix_fail_') as tmp:
            proj = Path(tmp) / 'proj'
            (proj / 'app').mkdir(parents=True)
            (proj / 'app' / '__init__.py').write_text(BROKEN_INIT, encoding='utf-8')
            (proj / 'app' / 'main.py').write_text(APP, encoding='utf-8')
            (proj / 'cratix.toml').write_text(
                '[project]\nname = "failfast"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            self.assertEqual(build.returncode, 0, (build.stdout or '')[-800:])
            exe = next((proj / 'build').rglob('failfast_0.1.0.exe'), None)
            self.assertIsNotNone(exe)
            started = time.perf_counter()
            run = subprocess.run([str(exe)], capture_output=True, text=True,
                                 encoding='utf-8', errors='replace', timeout=60)
            elapsed = time.perf_counter() - started
            self.assertEqual(run.returncode, 3, (run.stdout or '') + (run.stderr or ''))
            self.assertIn('启动失败', run.stdout or '')
            self.assertLess(elapsed, 30, '启动失败后进程没有及时退出（可能又弹窗了）')


if __name__ == '__main__':
    unittest.main()