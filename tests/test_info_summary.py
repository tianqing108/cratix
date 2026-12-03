"""`cratix info` 的“上次构建”段：报问题时先把上一轮结果摆出来。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


class InfoSummaryTest(unittest.TestCase):

    def _project(self, root: Path) -> Path:
        cfg_path = root / "cratix.toml"
        cfg_path.write_text(
            '[project]\nname = "inf"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        return cfg_path

    def _run(self, cwd: Path, cfg_path: Path) -> str:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "info", "--config", str(cfg_path)],
            cwd=str(cwd), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out)
        return out

    def test_shows_last_build_summary(self):
        with tempfile.TemporaryDirectory(prefix="cratix_info_") as tmp:
            root = Path(tmp)
            cfg_path = self._project(root)
            report_dir = root / "build" / "cratix"
            report_dir.mkdir(parents=True)
            report = {
                "artifacts": [{"path": str(root / "build" / "public" / "inf_0.1.0.exe"), "bytes": 2048}],
                "aot": {"coverage": {"functions_total": 4, "functions_aot": 3, "functions_fallback": 1, "ratio": 0.75}},
                "missing_tops": ["nope_pkg"],
                "empty_include_patterns": ["app/none-*.txt"],
            }
            (report_dir / "report.json").write_text(json.dumps(report), encoding="utf-8")
            out = self._run(root, cfg_path)
            self.assertIn("上次构建", out)
            self.assertIn("inf_0.1.0.exe", out)
            self.assertIn("2 KB", out)
            self.assertIn("AOT 3 / 回退 1 = 0.750", out)
            self.assertIn("缺失第三方模块：nope_pkg", out)
            self.assertIn("空 include_files 模式：app/none-*.txt", out)
            # **会编进 exe 的开关要能直接看到**（#486）：光有 console 不够。            self.assertIn("UAC     ：普通权限（asInvoker）", out)            self.assertIn("图标    ：（默认图标）", out)
    def test_says_no_build_yet(self):
        with tempfile.TemporaryDirectory(prefix="cratix_info2_") as tmp:
            root = Path(tmp)
            cfg_path = self._project(root)
            out = self._run(root, cfg_path)
            self.assertIn("上次构建", out)
            self.assertIn("还没有构建", out)


if __name__ == "__main__":
    unittest.main()
