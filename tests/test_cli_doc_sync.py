"""README 的命令表要和真实 CLI 的参数保持同步。

上一轮的教训：`verify --entry` 加了三轮，README 命令表一直没写。
这个测试给每个子命令跑 `--help`，把参数名收集起来，再检查 README 里都出现过。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
README = ROOT / 'README.md'
COMMANDS = ('build', 'deps', 'explain', 'verify', 'init', 'info', 'doctor')
OPT_RE = re.compile(r'(--[a-z][a-z0-9-]*)')


def _env():
    env = dict(os.environ)
    env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
    return env


class CliDocSyncTest(unittest.TestCase):

    def test_readme_mentions_every_cli_option(self):
        readme = README.read_text(encoding='utf-8', errors='replace')
        missing = {}
        for cmd in COMMANDS:
            proc = subprocess.run(
                [sys.executable, '-m', 'cratix', cmd, '--help'],
                cwd=str(ROOT), env=_env(), capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=300,
            )
            self.assertEqual(proc.returncode, 0, cmd + ' --help 失败：' + (proc.stderr or '')[-400:])
            opts = sorted(set(OPT_RE.findall(proc.stdout or '')))
            # `--help` 由 argparse 自带，README 不必写
            opts = [o for o in opts if o != '--help']
            gone = [o for o in opts if o not in readme]
            if gone:
                missing[cmd] = gone
        self.assertEqual(missing, {}, 'README 的命令表缺这些参数：' + repr(missing))


if __name__ == '__main__':
    unittest.main()