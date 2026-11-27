"""`cratix doctor` 的环境体检。

只验证输出结构与退出码语义；不假设某台机器上工具链齐全。
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'


class DoctorTest(unittest.TestCase):

    def test_lists_checks_and_sets_exit_code(self):
        env = dict(os.environ)
        env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
        proc = subprocess.run(
            [sys.executable, '-m', 'cratix', 'doctor'],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=300,
        )
        out = (proc.stdout or '') + (proc.stderr or '')
        for name in ('Python 3.12+', 'Python 头文件', 'MSVC 生成工具', 'stub 源码', '临时目录可写', 'site-packages'):
            self.assertIn(name, out)
        # 全过 -> 0；有不过 -> 非 0，且明确说出是哪几条
        if proc.returncode == 0:
            self.assertIn('体检通过', out)
        else:
            self.assertIn('体检未通过', out)


    def _project(self, root: Path, entry: str = "app.main:main") -> Path:
        (root / "app").mkdir(parents=True)
        (root / "app" / "__init__.py").write_text("", encoding="utf-8")
        (root / "app" / "main.py").write_text("def main():\n    return 0\n", encoding="utf-8")
        cfg_path = root / "cratix.toml"
        cfg_path.write_text(
            '[project]\nname = "doc"\nversion = "0.1.0"\nentry = "' + entry + '"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        return cfg_path

    def _run(self, cwd: Path, cfg_path: Path):
        import tempfile

        env = dict(os.environ)
        env['PYTHONPATH'] = str(SRC) + os.pathsep + env.get('PYTHONPATH', '')
        proc = subprocess.run(
            [sys.executable, '-m', 'cratix', 'doctor', '--config', str(cfg_path)],
            cwd=str(cwd), env=env, capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=300,
        )
        return proc, (proc.stdout or '') + (proc.stderr or '')

    def test_project_checks_pass_for_healthy_project(self):
        import tempfile

        with tempfile.TemporaryDirectory(prefix='cratix_doc_') as tmp:
            root = Path(tmp) / 'proj'
            root.mkdir()
            cfg_path = self._project(root)
            proc, out = self._run(root, cfg_path)
            self.assertEqual(proc.returncode, 0, out)
            self.assertIn('项目配置', out)
            self.assertIn('入口属性', out)
            self.assertIn('项目目录可写', out)
            self.assertIn('site-packages', out)

    def test_unmatched_include_files_is_advisory_only(self):
        import tempfile

        with tempfile.TemporaryDirectory(prefix='cratix_doc3_') as tmp:
            root = Path(tmp) / 'proj'
            root.mkdir()
            cfg_path = self._project(root)
            text = cfg_path.read_text(encoding='utf-8').replace(
                '[payload]\n', '[payload]\ninclude_files = ["app/nope-*.txt"]\n'
            )
            cfg_path.write_text(text, encoding='utf-8')
            proc, out = self._run(root, cfg_path)
            self.assertEqual(proc.returncode, 0, out)
            self.assertIn('数据文件模式没匹配到文件', out)
            self.assertIn('⚠️', out)

    def test_include_modules_missing_is_flagged(self):
        import tempfile

        with tempfile.TemporaryDirectory(prefix='cratix_doc4_') as tmp:
            root = Path(tmp) / 'proj'
            root.mkdir()
            cfg_path = self._project(root)
            text = cfg_path.read_text(encoding='utf-8').replace(
                '[payload]\n', '[payload]\ninclude_modules = ["definitely_missing_pkg_xyz"]\n'
            )
            cfg_path.write_text(text, encoding='utf-8')
            proc, out = self._run(root, cfg_path)
            self.assertNotEqual(proc.returncode, 0, out)
            self.assertIn('include_modules', out)
            self.assertIn('definitely_missing_pkg_xyz', out)

    def test_project_checks_flag_bad_entry_attr(self):
        import tempfile

        with tempfile.TemporaryDirectory(prefix='cratix_doc2_') as tmp:
            root = Path(tmp) / 'proj'
            root.mkdir()
            cfg_path = self._project(root, entry="app.main:missing_attr")
            proc, out = self._run(root, cfg_path)
            self.assertNotEqual(proc.returncode, 0, out)
            self.assertIn('入口属性', out)
            self.assertIn('❌', out)

if __name__ == '__main__':
    unittest.main()