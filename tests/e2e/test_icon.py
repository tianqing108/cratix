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


    def test_icon_change_rebuilds_stub(self):
        """换图标必须重编 stub（指纹覆盖图标内容），削掉的错误是“旧 stub 被复用”✅。"""
        with tempfile.TemporaryDirectory(prefix="cratix_icon2_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text("def main():\n    return 0\n", encoding="utf-8")
            ico1 = base64.b64decode(ICO_B64)
            (proj / "a.ico").write_bytes(ico1)
            # 第二个图标：同一容器的 PNG 数据改一个字节（ICO 结构仍合法，内容不同）
            ico2 = bytearray(ico1)
            ico2[-5] ^= 0xFF
            (proj / "b.ico").write_bytes(bytes(ico2))

            def build():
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
                return exe, out

            (proj / "cratix.toml").write_text(
                '[project]\nname = "iconapp"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\nicon = "a.ico"\n\n'
                '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            first, _ = build()
            sha1 = __import__("hashlib").sha256(first.read_bytes()).hexdigest()
            self.assertEqual(_icon_count(first), 1)

            text = (proj / "cratix.toml").read_text(encoding="utf-8").replace('icon = "a.ico"', 'icon = "b.ico"')
            (proj / "cratix.toml").write_text(text, encoding="utf-8")
            second, out2 = build()
            sha2 = __import__("hashlib").sha256(second.read_bytes()).hexdigest()
            self.assertNotEqual(sha1, sha2, "换图标后产物必须变（旧 stub 不能复用）")
            self.assertEqual(_icon_count(second), 1)


if __name__ == "__main__":
    unittest.main()
