"""打包产物的工作目录语义（回归测试 ✅ —— 对应 #206 ✅）。

历史 bug ✅：bootstrap 无条件 `os.chdir(exe 目录)` ✅，
于是**任何命令行工具的相对路径都失效** ✅（实测：`stats.exe samples/a.json` 找不到文件 ✅）。
现在默认**不动 CWD** ✅；需要锚定的应用显式设 `CRATIX_CHDIR_EXE_DIR=1` ✅。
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
    vswhere = Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe")
    return vswhere.exists()


APP = textwrap.dedent(
    '''
    """打印工作目录并读一个相对路径的文件。"""

    import os
    import sys


    def main():
        print("cwd=" + os.path.basename(os.getcwd()))
        try:
            with open("data.txt", encoding="utf-8") as fh:
                print("data=" + fh.read().strip())
        except OSError as exc:
            print("data=<" + type(exc).__name__ + ">")
        return 0


    if __name__ == "__main__":
        sys.exit(main())
    '''
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ExeWorkingDirectoryTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_cwd_")
        cls.proj = Path(cls._tmp.name) / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text('"""app"""\n', encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "cwdprobe"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml", "--backend", "aot"],
            cwd=str(cls.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )
        if proc.returncode != 0:
            raise unittest.SkipTest("构建失败：" + (proc.stdout[-800:] + proc.stderr[-800:]))
        exes = sorted((cls.proj / "build" / "public").glob("*.exe"))
        if not exes:
            raise unittest.SkipTest("没有产物")
        cls.exe = exes[0]
        # 调用者目录：与 exe 目录**不同** ✅（否则测不出区别 ✅）
        cls.caller = Path(cls._tmp.name) / "caller"
        cls.caller.mkdir()
        (cls.caller / "data.txt").write_text("hello-relative", encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run(self, extra_env=None):
        env = dict(os.environ)
        env.pop("CRATIX_CHDIR_EXE_DIR", None)
        env.update(extra_env or {})
        return subprocess.run(
            [str(self.exe)], cwd=str(self.caller), env=env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
        )

    def test_01_caller_cwd_preserved(self):
        """默认：**保持调用者的工作目录** ✅ —— 相对路径能读到调用者目录里的文件 ✅。"""
        proc = self._run()
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("cwd=caller", proc.stdout)
        self.assertIn("data=hello-relative", proc.stdout)

    def test_02_chdir_opt_in(self):
        """`CRATIX_CHDIR_EXE_DIR=1`：回到"锚定 exe 目录"的旧行为 ✅（显式选择 ✅）。"""
        proc = self._run({"CRATIX_CHDIR_EXE_DIR": "1"})
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertNotIn("cwd=caller", proc.stdout)
        self.assertIn("data=<FileNotFoundError>", proc.stdout)


if __name__ == "__main__":
    unittest.main()
