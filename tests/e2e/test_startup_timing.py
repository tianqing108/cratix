"""启动耗时诊断 ✅：`CRATIX_STARTUP_TIMING=1` 打出各阶段 ✅；不设就安静 ✅。"""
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
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


PROJECT = {
    "app/__init__.py": "",
    "app/main.py": "def main():\n    print(\"timing-ok\")\n    return 0\n",
    "cratix.toml": (
        '[project]\nname = "timing"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
        '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
        '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n'
    ),
}


def _build(root: Path) -> Path:
    for rel, text in PROJECT.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
        cwd=str(root), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=1800,
    )
    blob = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, blob[-1500:]
    exe = next((root / "build").rglob("timing_0.1.0.exe"), None)
    assert exe is not None, "没找到产物"
    return exe


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StartupTimingTest(unittest.TestCase):

    def test_timing_env_switch(self):
        with tempfile.TemporaryDirectory(prefix="cratix_timing_") as tmp:
            root = Path(tmp)
            exe = _build(root)
            env = dict(os.environ)
            env.pop("PYTHONPATH", None)
            quiet = env.copy()
            quiet.pop("CRATIX_STARTUP_TIMING", None)
            run = subprocess.run([str(exe)], env=quiet, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("timing-ok", run.stdout)
            self.assertNotIn("[cratix] 启动", run.stderr)
            loud = env.copy()
            loud["CRATIX_STARTUP_TIMING"] = "1"
            run2 = subprocess.run([str(exe)], env=loud, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(run2.returncode, 0, run2.stdout + run2.stderr)
            self.assertIn("timing-ok", run2.stdout)
            self.assertIn("bootstrap 导入", run2.stderr)
            self.assertIn("引导完成", run2.stderr)


if __name__ == "__main__":
    unittest.main()
