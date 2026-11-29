"""AOT 模块并发编译：`--jobs` 也管模块编译 ✅（结果与串行完全一致 ✅）。"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


def _write_project(root: Path) -> None:
    (root / "app").mkdir(parents=True)
    (root / "app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "app" / "main.py").write_text(
        "from app.one import add\n"
        "from app.two import mul\n"
        "\n"
        "def main():\n"
        "    print(\"sum=\" + str(add(2, 3)))\n"
        "    print(\"mul=\" + str(mul(4, 5)))\n"
        "    return 0\n",
        encoding="utf-8",
    )
    (root / "app" / "one.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "app" / "two.py").write_text("def mul(a, b):\n    return a * b\n", encoding="utf-8")
    (root / "cratix.toml").write_text(
        '[project]\nname = "par"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
        '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
        '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
        encoding="utf-8",
    )


def _build(root: Path, jobs: int) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml", "--jobs", str(jobs)],
        cwd=str(root), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=1800,
    )


def _run_product(root: Path) -> tuple[int, str]:
    exe = next((root / "build").rglob("par_0.1.0.exe"), None)
    assert exe is not None, "没找到产物"
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    run = subprocess.run([str(exe)], env=env, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=120)
    return run.returncode, (run.stdout or "") + (run.stderr or "")


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ParallelCompileTest(unittest.TestCase):

    def test_parallel_matches_serial(self):
        outputs = {}
        with tempfile.TemporaryDirectory(prefix="cratix_par_") as tmp:
            for jobs in (1, 4):
                root = Path(tmp) / ("j" + str(jobs))
                root.mkdir()
                _write_project(root)
                proc = _build(root, jobs)
                blob = (proc.stdout or "") + (proc.stderr or "")
                self.assertEqual(proc.returncode, 0, "jobs=" + str(jobs) + "\n" + blob[-1200:])
                code, out = _run_product(root)
                self.assertEqual(code, 0, out)
                outputs[jobs] = out
        self.assertEqual(outputs[1], outputs[4])
        self.assertIn("sum=5", outputs[1])
        self.assertIn("mul=20", outputs[1])


if __name__ == "__main__":
    unittest.main()
