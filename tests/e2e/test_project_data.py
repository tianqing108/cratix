"""`[payload] include_files`：项目里的数据文件（模板/词表等）也要进载荷。

应用常见写法：`Path(__file__).with_name("data.txt")` —— 以前项目数据文件根本不进载荷，
产物启动就 FileNotFoundError。
"""
from __future__ import annotations

import json
import os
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
    "import json\n"
    "from pathlib import Path\n"
    "\n"
    "\n"
    "DATA = (Path(__file__).with_name('data.txt')).read_text(encoding='utf-8').strip()\n"
    "TPL = json.loads((Path(__file__).with_name('template.json')).read_text(encoding='utf-8'))\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('data=' + DATA)\n"
    "    print('tpl=' + TPL['name'])\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ProjectDataTest(unittest.TestCase):

    def test_data_files_are_packaged(self):
        with tempfile.TemporaryDirectory(prefix="cratix_pdata_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "app" / "data.txt").write_text("project-data\n", encoding="utf-8")
            (proj / "app" / "template.json").write_text('{"name": "tpl-ok"}', encoding="utf-8")
            (proj / "app" / "ignored.bin").write_bytes(b"never-packaged")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "pdata"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n'
                '[payload]\ninclude_files = ["app/*.txt", "app/*.json"]\n',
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
            report = json.loads((proj / "build" / "cratix" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report.get("project_data_files"), ["app/data.txt", "app/template.json"])
            exe = next((proj / "build").rglob("pdata_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=300)
            stdout = run.stdout or ""
            self.assertEqual(run.returncode, 0, stdout + (run.stderr or ""))
            self.assertIn("data=project-data", stdout)
            self.assertIn("tpl=tpl-ok", stdout)


if __name__ == "__main__":
    unittest.main()
