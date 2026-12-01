"""字节级可复现（#423）：同一份源码连续两次构建，产物 sha256 必须一致。

这条曾经**真的红过**：`meta.marshal` 里重复出现的字符串是否"同一个对象"取决于
上一次构建留下的驻留状态，`marshal` 于是把等值内容编成不同字节（10536 / 10554，
差 18 字节），整包 sha256 跟着变 —— 表现为"第一次构建与之后几次不一样"。

修法：`_canonical_manifest` 把所有字符串 `sys.intern` 一遍再 `marshal.dumps`。

> 跨**不同目录**的构建不保证同字节（路径本身会进 manifest），这里只锁定同路径。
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

    def test_two_builds_have_same_sha256(self):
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
            for attempt in range(2):
                build = subprocess.run(
                    [sys.executable, "-m", "cratix", "build"],
                    cwd=str(project), env=env, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=1200,
                )
                self.assertEqual(build.returncode, 0, ((build.stdout or "") + (build.stderr or ""))[-2000:])
                exe = sorted((project / "build" / "public").glob("*.exe"))[0]
                digests.append(hashlib.sha256(exe.read_bytes()).hexdigest())
            self.assertEqual(
                digests[0], digests[1],
                "两次构建字节不一致：第一次 " + digests[0][:16] + " / 第二次 " + digests[1][:16],
            )


if __name__ == "__main__":
    unittest.main()
