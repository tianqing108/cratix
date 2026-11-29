"""现代特性集成：元类 / property 链 / del 方法 / @ / 嵌套类模式 / 控制流 def ✅。"""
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


MAIN = (
    "def _ident(fn):\n"
    "    return fn\n"
    "\n"
    "\n"
    "class Meta(type):\n"
    "    def __new__(mcls, name, bases, ns, tag=None):\n"
    "        cls = super().__new__(mcls, name, bases, ns)\n"
    "        cls.tag = tag\n"
    "        return cls\n"
    "\n"
    "\n"
    "class Thing(metaclass=Meta, tag=7):\n"
    "    def __init__(self):\n"
    "        self._v = 1\n"
    "\n"
    "    @property\n"
    "    @_ident\n"
    "    def v(self):\n"
    "        return self._v\n"
    "\n"
    "    @v.setter\n"
    "    @_ident\n"
    "    def v(self, value):\n"
    "        self._v = value * 2\n"
    "\n"
    "    def gone(self):\n"
    "        return 1\n"
    "\n"
    "    del gone\n"
    "\n"
    "\n"
    "class Mat:\n"
    "    def __init__(self, value):\n"
    "        self.value = value\n"
    "\n"
    "    def __matmul__(self, other):\n"
    "        return Mat(self.value * 10 + other.value)\n"
    "\n"
    "    def __imatmul__(self, other):\n"
    "        self.value = self.value * 100 + other.value\n"
    "        return self\n"
    "\n"
    "\n"
    "def classify(data):\n"
    "    match data:\n"
    "        case {\"kind\": str(), \"value\": int()}:\n"
    "            return \"typed\"\n"
    "        case {\"kind\": str()}:\n"
    "            return \"kind-only\"\n"
    "        case _:\n"
    "            return \"other\"\n"
    "\n"
    "\n"
    "if True:\n"
    "    def outer(value):\n"
    "        def inner(scale):\n"
    "            return value * scale\n"
    "\n"
    "        return inner(3)\n"
    "\n"
    "\n"
    "def main():\n"
    "    obj = Thing()\n"
    "    obj.v = 5\n"
    "    print(\"tag=\" + str(Thing.tag))\n"
    "    print(\"value=\" + str(obj.v))\n"
    "    print(\"del_method=\" + str(hasattr(Thing, \"gone\")))\n"
    "    print(\"matmul=\" + str((Mat(1) @ Mat(2)).value))\n"
    "    print(\"classify=\" + classify({\"kind\": \"a\", \"value\": 1}))\n"
    "    print(\"mdef=\" + str(outer(2)))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ModernFeaturesTest(unittest.TestCase):

    def test_modern_features_in_one_product(self):
        with tempfile.TemporaryDirectory(prefix="cratix_modern_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(MAIN, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "modern"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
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
            exe = next((proj / "build").rglob("modern_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=120)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob)
            for expected in (
                "tag=7",
                "value=10",
                "del_method=False",
                "matmul=12",
                "classify=typed",
                "mdef=6",
            ):
                self.assertIn(expected, run.stdout or "", blob)


if __name__ == "__main__":
    unittest.main()
