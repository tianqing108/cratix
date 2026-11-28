"""类定义关键字参数：`metaclass=` / 其它别名（`class C(B, tag=1)`）。"""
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
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


APP = (
    "class Meta(type):\n"
    "    def __new__(mcls, name, bases, ns, tag=None, **kw):\n"
    "        cls = super().__new__(mcls, name, bases, ns, **kw)\n"
    "        cls.tag = tag\n"
    "        return cls\n"
    "\n"
    "    def __init__(cls, name, bases, ns, tag=None, **kw):\n"
    "        super().__init__(name, bases, ns, **kw)\n"
    "\n"
    "\n"
    "class Base(metaclass=Meta):\n"
    "    value = 1\n"
    "\n"
    "\n"
    "class Child(Base, tag=\"x1\"):\n"
    "    def get(self):\n"
    "        return self.value + 1\n"
    "\n"
    "\n"
    "class Hook:\n"
    "    def __init_subclass__(cls, tag=None, **kw):\n"
    "        super().__init_subclass__(**kw)\n"
    "        cls.hook = tag\n"
    "\n"
    "\n"
    "class Tagged(Hook, tag=\"t9\"):\n"
    "    pass\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('meta=' + str((type(Child) is Meta, Child.tag)))\n"
    "    print('child=' + str(Child().get()))\n"
    "    print('hook=' + str(Tagged.hook))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ClassKeywordArgsTest(unittest.TestCase):

    def test_metaclass_and_kwargs_work_aot(self):
        with tempfile.TemporaryDirectory(prefix="cratix_kw_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "kw"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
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
            exe = next((proj / "build").rglob("kw_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            stdout = run.stdout or ""
            self.assertIn("meta=(True, 'x1')", stdout)
            self.assertIn("child=2", stdout)
            self.assertIn("hook=t9", stdout)


if __name__ == "__main__":
    unittest.main()
