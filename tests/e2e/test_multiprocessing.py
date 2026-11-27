"""冻结产物里的 multiprocessing（Windows spawn）。

历史 bug：`sys.frozen=True` 时 stdlib 用 `[sys.executable, "--multiprocessing-fork", k=v...]`
调起子进程 —— 产物会**再跑一遍应用入口** -> Pool/Process 递归爆开（实测差点把机器打满）。
现在引导模块认出这个参数，直接交给 `multiprocessing.freeze_support()`。
"""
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


APP = (
    "import multiprocessing as mp\n"
    "\n"
    "\n"
    "def worker(n):\n"
    "    return n * n\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('parent-start', flush=True)\n"
    "    with mp.get_context('spawn').Pool(1) as pool:\n"
    "        print('result=' + str(pool.map(worker, [3])[0]), flush=True)\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class MultiprocessingTest(unittest.TestCase):

    def test_spawn_pool_works_in_frozen_product(self):
        with tempfile.TemporaryDirectory(prefix="cratix_mp_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "mpd"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            exe = next((proj / "build").rglob("mpd_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True,
                                 text=True, encoding="utf-8", errors="replace", timeout=180)
            stdout = run.stdout or ""
            self.assertEqual(run.returncode, 0, stdout + (run.stderr or ""))
            self.assertIn("parent-start", stdout)
            self.assertIn("result=9", stdout)


if __name__ == "__main__":
    unittest.main()
