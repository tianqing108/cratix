"""AOT 类协议（三）：`__set_name__` / 隐式 classmethod / `typing.Protocol` / 弱引用容器。"""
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
    "import typing\n"
    "import weakref\n"
    "\n"
    "\n"
    "class Column:\n"
    "    def __init__(self, type_):\n"
    "        self.type_ = type_\n"
    "        self.name = None\n"
    "\n"
    "    def __set_name__(self, owner, name):\n"
    "        self.name = name\n"
    "\n"
    "\n"
    "class Model:\n"
    "    id = Column(int)\n"
    "\n"
    "    def __init__(self, value):\n"
    "        self.id = value\n"
    "\n"
    "\n"
    "class Plain:\n"
    "    title = Column(str)\n"
    "\n"
    "\n"
    "@typing.runtime_checkable\n"
    "class Sized(typing.Protocol):\n"
    "    def size(self):\n"
    "        ...\n"
    "\n"
    "\n"
    "class Box:\n"
    "    def size(self):\n"
    "        return 3\n"
    "\n"
    "\n"
    "class Hook:\n"
    "    def __init_subclass__(cls, tag=None, **kw):\n"
    "        super().__init_subclass__(**kw)\n"
    "        cls.tag = tag\n"
    "\n"
    "\n"
    "class Tagged(Hook, tag=\"t1\"):\n"
    "    pass\n"
    "\n"
    "\n"
    "def main():\n"
    "    print('set_name=' + str((Model.id.name, Plain.title.name)))\n"
    "    print('protocol=' + str(isinstance(Box(), Sized)))\n"
    "    print('hook=' + str(Tagged.tag))\n"
    "    d = weakref.WeakValueDictionary()\n"
    "    p = Plain()\n"
    "    d['k'] = p\n"
    "    print('weakdict=' + str(d.get('k') is p))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StdlibHooksTest(unittest.TestCase):

    def test_hooks_work_aot(self):
        with tempfile.TemporaryDirectory(prefix="cratix_hooks_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "hooks"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            exe = next((proj / "build").rglob("hooks_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            stdout = run.stdout or ""
            self.assertIn("set_name=('id', 'title')", stdout)
            self.assertIn("protocol=True", stdout)
            self.assertIn("hook=t1", stdout)
            self.assertIn("weakdict=True", stdout)


if __name__ == "__main__":
    unittest.main()
