"""字节级可复现（#423 / #424）：同一份源码构建出的产物 sha256 必须一致。

两条**都真的红过**：

1. #423 —— `meta.marshal` 里重复出现的字符串是否"同一个对象"取决于进程驻留状态，
   `marshal` 于是把等值内容编成不同字节（10536 / 10554），表现为"第一次构建与之后几次不一样"；
2. #424 —— 标准库被复制到**每进程唯一的临时目录**里编译，`co_filename` 带着
   `<key>.tmp.<pid>.<time_ns>`，于是换一份空缓存（= 换一台机器）字节就不同。

这里锁两件事：

- 同一份缓存：连跑两次字节一致（#423）；
- **两份全新的空缓存**：各自跑两次，四次字节全部一致（#424 —— 这就是"新机器"）。

> 跨**不同目录**的构建不保证同字节（路径本身会进清单），所以项目始终在同一目录里构建。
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


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class ReproducibleBuildTest(unittest.TestCase):

    def test_builds_are_byte_identical(self):
        with tempfile.TemporaryDirectory(prefix="cratix_repro_") as tmp:
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
            init = subprocess.run(
                [sys.executable, "-m", "cratix", "init", "demo"],
                cwd=tmp, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            self.assertEqual(init.returncode, 0, (init.stdout or "") + (init.stderr or ""))
            project = Path(tmp) / "demo"
            config = project / "cratix.toml"
            config.write_text(
                config.read_text(encoding="utf-8").replace('backend = "pyc"', 'backend = "aot"'),
                encoding="utf-8",
            )
            digests = []
            for tag in ("cache_a", "cache_b"):
                for _attempt in range(2):
                    env2 = dict(env)
                    env2["CRATIX_STDLIB_CACHE"] = str(Path(tmp) / tag)
                    build = subprocess.run(
                        [sys.executable, "-m", "cratix", "build", "--clean"],
                        cwd=str(project), env=env2, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=1800,
                    )
                    self.assertEqual(build.returncode, 0, ((build.stdout or "") + (build.stderr or ""))[-2000:])
                    exe = sorted((project / "build" / "public").glob("*.exe"))[0]
                    digests.append(hashlib.sha256(exe.read_bytes()).hexdigest())
            self.assertEqual(
                len(set(digests)), 1,
                "构建字节不一致：" + ", ".join(digest[:12] for digest in digests),
            )


if __name__ == "__main__":
    unittest.main()
