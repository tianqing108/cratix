"""`cratix cache` 的 e2e（#439）：看体积 / 按名字清 / 清完还能构建 ✅。

为什么单独测：`cache clear` 是**删东西**的命令 ✅ —— 删错目录、或清完构建起不来 ✅，
用户会直接丢工作环境 ✅。这里把三处缓存都指到临时目录（`CRATIX_*_CACHE` ✅）再验 ✅。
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


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class CacheCommandTest(unittest.TestCase):

    def _run(self, args, cwd, env):
        return subprocess.run(
            [sys.executable, "-m", "cratix"] + args,
            cwd=str(cwd), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )

    def test_cache_list_and_clear(self):
        with tempfile.TemporaryDirectory(prefix="cratix_cache_") as tmp:
            root = Path(tmp)
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            env["CRATIX_STDLIB_CACHE"] = str(root / "caches" / "stdlib")
            env["CRATIX_COMPRESS_CACHE"] = str(root / "caches" / "compress")
            env["CRATIX_STUB_CACHE"] = str(root / "caches" / "stub")
            init = self._run(["init", "demo"], tmp, env)
            self.assertEqual(init.returncode, 0, (init.stdout or "") + (init.stderr or ""))
            project = root / "demo"
            config = project / "cratix.toml"
            config.write_text(
                config.read_text(encoding="utf-8").replace('backend = "pyc"', 'backend = "aot"'),
                encoding="utf-8",
            )
            build = self._run(["build"], project, env)
            self.assertEqual(build.returncode, 0, ((build.stdout or "") + (build.stderr or ""))[-2000:])
            stdlib_dir = root / "caches" / "stdlib"
            self.assertTrue(stdlib_dir.is_dir(), "标准库缓存应当被创建")
            self.assertTrue(any(stdlib_dir.rglob("*.pyc")), "标准库缓存里应当有 .pyc")

            listing = self._run(["cache", "--json"], project, env)
            self.assertEqual(listing.returncode, 0, (listing.stdout or "") + (listing.stderr or ""))
            data = json.loads(listing.stdout)
            keys = {entry["key"] for entry in data.get("caches", [])}
            # `key` 是给机器用的稳定标识（#439）：与 `--name` 取值一致 ✅
            self.assertEqual(keys, {"stdlib", "compress", "stub"}, repr(data)[:800])
            stdlib_entry = next(item for item in data["caches"] if item["key"] == "stdlib")
            self.assertGreater(stdlib_entry["bytes"], 0, repr(stdlib_entry))

            cleared = self._run(["cache", "clear", "--name", "stdlib", "--json"], project, env)
            self.assertEqual(cleared.returncode, 0, (cleared.stdout or "") + (cleared.stderr or ""))
            cleared_data = json.loads(cleared.stdout)
            self.assertGreaterEqual(cleared_data.get("freed_bytes", 0), 0, repr(cleared_data)[:600])
            self.assertFalse(stdlib_dir.exists() and any(stdlib_dir.rglob("*.pyc")), "标准库缓存应当被清空")
            # **只有 stdlib 被清** ✅
            self.assertTrue((root / "caches" / "stub").exists(), "stub 缓存不该被连带清掉")

            again = self._run(["build"], project, env)
            self.assertEqual(again.returncode, 0, ((again.stdout or "") + (again.stderr or ""))[-2000:])
            exe = sorted((project / "build" / "public").glob("*.exe"))[0]
            run = subprocess.run(
                [str(exe)], cwd=str(project), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            self.assertEqual(run.returncode, 0, ((run.stdout or "") + (run.stderr or ""))[-800:])
            self.assertIn("hello, world", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
