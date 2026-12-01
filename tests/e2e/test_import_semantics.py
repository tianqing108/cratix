"""导入语义的差分 e2e（#422）。

同一份多模块项目 ✅ 先**用 CPython 源码跑** ✅、再**用 cratix AOT 产物跑** ✅，逐行比较 stdout ✅。

覆盖的导入形态 ✅：
- 包的 `__all__` + `from .alpha import alpha` 再导出 ✅
- 循环导入（`alpha` <-> `beta` ✅，靠函数内延迟导入打破 ✅）
- 函数内的相对导入（`from . import alpha` ✅）
- `importlib.import_module` ✅
- `exec("from app.helpers import describe as d")` ✅
- 子模块对象的 `__name__` ✅ 与 `app.__all__` ✅
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

FILES = {
    "cratix.toml": "[project]\nname = \"import_semantics\"\nversion = \"0.1.0\"\nentry = \"app.main:main\"\n\n[build]\ntargets = [\"onefile\"]\nconsole = true\n\n[compiler]\nbackend = \"aot\"\nprobe = \"off\"\nstrict_aot = false\n\n[payload]\n\n",
    "app/__init__.py": "\"\"\"包导出：显式 __all__ + 星号导入 + 子模块访问。\"\"\"\n\n__all__ = [\"alpha\", \"describe\"]\n\nfrom .alpha import alpha\nfrom .helpers import describe\n",
    "app/alpha.py": "from . import beta\n\n\ndef alpha():\n    return \"alpha\" + beta.beta_value()\n",
    "app/beta.py": "VALUE = \"beta\"\n\n\ndef beta_value():\n    from . import alpha\n\n    return VALUE + \"+\" + (\"loop\" if getattr(alpha, \"alpha\", None) else \"none\")\n",
    "app/helpers.py": "def describe(value):\n    return \"<\" + str(value) + \">\"\n\n\ndef lazy_import():\n    from .alpha import alpha\n\n    return alpha()\n",
    "app/main.py": "import importlib\n\nfrom . import helpers\nfrom .helpers import describe\n\n\ndef main():\n    import app\n    print(\"star=\" + app.describe(\"x\"))\n    print(\"helper=\" + describe(\"y\"))\n    print(\"lazy=\" + helpers.lazy_import())\n    from . import beta\n    print(\"beta=\" + beta.beta_value())\n    alpha_module = importlib.import_module(\"app.alpha\")\n    print(\"module=\" + alpha_module.alpha())\n    namespace = {}\n    exec(\"from app.helpers import describe as d\", namespace)\n    print(\"exec=\" + namespace[\"d\"](\"z\"))\n    print(\"all=\" + \",\".join(sorted(app.__all__)))\n    print(\"name=\" + app.beta.__name__)\n    return 0\n\n"
}


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


def _write_project(root: Path) -> None:
    for rel, content in FILES.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ImportSemanticsTest(unittest.TestCase):

    def test_aot_matches_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_imports_") as tmp:
            root = Path(tmp) / "proj"
            root.mkdir()
            _write_project(root)
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + str(root)
            env["PYTHONIOENCODING"] = "utf-8"
            source = subprocess.run(
                [sys.executable, "-c", "import app.main as m; raise SystemExit(m.main())"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            self.assertEqual(source.returncode, 0, (source.stdout or "") + (source.stderr or ""))
            source_lines = [line for line in (source.stdout or "").splitlines() if line.strip()]
            build = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=1200,
            )
            self.assertEqual(build.returncode, 0, ((build.stdout or "") + (build.stderr or ""))[-2000:])
            exe = next((root / "build" / "public").glob("*.exe"))
            run = subprocess.run(
                [str(exe)], cwd=str(root), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob[-1500:])
            aot_lines = [line for line in (run.stdout or "").splitlines() if line.strip()]
            self.assertEqual(aot_lines, source_lines, blob[-1500:])
            self.assertGreaterEqual(len(source_lines), 8, "输出太少")
            self.assertIn("name=app.beta", aot_lines)
            self.assertIn("all=alpha,describe", aot_lines)


if __name__ == "__main__":
    unittest.main()
