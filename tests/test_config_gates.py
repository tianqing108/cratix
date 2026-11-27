"""CLI 层的配置门禁：未知项要报错、strict-aot 配 pyc 要拒绝。

这些检查都在**构建开始之前**（load_config 之后立刻返回），所以测试不需要 MSVC / 真构建。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("CRATIX_ENTRY", None)
    return env


def _run(cwd: Path, *args: str):
    return subprocess.run(
        [sys.executable, "-m", "cratix", *args],
        cwd=str(cwd), env=_env(), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120,
    )


class ConfigGateTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cratix_gate_")
        self.proj = Path(self._tmp.name) / "proj"
        (self.proj / "pkg").mkdir(parents=True)
        (self.proj / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (self.proj / "pkg" / "app.py").write_text("def main():\n    return 0\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def _config(self, body: str) -> None:
        (self.proj / "cratix.toml").write_text(body, encoding="utf-8")

    def test_strict_aot_with_pyc_backend_is_usage_error(self):
        self._config(
            '[project]\nname = "g"\nversion = "0.1.0"\nentry = "pkg.app:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n'
        )
        proc = _run(self.proj, "build", "--config", "cratix.toml", "--strict-aot")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 3, out[-800:])
        self.assertIn("--backend aot", out)
        self.assertNotIn("构建完成", out)

    def test_unknown_key_typo_fails_before_build(self):
        self._config(
            '[project]\nname = "g"\nversion = "0.1.0"\nentry = "pkg.app:main"\n\n'
            '[build]\ntarget = ["onedir"]\n'
        )
        proc = _run(self.proj, "info", "--config", "cratix.toml")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 3, out[-800:])
        self.assertIn("你是不是想写", out)
        self.assertIn("targets", out)

    def test_cratix_config_env_works_from_any_cwd(self):
        self._config(
            '[project]\nname = "envg"\nversion = "0.1.0"\nentry = "pkg.app:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n'
        )
        env = _env()
        env['CRATIX_CONFIG'] = str(self.proj / 'cratix.toml')
        with tempfile.TemporaryDirectory(prefix='cratix_elsewhere_') as tmp:
            proc = subprocess.run(
                [sys.executable, '-m', 'cratix', 'info'],
                cwd=tmp, env=env, capture_output=True, text=True,
                encoding='utf-8', errors='replace', timeout=300,
            )
        out = (proc.stdout or '') + (proc.stderr or '')
        self.assertEqual(proc.returncode, 0, out[-800:])
        self.assertIn('配置文件', out)
        self.assertIn('envg', out)

    def test_info_shows_include_files(self):
        self._config(
            '[project]\nname = "infof"\nversion = "0.1.0"\nentry = "pkg.app:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[payload]\ninclude_files = ["app/*.txt"]\n'
        )
        proc = subprocess.run(
            [sys.executable, '-m', 'cratix', 'info'],
            cwd=str(self.proj), env=_env(), capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=300,
        )
        out = (proc.stdout or '') + (proc.stderr or '')
        self.assertEqual(proc.returncode, 0, out[-800:])
        self.assertIn('数据文件', out)
        self.assertIn('app/*.txt', out)
        self.assertIn('site 根', out)

    def test_unknown_key_warning_is_printed(self):
        self._config(
            '[project]\nname = "g"\nversion = "0.1.0"\ndescription = "hello"\nentry = "pkg.app:main"\n'
        )
        proc = _run(self.proj, "info", "--config", "cratix.toml")
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-800:])
        self.assertIn("description", out)
        self.assertIn("已忽略", out)


if __name__ == "__main__":
    unittest.main()
