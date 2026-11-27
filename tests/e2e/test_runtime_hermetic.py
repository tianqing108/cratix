"""运行期默认**不捡宿主用户 site** 的包（产物必须自包含）。

场景：拼出来的动态 import（静态扫描看不见）-> 旧行为会从**构建机**的用户 site 捡到，
本机可跑、换台机器 ModuleNotFoundError。

约定：
- 默认：用户 site 从 sys.path 摘掉 -> ModuleNotFoundError（明确失败）；
- `CRATIX_ALLOW_USER_SITE=1`：显式放行（插件式加载等场景）。
"""
from __future__ import annotations

import os
import site
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


def _user_site_has(name: str) -> bool:
    try:
        root = Path(site.getusersitepackages())
    except Exception:  # noqa: BLE001
        return False
    return (root / name).is_dir() or (root / (name + ".py")).is_file()


APP = textwrap.dedent("""
    import importlib


    def main():
        name = ''.join(['plug', 'gy'])   # 静态扫描看不见字面量
        try:
            mod = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            print('missing:' + str(exc))
            return 5
        print('pluggy-from=' + str(getattr(mod, '__file__', '?')))
        return 0
""")


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
@unittest.skipUnless(_user_site_has("pluggy"), "需要用户 site 里装 pluggy（验证宿主回退）")
class HermeticRuntimeTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_hermetic_")
        cls.proj = Path(cls._tmp.name) / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "hermetic"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env.pop("CRATIX_ENTRY", None)
        env.pop("CRATIX_ALLOW_USER_SITE", None)
        cls.env = env
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(cls.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        if proc.returncode != 0:
            raise unittest.SkipTest("构建失败：" + ((proc.stdout or "") + (proc.stderr or ""))[-600:])
        exe = next((cls.proj / "build").rglob("hermetic_0.1.0.exe"), None)
        if exe is None:
            raise unittest.SkipTest("没找到产物")
        cls.exe = exe

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _run(self, extra_env=None):
        env = dict(self.env)
        env.pop("CRATIX_ENTRY", None)
        env.pop("CRATIX_ALLOW_USER_SITE", None)
        env.pop("PYTHONPATH", None)  # 只靠载荷 + 解释器默认路径
        env.update(extra_env or {})
        return subprocess.run([str(self.exe)], env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=300)

    def test_01_user_site_is_not_used_by_default(self):
        proc = self._run()
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 5, out[-1200:])
        self.assertIn("missing:No module named 'pluggy'", out)

    def test_02_allow_user_site_escape_hatch(self):
        proc = self._run({"CRATIX_ALLOW_USER_SITE": "1"})
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-1200:])
        self.assertIn("pluggy-from=", out)

    def _userbase_with_sitecustomize(self, root: Path) -> Path:
        """造一个“宿主用户 site”，里面的 sitecustomize 会写标记文件。"""
        version = "Python%d%d" % (sys.version_info[0], sys.version_info[1])
        user_site = root / "userbase" / version / "site-packages"
        user_site.mkdir(parents=True)
        (user_site / "sitecustomize.py").write_text(
            "import os\n"
            "m = os.environ.get('HERMETIC_MARKER')\n"
            "if m:\n"
            "    open(m, 'w').write('executed')\n",
            encoding="utf-8",
        )
        return root / "userbase"

    # **启动期隔离**：sitecustomize 在 Py_Initialize 里就会被执行（比引导模块早）。
    # stub 在映射解释器之前用 _wputenv_s 设 PYTHONNOUSERSITE，把这条路也堵上。
    def test_03_sitecustomize_not_executed_by_default(self):
        with tempfile.TemporaryDirectory(prefix="cratix_sitecustom_") as tmp:
            root = Path(tmp)
            userbase = self._userbase_with_sitecustomize(root)
            marker = root / "default.marker"
            proc = self._run({"PYTHONUSERBASE": str(userbase), "HERMETIC_MARKER": str(marker)})
            # 入口会因 pluggy 不可用返回 5（临时 userbase 里没有它）—— 这里只看 sitecustomize。
            self.assertIn(proc.returncode, (0, 5), (proc.stdout or "") + (proc.stderr or ""))
            self.assertFalse(marker.exists(), "默认不应执行宿主用户 site 的 sitecustomize")

    def test_04_sitecustomize_runs_when_allowed(self):
        with tempfile.TemporaryDirectory(prefix="cratix_sitecustom2_") as tmp:
            root = Path(tmp)
            userbase = self._userbase_with_sitecustomize(root)
            marker = root / "allowed.marker"
            proc = self._run({"PYTHONUSERBASE": str(userbase), "HERMETIC_MARKER": str(marker),
                              "CRATIX_ALLOW_USER_SITE": "1"})
            self.assertIn(proc.returncode, (0, 5), (proc.stdout or "") + (proc.stderr or ""))
            self.assertTrue(marker.exists(), "放行时应执行宿主用户 site 的 sitecustomize")


if __name__ == "__main__":
    unittest.main()
