"""控制台 UTF-8：中文/emoji 的 stdout / stderr / argv / stdin。

stub 设了 PYTHONUTF8=1 / PYTHONIOENCODING=utf-8（外加 CommandLineToArgvW + PyUnicode_FromWideChar），
但一直没测过“真的打出来是 UTF-8”。这里用**字节流**验证（不让 PowerShell 重新编码）。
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
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


APP = textwrap.dedent("""
    import sys


    def main():
        line = sys.stdin.readline().rstrip('\\n')
        sys.stdout.write('args=' + repr(sys.argv[1:]) + '\\n')
        sys.stdout.write('stdin=' + line + '\\n')
        print('中文标准输出 ✅')
        sys.stderr.write('中文错误输出 🚀\\n')
        return 0
""")


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ConsoleUnicodeTest(unittest.TestCase):

    def test_utf8_io_and_argv(self):
        with tempfile.TemporaryDirectory(prefix="cratix_unicode_io_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "uio"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = next((proj / "build").rglob("uio_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            p = subprocess.run(
                [str(exe), "中文", "🚀"],
                input="你好\n".encode("utf-8"),
                capture_output=True, env=run_env, timeout=300,
            )
            stdout = p.stdout.decode("utf-8")
            stderr = p.stderr.decode("utf-8")
            self.assertEqual(p.returncode, 0, stdout + stderr)
            self.assertIn("args=['中文', '🚀']", stdout)
            self.assertIn("stdin=你好", stdout)
            self.assertIn("中文标准输出 ✅", stdout)
            self.assertIn("中文错误输出 🚀", stderr)


if __name__ == "__main__":
    unittest.main()
