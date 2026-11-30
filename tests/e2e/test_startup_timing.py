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
            # **stub 阶段也要在** ✅：这三行是定位"时间花在映射解释器 / 解释器初始化 / Python 层"的关键 ✅，
            # 旧实现有三个坑让它从来没打印过（g_timing 初值 -1 先 return / 走 cy_log 要 CRATIX_DEBUG / 写 stdout 而不是 stderr）。
            self.assertIn("启动 stub 映射解释器", run2.stderr)
            self.assertIn("启动 stub Py_InitializeEx", run2.stderr)
            self.assertIn("启动 stub 导入入口模块", run2.stderr)
            # 阶段数字要按时间递增（映射 < 初始化 < 入口返回）
            def _ms(label):
                for line in run2.stderr.splitlines():
                    if label in line:
                        return float(line.rsplit("ms", 1)[0].rsplit(None, 1)[-1])
                self.fail("没找到阶段：" + label)

            mapped = _ms("映射解释器")
            init = _ms("Py_InitializeEx")
            entry = _ms("导入入口模块")
            self.assertLess(mapped, init, "映射应该早于解释器初始化")
            self.assertLess(init, entry, "解释器初始化应该早于导入入口")
            self.assertLess(entry, 60000, "总启动耗时不该到一分钟量级")


if __name__ == "__main__":
    unittest.main()
