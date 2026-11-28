"""`--jobs` / `CRATIX_JOBS` / `[build] jobs`：并发压缩路数。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _load(root: Path, jobs: int):
    sys.path.insert(0, str(SRC))
    from cratix.config import load_config
    cfg_path = root / "cratix.toml"
    cfg_path.write_text(
        '[project]\nname = "j"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
        '[build]\ntargets = ["onefile"]\nconsole = true\njobs = ' + str(jobs) + '\n\n'
        '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
        encoding="utf-8",
    )
    return load_config(cfg_path)


class JobsConfigTest(unittest.TestCase):

    def test_jobs_value_is_loaded(self):
        with tempfile.TemporaryDirectory(prefix="cratix_jobs_") as tmp:
            cfg = _load(Path(tmp), 2)
            self.assertEqual(cfg.jobs, 2)

    def test_negative_jobs_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="cratix_jobs2_") as tmp:
            with self.assertRaises(Exception) as ctx:
                _load(Path(tmp), -1)
            self.assertIn("jobs", str(ctx.exception))

    def test_write_payload_honours_workers(self):
        sys.path.insert(0, str(SRC))
        from cratix.packaging import payload

        import contextlib
        import io

        logs = io.StringIO()
        with tempfile.TemporaryDirectory(prefix="cratix_jobs3_") as tmp:
            root = Path(tmp)
            entries = {
                "entry.txt": b"app.main:main",
                "app/__init__.pyc": b"x" * 512,
                "app/main.pyc": b"y" * 1024,
            }
            # **日志走 StringIO** ✅：GBK 控制台打印带 ✅ 的日志会 UnicodeEncodeError ✅
            with contextlib.redirect_stdout(logs):
                payload.write_payload(
                    root / "payload.zip", entries, {"entry": "app.main:main"},
                    cache_dir=root / "zstdcache", workers=1,
                )
        self.assertIn("1 路并发", logs.getvalue())

    def test_invalid_env_is_usage_error(self):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env["CRATIX_JOBS"] = "abc"
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "examples/hello/cratix.toml"],
            cwd=str(ROOT), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 3, out)
        self.assertIn("CRATIX_JOBS", out)


if __name__ == "__main__":
    unittest.main()
