"""裁剪表真的生效：载荷里没有 wave，产物导入 wave 失败。

背景：`apply_policy` 曾经在“收集之后”才生效（#237）-> exclude_* 被静默忽略。
这条用例从**载荷字节**（exe 本身就是 zip）和**运行期**两头验证。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

try:
    import pluggy  # noqa: F401
    HAVE_PLUGGY = True
except Exception:  # noqa: BLE001
    HAVE_PLUGGY = False

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


APP = (
    "import wave\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('wave=' + str(wave.__name__))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class PayloadTrimTest(unittest.TestCase):

    def test_exclude_stdlib_removes_module_from_payload(self):
        with tempfile.TemporaryDirectory(prefix="cratix_trim_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "trim"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\nexclude_stdlib = ["wave"]\n',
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
            self.assertIn("被裁剪表排除", out)
            exe = next((proj / "build").rglob("trim_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            with zipfile.ZipFile(exe) as zf:
                names = zf.namelist()
            self.assertFalse([n for n in names if n == "wave.pyc" or n.startswith("wave/")],
                             "wave 应该被裁剪表排除")

            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(run.returncode, 3, (run.stdout or "") + (run.stderr or ""))
            self.assertIn("wave", (run.stderr or ""))


    @unittest.skipUnless(HAVE_PLUGGY, "需要 pluggy")
    def test_exclude_packages_and_stdlib_extensions(self):
        """`exclude_packages`（第三方整体）与 `exclude_stdlib_extensions`（C 扩展）也要真生效。"""
        # **分开两个模块**：main 在模块级 import pluggy（必然失败），csv 用法不能跟它同模块。
        app = (
            "import pluggy\n"
            "\n"
            "\n"
            "def main():\n"
            "    import app.ssluser  # 只为让依赖闭包把 ssluser 收进来（不执行）\n"
            "    print('pluggy=' + str(pluggy.__name__))\n"
            "    return 0\n"
        )
        ssl_app = (
            "import ssl\n"
            "\n"
            "\n"
            "def use_ssl():\n"
            "    print('ssl=' + str(ssl.__name__))\n"
            "    return 0\n"
        )
        with tempfile.TemporaryDirectory(prefix="cratix_trim2_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(app, encoding="utf-8")
            (proj / "app" / "ssluser.py").write_text(ssl_app, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "trim2"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\nexclude_packages = ["pluggy"]\nexclude_stdlib_extensions = ["_ssl"]\n',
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
            exe = next((proj / "build").rglob("trim2_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            with zipfile.ZipFile(exe) as zf:
                names = zf.namelist()
            self.assertFalse([n for n in names if n.startswith("pluggy/")], "pluggy 应被 exclude_packages 排除")
            self.assertNotIn("extstd/_ssl.pyd", names, "_ssl 应被 exclude_stdlib_extensions 排除")

            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            first = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(first.returncode, 3, (first.stdout or "") + (first.stderr or ""))
            self.assertIn("pluggy", first.stderr or "")

            ssl_env = dict(run_env)
            ssl_env["CRATIX_ENTRY"] = "app.ssluser:use_ssl"
            second = subprocess.run([str(exe)], env=ssl_env, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(second.returncode, 3, (second.stdout or "") + (second.stderr or ""))
            self.assertIn("_ssl", second.stderr or "")


    def test_native_in_package_override_auto_adds_interpreter(self):
        """`native_in_package` 覆盖不能把解释器本体甩掉（否则产物起不来）：自动补回 + 警告。"""
        with tempfile.TemporaryDirectory(prefix="cratix_native_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(
                "def main():\n    print('native-ok')\n    return 0\n", encoding="utf-8"
            )
            (proj / "cratix.toml").write_text(
                '[project]\nname = "nat"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\nnative_in_package = ["zlib1.dll"]\n',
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
            self.assertIn("native_in_package 缺少必需的原生库", out)
            exe = next((proj / "build").rglob("nat_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            ver = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
            with zipfile.ZipFile(exe) as zf:
                names = zf.namelist()
            self.assertIn(f"native/{ver}", names, "解释器本体必须被自动补回")
            self.assertIn("native/python3.dll", names)
            self.assertIn("native/zlib1.dll", names)

            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(run.returncode, 0, (run.stdout or "") + (run.stderr or ""))
            self.assertIn("native-ok", run.stdout or "")


    def test_exclude_modules_can_trim_subpackage(self):
        """`exclude_modules = ["pkg.tests"]`：包内子目录也能裁（旧口径只认顶层名）。"""
        with tempfile.TemporaryDirectory(prefix="cratix_submod_") as tmp:
            root = Path(tmp)
            site = root / "site"
            (site / "demopkg" / "tests").mkdir(parents=True)
            (site / "demopkg" / "__init__.py").write_text("VALUE = 'demo'\n", encoding="utf-8")
            (site / "demopkg" / "core.py").write_text("CORE = 'core'\n", encoding="utf-8")
            (site / "demopkg" / "tests" / "__init__.py").write_text("", encoding="utf-8")
            (site / "demopkg" / "tests" / "test_x.py").write_text("def test_x():\n    return 1\n", encoding="utf-8")
            proj = root / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(
                "import demopkg\n\n\ndef main():\n    print('demo=' + demopkg.VALUE)\n    return 0\n\n"
                "\ndef use_tests():\n    import demopkg.tests\n\n    print('tests=' + str(demopkg.tests))\n    return 0\n",
                encoding="utf-8",
            )
            (proj / "cratix.toml").write_text(
                '[project]\nname = "sm"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\nexclude_modules = ["demopkg.tests"]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["CRATIX_SITE_PACKAGES"] = str(site)
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1800,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = next((proj / "build").rglob("sm_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            with zipfile.ZipFile(exe) as zf:
                names = zf.namelist()
            self.assertIn("demopkg/__init__.pyc", names)
            self.assertIn("demopkg/core.pyc", names)
            self.assertFalse([n for n in names if n.startswith("demopkg/tests/")], "demopkg.tests 应被裁掉")

            run_env = dict(env)
            for key in ("PYTHONPATH", "CRATIX_SITE_PACKAGES"):
                run_env.pop(key, None)
            ok = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(ok.returncode, 0, (ok.stdout or "") + (ok.stderr or ""))
            self.assertIn("demo=demo", ok.stdout or "")

            bad_env = dict(run_env)
            bad_env["CRATIX_ENTRY"] = "app.main:use_tests"
            bad = subprocess.run([str(exe)], env=bad_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(bad.returncode, 4, (bad.stdout or "") + (bad.stderr or ""))
            self.assertIn("No module named 'demopkg.tests'", bad.stderr or "")


if __name__ == "__main__":
    unittest.main()
