"""CLI 覆盖：`--include-module` / `--include-file` 必须真把东西塞进载荷。

典型场景：插件式动态导入（`importlib.import_module("pluggy")`）—— 静态扫描看不见，
要靠 `--include-module`；项目数据文件要靠 `--include-file`（config 版本已被 test_project_data 覆盖）。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


try:
    import pluggy  # noqa: F401
    HAVE_PLUGGY = True
except Exception:  # noqa: BLE001
    HAVE_PLUGGY = False


APP = (
    "import importlib\n"
    "import importlib.resources as res\n"
    "import os\n"
    "\n"
    "\n"
    "def main():\n"
    "    # **非字面量动态导入**：依赖扫描看不见（字面量 import_module 会被扫到）\n"
    "    name = os.environ.get('CRATIX_TEST_MODNAME', 'pluggy')\n"
    "    m = importlib.import_module(name)\n"
    "    print('dyn=' + m.__name__)\n"
    "    print('data=' + res.files('app').joinpath('extra.txt').read_text(encoding='utf-8').strip())\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
@unittest.skipUnless(HAVE_PLUGGY, "需要 pluggy")
class IncludeOverridesTest(unittest.TestCase):

    def test_cli_includes_add_module_and_file(self):
        with tempfile.TemporaryDirectory(prefix="cratix_inc_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "app" / "extra.txt").write_text("from-extra-file\n", encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "inc"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)

            def build(*extra):
                args = [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"]
                args.extend(extra)
                proc = subprocess.run(args, cwd=str(proj), env=env, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=1800)
                out = (proc.stdout or "") + (proc.stderr or "")
                self.assertEqual(proc.returncode, 0, out[-1500:])
                exe = next((proj / "build").rglob("inc_0.1.0.exe"), None)
                self.assertIsNotNone(exe, "没找到产物")
                return exe

            # 1) 不带覆盖：动态导入 + 数据文件都缺 -> 退出码 3
            bare = build()
            fail = subprocess.run([str(bare)], env=run_env, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=120)
            # 动态导入发生在 main() 里 -> 入口异常（4），不是导入期失败（3）
            self.assertEqual(fail.returncode, 4, (fail.stdout or "") + (fail.stderr or ""))
            self.assertIn("No module named 'pluggy'", fail.stderr or "")

            # 2) 带 CLI 覆盖：载荷里有 pluggy/ 与 app/extra.txt，运行成功
            exe = build("--include-module", "pluggy", "--include-file", "app/extra.txt")
            with zipfile.ZipFile(exe) as zf:
                names = zf.namelist()
            self.assertTrue([n for n in names if n.startswith("pluggy/")], "pluggy 应被 --include-module 收进载荷")
            self.assertIn("app/extra.txt", names, "app/extra.txt 应被 --include-file 收进载荷")

            ok = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=120)
            out = (ok.stdout or "") + (ok.stderr or "")
            self.assertEqual(ok.returncode, 0, out)
            self.assertIn("dyn=pluggy", ok.stdout or "")
            self.assertIn("data=from-extra-file", ok.stdout or "")


if __name__ == "__main__":
    unittest.main()
