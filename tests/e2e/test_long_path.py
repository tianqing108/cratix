"""长路径（>260）构建：必须**立刻停下**并给出可执行建议（#457）。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class LongPathBuildTest(unittest.TestCase):

    def test_long_path_fails_fast_with_actionable_message(self):
        """**旧的期望是"能构建出来 + 警告"**（`WinError 206` 提示）✅。

        实测那条路根本没走通 ✅：MSVC 在长路径工作目录里编 stub ✅ 会报
        `The current directory is invalid.` ✅ —— 用户看不懂 ✅，还白等 20 多秒 ✅。
        所以 #457 改成**早停** ✅：这条测试跟着改成断言"早停 + 建议 + 不产出" ✅。
        """
        with tempfile.TemporaryDirectory(prefix="cratix_long_") as tmp:
            base = Path(tmp)
            deep = base
            for i in range(12):
                deep = deep / ("segment_%02d_padding" % i)
            proj = deep / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text("def main():\n    return 0\n", encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "lp"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            exe = proj / "build" / "public" / "lp_0.1.0.exe"
            self.assertGreater(len(str(exe)), 260, "这条用例需要真的超过 MAX_PATH")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            started = time.perf_counter()
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", str(proj / "cratix.toml")],
                cwd=str(base), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            elapsed = time.perf_counter() - started
            out = (proc.stdout or "") + (proc.stderr or "")
            # **早停**：退出码 1 + 三条信息（长度 / 产物路径 / 怎么办）
            self.assertEqual(proc.returncode, 1, out[-1500:])
            self.assertIn("超过 Windows MAX_PATH", out)
            self.assertIn("产物路径：", out)
            self.assertIn("缩短", out)
            # **不要真的去编译/写载荷**（以前会跑 20 多秒）
            self.assertNotIn("[payload]", out, out[-1200:])
            self.assertLess(elapsed, 30.0, "长路径检查应当在很早的阶段中止（实测 %.1f s）" % elapsed)
            # **而且不能留下半个产物**
            self.assertFalse(exe.is_file(), "长路径时不该产出 exe")


if __name__ == "__main__":
    unittest.main()
