"""多模块包的 **AOT 端到端**：相对导入 / 包 re-export / `__all__` / `import ... as` / 函数内导入（#394）。

这条走的是**产品路径**：`cratix build` 真的把 4 个模块编成 AOT、打成 onefile、跑真实入口。
单元 fuzz 覆盖不到"跨模块导入 + 打包 + 引导器"这一层，所以单独有一条。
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

FILES = {
    "pkg/__init__.py": "\"\"\"包入口：re-export 子模块名字（真实项目最常见的写法）。\"\"\"\nfrom .core import Thing, add\n\n__all__ = [\"Thing\", \"add\", \"__version__\"]\n__version__ = \"1.2.3\"\n",
    "pkg/core.py": "\"\"\"核心实现。\"\"\"\n\n\ndef add(a, b):\n    return a + b\n\n\nclass Thing:\n    kind = \"thing\"\n\n    def __init__(self, value):\n        self.value = value\n\n    def label(self):\n        return self.kind + \":\" + str(self.value)\n",
    "pkg/util.py": "\"\"\"跨模块引用：相对导入拿 core 里的函数。\"\"\"\nfrom .core import add\n\n\ndef twice(value):\n    return add(value, value)\n",
    "pkg/main.py": "\"\"\"入口：把几种导入写法各来一遍。\"\"\"\nfrom . import util\nfrom .core import Thing, add\n\nimport pkg\nimport pkg.core as core_alias\nfrom pkg import *\n\n\ndef main():\n    first = util.twice(7)\n    second = add(1, 2)\n    thing = Thing(4)\n    print(\"twice=\" + str(first))\n    print(\"add=\" + str(second))\n    print(\"version=\" + pkg.__version__)\n    print(\"label=\" + thing.label())\n    print(\"kind=\" + Thing.kind)\n    print(\"alias=\" + str(core_alias.add(2, 5)))\n    from .util import twice as local_twice\n    print(\"local=\" + str(local_twice(3)))\n    print(\"star=\" + str(add(10, 20)))\n    return 0\n",
    "cratix.toml": "[project]\nname = \"pkgdemo\"\nversion = \"0.1.0\"\nentry = \"pkg.main:main\"\n\n[build]\ntargets = [\"onefile\"]\nconsole = true\n\n[compiler]\nbackend = \"aot\"\nprobe = \"off\"\nstrict_aot = true\n\n[payload]\n"
}


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


EXPECTED = ["twice=14","add=3","version=1.2.3","label=thing:4","kind=thing","alias=7","local=6","star=30"]


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class PackageImportsTest(unittest.TestCase):

    def test_multi_module_package_runs(self):
        with tempfile.TemporaryDirectory(prefix="cratix_pkgdemo_") as tmp:
            root = Path(tmp)
            for name, content in FILES.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            build = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1200,
            )
            blob = (build.stdout or "") + (build.stderr or "")
            self.assertEqual(build.returncode, 0, blob[-2000:])
            report = json.loads((root / "build" / "cratix" / "report.json").read_text(encoding="utf-8"))
            self.assertGreater(report["aot"]["functions_aot"], 0, report["aot"])
            self.assertEqual(report["aot"]["functions_fallback"], 0, report["aot"])
            exe = next((root / "build" / "public").glob("*.exe"))
            run = subprocess.run(
                [str(exe)], cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            out = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, out[-1500:])
            lines = [line.strip() for line in (run.stdout or "").splitlines() if line.strip()]
            self.assertEqual(lines, EXPECTED, out[-1500:])


if __name__ == "__main__":
    unittest.main()
