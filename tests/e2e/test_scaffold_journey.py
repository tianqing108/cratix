"""**教程承诺的完整旅程**（#483）：`init` -> `build` -> 跑起来 -> `verify` -> 可复现。

为什么单独测：`docs/tutorial.md` 说"从 `cratix init` 到可发布的 exe" —— 这几步**分开都有人测**，
但**连起来**没人测过；而真实用户走的就是连起来的这条路。任何一步的默认值变了（模板、默认目标、
入口名、清理行为），教程就悄悄失效了。

覆盖：
1. `cratix init demo` 生成工程 ✅；
2. `cratix build` 出产物 ✅；
3. **直接跑产物** -> `hello, world` ✅；
4. `verify --entry` 走真实入口 ✅；
5. `verify --zero-disk --entry` 零落盘复检 ✅；
6. `build --clean` 重跑 **sha256 不变** ✅（脚手架产物也可复现）。
"""
from __future__ import annotations

import hashlib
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


def _run(args, cwd) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "cratix"] + args,
        cwd=str(cwd), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=1800,
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ScaffoldJourneyTest(unittest.TestCase):

    def test_init_build_run_verify_reproducible(self):
        with tempfile.TemporaryDirectory(prefix="cratix_journey_") as tmp:
            root = Path(tmp)

            # 1) 脚手架
            init = _run(["init", "demo"], root)
            self.assertEqual(init.returncode, 0, (init.stdout or "") + (init.stderr or ""))
            project = root / "demo"
            self.assertTrue((project / "cratix.toml").is_file(), "缺 cratix.toml")
            self.assertTrue((project / "app" / "app.py").is_file(), "缺 app/app.py")

            # 2) 构建
            build = _run(["build"], project)
            self.assertEqual(build.returncode, 0, (build.stdout or "")[-2000:] + (build.stderr or "")[-2000:])
            exes = sorted((project / "build" / "public").glob("*.exe"))
            self.assertTrue(exes, "没出产物 exe：\n" + (build.stdout or "")[-1200:])
            first_sha = _sha256(exes[0])

            # 3) 直接跑产物
            run = subprocess.run([str(exes[0])], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=300)
            self.assertEqual(run.returncode, 0, "产物起不来：" + (run.stdout or "") + (run.stderr or ""))
            self.assertIn("hello, world", run.stdout or "", "产物输出不对：教程说应该打印 hello, world")

            # 4) verify 走真实入口
            verify = _run(["verify", "--entry"], project)
            self.assertEqual(verify.returncode, 0, (verify.stdout or "") + (verify.stderr or ""))
            self.assertIn("hello, world", (verify.stdout or "") + (verify.stderr or ""))

            # 5) 零落盘复检
            zero = _run(["verify", "--zero-disk", "--entry"], project)
            self.assertEqual(zero.returncode, 0, (zero.stdout or "") + (zero.stderr or ""))
            self.assertIn("零落盘复检：PASS", (zero.stdout or "") + (zero.stderr or ""))

            # 6) 清缓存重跑：**同一个 sha256**（教程里承诺的可复现）
            rebuild = _run(["build", "--clean"], project)
            self.assertEqual(rebuild.returncode, 0, (rebuild.stdout or "")[-2000:] + (rebuild.stderr or "")[-2000:])
            self.assertEqual(_sha256(exes[0]), first_sha, "两次构建的 sha256 不一致（不可复现）")


if __name__ == "__main__":
    unittest.main()
