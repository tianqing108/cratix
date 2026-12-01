"""产物上的 **CLI 表面**：`verify` / `deps` / `explain` 在真实多模块产物上要能跑通（#395）。

为什么单独一条：`tests/e2e/test_package_imports.py` 只验"能跑"，
但用户真正会敲的是 `cratix verify` / `deps` / `explain` —— 这三条命令在**真产物**上
（dataclass + 跨模块异常处理 + onefile）是否给出正确、可解析的结果，之前没有测试。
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
    "app/__init__.py": "\"\"\"应用包。\"\"\"\n",
    "app/model.py": "\"\"\"模型层：dataclass + 异常。\"\"\"\nfrom dataclasses import dataclass\n\n\nclass RangeError(ValueError):\n    pass\n\n\n@dataclass\nclass Span:\n    start: int\n    stop: int\n\n    def length(self):\n        if self.stop < self.start:\n            raise RangeError(\"stop<start\")\n        return self.stop - self.start\n",
    "app/service.py": "\"\"\"服务层：跨模块调用 + 异常处理。\"\"\"\nfrom .model import RangeError, Span\n\n\ndef span_len(start, stop):\n    try:\n        return Span(start, stop).length()\n    except RangeError:\n        return -1\n",
    "app/main.py": "\"\"\"入口。\"\"\"\nfrom .service import span_len\n\n\ndef main():\n    values = [span_len(3, 8), span_len(8, 3), span_len(0, 0)]\n    print(\"spans=\" + \",\".join(str(v) for v in values))\n    print(\"total=\" + str(sum(values)))\n    return 0\n",
    "cratix.toml": "[project]\nname = \"cli_demo\"\nversion = \"0.1.0\"\nentry = \"app.main:main\"\n\n[build]\ntargets = [\"onefile\"]\nconsole = true\n\n[compiler]\nbackend = \"aot\"\nprobe = \"off\"\nstrict_aot = true\n\n[payload]\n"
}


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class PackageCliTest(unittest.TestCase):

    @staticmethod
    def _json_from(text: str):
        """从输出里抠出 JSON 对象（`verify --json` 是**多行**美化输出，不是一行）。"""
        start = text.find("{")
        if start < 0:
            raise AssertionError("输出里没有 JSON：" + text[-800:])
        for end in range(len(text), start, -1):
            if text[end - 1] != "}":
                continue
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError:
                continue
        raise AssertionError("输出里没有可解析的 JSON：" + text[-800:])

    def _cli(self, root: Path, env: dict, *args: str):
        return subprocess.run(
            [sys.executable, "-m", "cratix", *args],
            cwd=str(root), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=900,
        )

    def test_verify_deps_explain_on_real_product(self):
        with tempfile.TemporaryDirectory(prefix="cratix_cli_") as tmp:
            root = Path(tmp)
            for name, content in FILES.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"

            build = self._cli(root, env, "build", "--config", "cratix.toml")
            blob = (build.stdout or "") + (build.stderr or "")
            self.assertEqual(build.returncode, 0, blob[-2000:])

            # **① verify --entry**：跑真实入口并给出 ok ✅
            verify = self._cli(root, env, "verify", "--config", "cratix.toml", "--entry", "--json")
            vblob = (verify.stdout or "") + (verify.stderr or "")
            self.assertEqual(verify.returncode, 0, vblob[-1500:])
            report = self._json_from(verify.stdout)
            self.assertTrue(report.get("ok"), report)
            self.assertIn("spans=5,-1,0", json.dumps(report, ensure_ascii=False))

            # **② deps --json**：三个应用模块都在 ✅
            deps = self._cli(root, env, "deps", "--config", "cratix.toml", "--json")
            dblob = (deps.stdout or "") + (deps.stderr or "")
            self.assertEqual(deps.returncode, 0, dblob[-1500:])
            dep_map = self._json_from(deps.stdout)
            module_names = {entry["module"] for entry in dep_map.get("modules", [])}
            self.assertEqual(dep_map.get("unresolved"), [], dep_map.get("unresolved"))
            for module in ("app", "app.main", "app.model", "app.service"):
                self.assertIn(module, module_names, sorted(module_names))

            # **③ explain --json**：能给出 AOT 覆盖，且没有回退 ✅
            explain = self._cli(root, env, "explain", "--config", "cratix.toml", "--json")
            eblob = (explain.stdout or "") + (explain.stderr or "")
            self.assertEqual(explain.returncode, 0, eblob[-1500:])
            coverage = self._json_from(explain.stdout)
            # 字段名是 `aot` / `fallback`（见 `cratix explain --json` 输出契约）。
            self.assertGreater(coverage.get("aot", 0), 0, coverage)
            self.assertEqual(coverage.get("fallback"), 0, coverage)
            self.assertEqual(coverage.get("ratio"), 1.0, coverage)
            self.assertEqual(coverage.get("reasons"), [], coverage)
            # **与 report.json 同名的别名**（#396）：两套都在、值一致。
            self.assertEqual(coverage.get("functions_aot"), coverage.get("aot"), coverage)
            self.assertEqual(coverage.get("functions_fallback"), coverage.get("fallback"), coverage)


if __name__ == "__main__":
    unittest.main()
