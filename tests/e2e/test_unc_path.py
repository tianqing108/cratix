"""UNC 路径构建：cmd 的 `cd` 不支持 UNC（会报 CMD does not support UNC paths）。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


def _unc(path: Path) -> Path:
    """把本地盘符路径换成 `\\\\localhost\\C$\\...`（需要管理员共享可用）。"""
    text = str(path.resolve())
    drive = text[:2]
    if drive[1] != ":":
        raise unittest.SkipTest("路径不在盘符上")
    return Path("\\\\localhost\\" + drive[0] + "$" + text[2:])


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class UncPathBuildTest(unittest.TestCase):

    def test_build_and_run_over_unc(self):
        try:
            shared = list(Path("\\\\localhost\\C$\\").iterdir())[:1]
        except OSError as exc:
            self.skipTest("管理员共享不可用：" + str(exc))
        with tempfile.TemporaryDirectory(prefix="cratix_unc_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text("def main():\n    print('unc-ok')\n    return 0\n", encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "un"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            unc_proj = _unc(proj)
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", str(unc_proj / "cratix.toml")],
                cwd=str(Path(tmp)), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = proj / "build" / "public" / "un_0.1.0.exe"
            self.assertTrue(exe.is_file(), "UNC 构建应产出 exe")

            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(_unc(exe))], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(run.returncode, 0, (run.stdout or "") + (run.stderr or ""))
            self.assertIn("unc-ok", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
