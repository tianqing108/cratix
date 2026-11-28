"""AOT 类与更多标准库协议：frozen/slots dataclass、NamedTuple、enum、abc、weakref。"""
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
    "import abc\n"
    "import dataclasses\n"
    "import enum\n"
    "import typing\n"
    "import weakref\n"
    "\n"
    "\n"
    "@dataclasses.dataclass(frozen=True)\n"
    "class F:\n"
    "    x: int\n"
    "\n"
    "\n"
    "@dataclasses.dataclass(slots=True)\n"
    "class S:\n"
    "    x: int\n"
    "\n"
    "\n"
    "class NT(typing.NamedTuple):\n"
    "    a: int\n"
    "    b: str = \"z\"\n"
    "\n"
    "\n"
    "class Color(enum.Enum):\n"
    "    RED = 1\n"
    "    GREEN = 2\n"
    "\n"
    "    def label(self):\n"
    "        return self.name.lower()\n"
    "\n"
    "\n"
    "class Base(abc.ABC):\n"
    "    @abc.abstractmethod\n"
    "    def run(self):\n"
    "        raise NotImplementedError\n"
    "\n"
    "\n"
    "class Impl(Base):\n"
    "    def run(self):\n"
    "        return 42\n"
    "\n"
    "\n"
    "class Plain:\n"
    "    def __init__(self, v):\n"
    "        self.v = v\n"
    "\n"
    "\n"
    "def main():\n"
    "    f = F(1)\n"
    "    print('frozen=' + str((f.x, f == F(1), hash(f) == hash(F(1)))))\n"
    "    try:\n"
    "        f.x = 9\n"
    "        print('frozen_set=NOT-RAISED')\n"
    "    except Exception as exc:\n"
    "        print('frozen_set=' + type(exc).__name__)\n"
    "    s = S(2)\n"
    "    print('slots=' + str((s.x, hasattr(s, '__dict__'))))\n"
    "    n = NT(1)\n"
    "    print('namedtuple=' + str((n.a, n.b, n._asdict()['a'])))\n"
    "    print('enum=' + str((Color.RED.label(), Color(2) is Color.GREEN)))\n"
    "    print('abc=' + str(Impl().run()))\n"
    "    try:\n"
    "        Base()\n"
    "        print('abc_instantiate=NOT-RAISED')\n"
    "    except Exception as exc:\n"
    "        print('abc_instantiate=' + type(exc).__name__)\n"
    "    p = Plain(5)\n"
    "    ref = weakref.ref(p)\n"
    "    print('weakref=' + str(ref() is p))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StdlibProtocolsTest(unittest.TestCase):

    def test_protocols_work_aot(self):
        with tempfile.TemporaryDirectory(prefix="cratix_proto_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(APP, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "proto"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            exe = next((proj / "build").rglob("proto_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            stdout = run.stdout or ""
            self.assertIn("frozen_set=FrozenInstanceError", stdout)
            self.assertIn("slots=(2, False)", stdout)
            self.assertIn("namedtuple=(1, 'z', 1)", stdout)
            self.assertIn("enum=('red', True)", stdout)
            self.assertIn("abc=42", stdout)
            self.assertIn("abc_instantiate=TypeError", stdout)
            self.assertIn("weakref=True", stdout)


if __name__ == "__main__":
    unittest.main()
