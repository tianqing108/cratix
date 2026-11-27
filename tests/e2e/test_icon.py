"""`--icon` / `[build] icon` 的**成功路径**：真的把图标编进 exe。

以前只测了错误路径（非 .ico -> 配置错误）；这里用 Windows 的 `ExtractIconExW` 数图标个数，
证明 rc.exe 那一步确实生效（不是“构建成功但图标没进去”）。
"""
from __future__ import annotations

import base64
import ctypes
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

# 16x16 PNG-in-ICO（PIL 生成，116 字节）
ICO_B64 = "AAABAAEAEBAAAAAAIABeAAAAFgAAAIlQTkcNChoKAAAADUlIRFIAAAAQAAAAEAgGAAAAH/P/YQAAACVJREFUeJxjvCMn95+BAsBEieZRAyCAiYFCwDRqAMNoGDBQHgYAvYoCNzzgbwAAAAAASUVORK5CYII="


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


def _icon_count(exe: Path) -> int:
    """用 shell32!ExtractIconExW 数 PE 里的图标个数（不需要第三方库）。"""
    shell32 = ctypes.WinDLL("shell32")
    shell32.ExtractIconExW.argtypes = [
        ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint
    ]
    shell32.ExtractIconExW.restype = ctypes.c_uint
    return int(shell32.ExtractIconExW(str(exe), -1, None, None, 0))


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class IconTest(unittest.TestCase):

    def test_icon_is_embedded(self):
        with tempfile.TemporaryDirectory(prefix="cratix_icon_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(
                "def main():\n    print('icon-app')\n    return 0\n", encoding="utf-8")
            (proj / "app.ico").write_bytes(base64.b64decode(ICO_B64))
            (proj / "cratix.toml").write_text(
                '[project]\nname = "iconapp"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\nicon = "app.ico"\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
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
            exe = next((proj / "build").rglob("iconapp_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            self.assertEqual(_icon_count(exe), 1, "exe 里应该有 1 个图标资源")
            run = subprocess.run([str(exe)], env=env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=300)
            self.assertEqual(run.returncode, 0, (run.stdout or "") + (run.stderr or ""))
            self.assertIn("icon-app", run.stdout or "")


if __name__ == "__main__":
    unittest.main()
