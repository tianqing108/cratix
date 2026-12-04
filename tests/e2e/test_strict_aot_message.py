"""严格 AOT 失败时的**可执行输出**（#466）。

以前：`--strict-aot` 失败只说"1 个函数回退"，然后打一行 **`包名 -> 没有可 AOT 化的函数`** ——
那是**空 `__init__.py`** 的噪声（它本来就没有函数），既不说明是**哪个函数**、也不说**为什么**，
用户只能再跑一次 `crft explain`。

现在：直接把回退的**函数名 + 原因**打出来（最多 10 条，白名单放行的跳过），
空的 `__init__.py` 不再出现在失败列表里。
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

APP_SOURCE = 'def _noop(fn):\n    return fn\n\n\n# decorated generator: still falls back (round 59 sample)\n@_noop\ndef gen(n):\n    for i in range(n):\n        yield i\n\n\ndef plain(x):\n    return x + 1\n\n\ndef main():\n    return sum(gen(3)) + plain(1)'

CONFIG = "[project]\nname = \"strictapp\"\nversion = \"0.1.0\"\nentry = \"strictapp.app:main\"\n\n[build]\ntargets = [\"onedir\"]\nconsole = true\n\n[compiler]\nbackend = \"aot\"\n"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StrictAotMessageTest(unittest.TestCase):

    def test_message_lists_function_and_reason(self):
        with tempfile.TemporaryDirectory(prefix="crft_strict_") as tmp:
            root = Path(tmp)
            pkg = root / "strictapp"
            pkg.mkdir()
            # 空 `__init__.py` —— 以前它会变成一行噪声
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "app.py").write_text(APP_SOURCE, encoding="utf-8")
            (root / "crft.toml").write_text(CONFIG, encoding="utf-8")

            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            proc = subprocess.run(
                [sys.executable, "-m", "crft", "build", "--strict-aot", "--compile-only"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 1, out[-2000:])
            self.assertIn("严格 AOT 失败", out, out[-2000:])
            # 1) 说出哪个函数、为什么
            self.assertIn("strictapp.app.gen", out, "没列出回退函数名：" + out[-800:])
            self.assertIn("生成器", out, "没给出回退原因：" + out[-800:])
            # 2) 空 __init__.py 不该出现在失败列表里
            self.assertNotIn("没有可 AOT 化的函数", out, "空的 __init__.py 又变成噪声了：" + out[-800:])
            # 3) 没回退的函数不该被列（plain / main 都是 AOT 的）
            self.assertNotIn("app.plain", out, out[-800:])
            self.assertNotIn("app.main", out, out[-800:])


if __name__ == "__main__":
    unittest.main()
