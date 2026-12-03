"""`--json` 契约的机器校验（#472）：`docs/report-json.md` 写到的顶层键必须真的存在。

为什么需要：`--json` 是 CI / 编辑器集成的**契约** —— 文档说有的键被删掉（或改名），
用户侧的脚本会静默拿到 `None`。这份测试把"文档 ↔ 实际输出"钉在一起。

覆盖：build / explain / doctor / info / payload / deps / cache / verify。
（`report.json` 的字段更多、且是磁盘产物，由别的测试覆盖，这里只查命令输出。）
"""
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
EXAMPLE = ROOT / "examples" / "notes"

# 文档里承诺的顶层键（每个命令取最小的"必须有"集合）
EXPECTED = {
    "build": ["ok", "error", "product", "version", "targets", "exe", "exe_bytes",
              "exe_sha256", "aot", "modules", "entry_count", "timings", "total_seconds",
              "strict_aot", "missing_tops", "empty_include_patterns", "report", "artifacts",
              "settings"],   # #484：构建时的实际设置（uac/console/icon 等，都会编进 exe）
    "explain": ["modules", "fallbacks", "module_fallbacks", "aot", "fallback", "ratio",
                "reasons", "top_reasons", "generator_fallbacks", "other_fallbacks"],
    "doctor": ["ok", "checks", "failed", "advisories", "toolchain", "caches"],
    "info": ["config", "project_root", "product", "entry", "targets", "console", "backend",
             "probe", "strict_aot", "stdlib_scope", "ext_scope", "include_modules",
             "include_files", "jobs", "policy", "site_roots", "toolchain", "last_build", "warnings",
             "uac", "icon"],   # #485：会编进 exe 的开关，info 要能直接回答
    "payload": ["payload", "total_uncompressed", "total_compressed", "entry_count",
                "by_category", "by_top", "top_entries"],
    "deps": ["modules", "module_count", "file_count", "unresolved", "include_modules"],
    "cache": ["caches", "total_bytes"],
    "verify": ["ok", "exe", "checks"],
}


def _run(args, cwd) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "cratix"] + args,
        cwd=str(cwd), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=1800,
    )


def _json_of(proc: subprocess.CompletedProcess) -> dict:
    text = (proc.stdout or "").strip()
    if not text:
        raise AssertionError("stdout 没有 JSON：" + (proc.stderr or "")[-800:])
    return json.loads(text)


class JsonContractTest(unittest.TestCase):

    def _check(self, command: str, data: dict) -> None:
        missing = [key for key in EXPECTED[command] if key not in data]
        self.assertEqual(missing, [], "`" + command + " --json` 少了文档承诺的键：" + repr(missing))

    def test_lightweight_commands(self):
        for command in ("deps", "payload", "cache", "info"):
            proc = _run([command, "--json"], EXAMPLE)
            self.assertIn(proc.returncode, (0, 1, 3, 4),
                          command + " 退出码异常：" + str(proc.returncode) + (proc.stderr or "")[-500:])
            self._check(command, _json_of(proc))

    def test_doctor_and_explain(self):
        proc = _run(["doctor", "--json"], EXAMPLE)
        self.assertIn(proc.returncode, (0, 4), (proc.stderr or "")[-800:])
        self._check("doctor", _json_of(proc))
        proc = _run(["explain", "--json"], EXAMPLE)
        if proc.returncode == 0:
            self._check("explain", _json_of(proc))

    def test_build_and_verify(self):
        # **在临时目录里建一个最小工程**：不动仓库里的示例（构建会写 build/）。
        with tempfile.TemporaryDirectory(prefix="cratix_json_") as tmp:
            root = Path(tmp)
            pkg = root / "jsonapp"
            pkg.mkdir()
            (pkg / "__init__.py").write_text("", encoding="utf-8")
            (pkg / "app.py").write_text("def main():\n    return 0\n", encoding="utf-8")
            (root / "cratix.toml").write_text(
                "[project]\nname = \"jsonapp\"\nversion = \"1.0.0\"\nentry = \"jsonapp.app:main\"\n"
                "\n[build]\ntargets = [\"onedir\"]\nconsole = true\n"
                "\n[compiler]\nbackend = \"pyc\"\n",
                encoding="utf-8")
            proc = _run(["build", "--json"], root)
            self.assertEqual(proc.returncode, 0, (proc.stdout or "")[-1500:] + (proc.stderr or "")[-1500:])
            self._check("build", _json_of(proc))
            proc = _run(["verify", "--json"], root)
            self.assertIn(proc.returncode, (0, 1), (proc.stderr or "")[-800:])
            self._check("verify", _json_of(proc))


if __name__ == "__main__":
    unittest.main()
