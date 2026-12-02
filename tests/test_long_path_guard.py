"""产物路径超过 Windows MAX_PATH 时的行为（#457）。

以前只**警告** ✅，然后继续往下跑 ✅ -> MSVC 在长路径工作目录里编 stub ✅，
报出一句完全不相干的 `The current directory is invalid.` ✅ —— 用户既看不懂 ✅，还白等 20 多秒 ✅。

现在**立刻停**（0.4 s ✅）并给出可执行的建议 ✅：产物路径 ✅ / 缩短 name 或 version ✅ / 换短路径 ✅。

**放在快档** ✅：这条不编 C（构建在很早的阶段就中止 ✅），跑完约 1 s ✅。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class LongArtifactPathTest(unittest.TestCase):

    def test_build_fails_fast_with_clear_message(self):
        with tempfile.TemporaryDirectory(prefix="cratix_longpath_") as tmp:
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            base = Path(tmp)
            init = subprocess.run(
                [sys.executable, "-m", "cratix", "init", "demo"],
                cwd=str(base), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            self.assertEqual(init.returncode, 0, (init.stdout or "") + (init.stderr or ""))
            project = base / "demo"
            config = project / "cratix.toml"
            text = config.read_text(encoding="utf-8")
            text = text.replace('backend = "pyc"', 'backend = "aot"')
            text = text.replace('name = "demo"', 'name = "' + "d" * 200 + '"', 1)
            config.write_text(text, encoding="utf-8")

            started = time.perf_counter()
            build = subprocess.run(
                [sys.executable, "-m", "cratix", "build"],
                cwd=str(project), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=600,
            )
            elapsed = time.perf_counter() - started
            blob = (build.stdout or "") + (build.stderr or "")
            self.assertEqual(build.returncode, 1, blob[-1200:])
            self.assertIn("MAX_PATH", blob, blob[-1200:])
            self.assertIn("产物路径", blob, blob[-1200:])
            # **必须早停**：以前要等 20 多秒才冒出无关的 MSVC 错误
            self.assertLess(elapsed, 20.0, "长路径检查应当在很早的阶段中止（实测 %.1f s）" % elapsed)
            # **不能真的去编译**：没有载荷/编译阶段的输出
            self.assertNotIn("[payload]", blob, blob[-1200:])


if __name__ == "__main__":
    unittest.main()
