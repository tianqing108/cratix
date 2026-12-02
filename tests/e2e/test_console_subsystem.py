"""产物的 **PE 子系统**（console vs GUI）与 manifest 的交互（#469 回归）。

为什么单测：`/SUBSYSTEM` 走 `/link` 才能生效（给 cl 会被覆盖成 CONSOLE）—— 这条坑踩过；
加 manifest 之后又碰了同一段链接命令，所以把两种子系统都钉一下：

| `[build] console` | PE OptionalHeader.Subsystem |
| --- | --- |
| `true` | 3（IMAGE_SUBSYSTEM_WINDOWS_CUI） |
| `false` | 2（IMAGE_SUBSYSTEM_WINDOWS_GUI） |

顺便验 GUI 产物**能启动**（退出码 0）—— 子系统写错会让进程直接起不来。
"""
from __future__ import annotations

import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

CONFIG_TEMPLATE = "[project]\nname = \"subapp\"\nversion = \"1.0.0\"\nentry = \"subapp.app:main\"\n\n[build]\ntargets = [\"onedir\"]\nconsole = __CONSOLE__\n\n[compiler]\nbackend = \"pyc\"\n"
APP = "def main():\n    return 0\n"


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


def _pe_subsystem(exe: Path) -> int:
    """读 PE 的 OptionalHeader.Subsystem（2 = GUI，3 = 控制台）。"""
    blob = exe.read_bytes()
    if blob[:2] != b"MZ":
        raise AssertionError("不是 PE 文件：" + str(exe))
    e_lfanew = struct.unpack_from("<I", blob, 0x3C)[0]
    if blob[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        raise AssertionError("PE 签名不对：" + str(exe))
    optional = e_lfanew + 4 + 20  # COFF header 20 字节
    return struct.unpack_from("<H", blob, optional + 68)[0]


def _build(root: Path, console: bool) -> Path:
    pkg = root / "subapp"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "app.py").write_text(APP, encoding="utf-8")
    (root / "cratix.toml").write_text(
        CONFIG_TEMPLATE.replace("__CONSOLE__", "true" if console else "false"), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-m", "cratix", "build"],
        cwd=str(root), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=1800,
    )
    if proc.returncode != 0:
        raise AssertionError((proc.stdout or "")[-2000:] + (proc.stderr or "")[-2000:])
    exes = sorted((root / "build" / "public").rglob("*.exe"))
    if not exes:
        raise AssertionError("没找到产物 exe")
    return exes[0]


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class SubsystemTest(unittest.TestCase):

    def test_console_and_gui_subsystems(self):
        with tempfile.TemporaryDirectory(prefix="cratix_sub_") as tmp:
            root = Path(tmp)
            gui = _build(root, console=False)
            self.assertEqual(_pe_subsystem(gui), 2, "console=false 应该编成 GUI 子系统（2）")
            run = subprocess.run(
                [str(gui)], capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=300,
            )
            self.assertEqual(run.returncode, 0, "GUI 产物起不来：" + (run.stdout or "") + (run.stderr or ""))

        with tempfile.TemporaryDirectory(prefix="cratix_sub_") as tmp:
            root = Path(tmp)
            con = _build(root, console=True)
            self.assertEqual(_pe_subsystem(con), 3, "console=true 应该编成控制台子系统（3）")


if __name__ == "__main__":
    unittest.main()
