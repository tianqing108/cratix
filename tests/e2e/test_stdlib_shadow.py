"""项目模块与标准库同名：**构建期就该失败**，而不是产物启动才崩。

实测两种坏法：
1. 项目根 `json.py`：被标准库包 `json/` 盖住，项目模块永远用不上；
2. 项目根 `json/` 包：载荷里**覆盖**标准库条目 -> 连 bootstrap 的 json.loads 都没了
   -> 产物 "bootstrap 装载失败"（退出码 2，启动即崩）。

另外：`python -m cratix` 从项目根运行时，cwd 在 sys.path[0] 上，
项目里的 json.py 会把**构建工具自己**的 `import json` 搞崩（AttributeError）；
这个测试同时在守 sys.path 消毒。
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

TOML = (
    '[project]\nname = "{name}"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
    '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
    '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n'
)


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


def _env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("CRATIX_ENTRY", None)
    env["CRATIX_NO_ERRORBOX"] = "1"
    return env


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StdlibShadowTest(unittest.TestCase):

    def _run_build(self, proj: Path):
        return subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(proj), env=_env(), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=600,
        )

    def _write_app(self, proj: Path, main_src: str, name: str) -> None:
        (proj / "app").mkdir(parents=True, exist_ok=True)
        (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (proj / "app" / "main.py").write_text(main_src, encoding="utf-8")
        (proj / "cratix.toml").write_text(TOML.format(name=name), encoding="utf-8")

    def test_01_top_level_stdlib_name_fails_fast(self):
        main_src = "import json\n\ndef main():\n    print(json.dumps({'a': 1}))\n    return 0\n"
        for kind in ("module", "package"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory(prefix="cratix_shadow_") as tmp:
                proj = Path(tmp) / "proj"
                proj.mkdir()
                self._write_app(proj, main_src, "shadow")
                if kind == "module":
                    (proj / "json.py").write_text('MARKER = "LOCAL"\n', encoding="utf-8")
                else:
                    (proj / "json").mkdir()
                    (proj / "json" / "__init__.py").write_text('MARKER = "LOCAL"\n', encoding="utf-8")
                proc = self._run_build(proj)
                out = (proc.stdout or "") + (proc.stderr or "")
                # 旧的坏现象：构建工具自己崩（AttributeError）/ 产物启动才崩
                self.assertEqual(proc.returncode, 1, out[-1500:])
                self.assertIn("与标准库同名", out)
                self.assertIn("json", out)
                self.assertNotIn("AttributeError", out)
                self.assertNotIn("Traceback", out)
                self.assertFalse(next((proj / "build").glob("public/*.exe"), None), "不该产出 exe")

    def test_02_same_name_inside_package_is_allowed(self):
        main_src = textwrap.dedent("""
            import json

            from .json import VALUE


            def main():
                print('nested=' + VALUE)
                print('stdlib=' + json.dumps({'a': 1}))
                return 0
        """)
        with tempfile.TemporaryDirectory(prefix="cratix_nested_") as tmp:
            proj = Path(tmp) / "proj"
            proj.mkdir()
            self._write_app(proj, main_src, "nested")
            (proj / "app" / "json.py").write_text('VALUE = "NESTED-OK"\n', encoding="utf-8")
            proc = self._run_build(proj)
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-1500:])
            exe = next((proj / "build").rglob("nested_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run = subprocess.run([str(exe)], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace",
                                 env=_env(), timeout=300)
            stdout = run.stdout or ""
            self.assertEqual(run.returncode, 0, stdout + (run.stderr or ""))
            self.assertIn("nested=NESTED-OK", stdout)
            self.assertIn('stdlib={"a": 1}', stdout)


if __name__ == "__main__":
    unittest.main()
