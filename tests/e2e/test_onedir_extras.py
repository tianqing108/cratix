"""onedir + 第三方元数据/资源/入口点 + **搬走目录**后仍能跑。

onedir 形态里载荷是 exe 旁边的 payload.zip；这里同时验证：
1. importlib.metadata.version / importlib.resources / entry_points 都从 payload.zip 工作；
2. 整个 onedir 目录搬到别处（相对路径解析）后照常运行；
3. cratix verify --exe 能验 onedir 里的 exe。
"""
from __future__ import annotations

import os
import shutil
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
    "import importlib.metadata as md\n"
    "import importlib.resources as res\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('version=' + md.version('pluginpkg'))\n"
    "    print('data=' + res.files('pluginpkg').joinpath('data.txt').read_text(encoding='utf-8').strip())\n"
    "    ep = next(iter(md.entry_points(group='myapp.plugins').select(name='demo')))\n"
    "    print('hook=' + str(ep.load()()))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class OnedirExtrasTest(unittest.TestCase):

    def test_onedir_metadata_resources_entrypoints_and_relocation(self):
        with tempfile.TemporaryDirectory(prefix="cratix_onedir_") as tmp:
            root = Path(tmp)
            site = root / "site"
            (site / "pluginpkg").mkdir(parents=True)
            (site / "pluginpkg" / "__init__.py").write_text(
                "def hook():\n    return 'onedir-hook'\n", encoding="utf-8")
            (site / "pluginpkg" / "data.txt").write_text("onedir-data\n", encoding="utf-8")
            info = site / "pluginpkg-1.0.dist-info"
            info.mkdir()
            (info / "METADATA").write_text(
                "Metadata-Version: 2.1\nName: pluginpkg\nVersion: 1.0\n", encoding="utf-8")
            (info / "entry_points.txt").write_text(
                "[myapp.plugins]\ndemo = pluginpkg:hook\n", encoding="utf-8")
            proj = root / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "odx"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onedir"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\ninclude_modules = ["pluginpkg"]\n',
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
            onedir = next((proj / "build" / "public").glob("odx_0.1.0"), None)
            self.assertIsNotNone(onedir, "没找到 onedir 目录")
            self.assertTrue((onedir / "odx.exe").is_file())
            self.assertTrue((onedir / "payload.zip").is_file())
            # **onedir 也要在 report 里给出自己的体积**（以前只有聚合的 exe_bytes）
            import json as _json

            _rep = _json.loads((proj / "build" / "cratix" / "report.json").read_text(encoding="utf-8"))
            _arts = _rep.get("artifacts") or []
            self.assertEqual(len(_arts), 1)
            self.assertEqual(_arts[0]["path"], str(onedir))
            self.assertGreater(_arts[0]["bytes"], 0)
            # **report.json 的字段是 CI 契约**：README 里文档化过的 key 不能悄悄消失
            required = {
                "product", "version", "exe", "exe_bytes", "exe_sha256", "targets", "artifacts",
                "entry_count", "planned_modules", "compiled_modules", "fallback_modules",
                "compiler_class", "aot_modules", "pyc_modules", "aot", "strict_aot",
                "bootstrap_backend", "compile_failures", "probe_failures", "missing_tops",
                "empty_include_patterns", "project_data_files", "third_party_tops",
                "timings", "total_seconds",
            }
            self.assertEqual(required - set(_rep), set())

            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run_env.pop("CRATIX_SITE_PACKAGES", None)
            moved = root / "moved"
            shutil.copytree(onedir, moved)
            run = subprocess.run([str(moved / "odx.exe")], cwd=str(root), env=run_env,
                                 capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=300)
            stdout = run.stdout or ""
            self.assertEqual(run.returncode, 0, stdout + (run.stderr or ""))
            self.assertIn("version=1.0", stdout)
            self.assertIn("data=onedir-data", stdout)
            self.assertIn("hook=onedir-hook", stdout)

            verify = subprocess.run(
                # **直接给 onedir 目录**（用户/CI 的自然写法）：应自动选目录里的 exe
                [sys.executable, "-m", "cratix", "verify", "--exe", str(moved)],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            vout = (verify.stdout or "") + (verify.stderr or "")
            self.assertEqual(verify.returncode, 0, vout[-1200:])
            # 默认冒烟必须明确提示“不是应用真实入口”
            self.assertIn("默认只跑启动冒烟", vout)


if __name__ == "__main__":
    unittest.main()
