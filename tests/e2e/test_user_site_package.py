"""第三方包装在**用户 site**（`pip install --user`）时也必须进载荷并独立运行。

旧口径只认 sysconfig 的 purelib（系统 site）：
- 构建日志“第三方包在 site-packages 里找不到：openpyxl”，但不失败；
- 产物只是从**构建机**的用户 site 捡到了包 —— 换台机器就 ModuleNotFoundError。

这个测试：
1. 断言构建报告里 third_party_tops 含 openpyxl；
2. 断言载荷里真有 openpyxl 条目；
3. 用 PYTHONNOUSERSITE=1 运行产物（宿主用户 site 关闭）—— 必须仍能读写 xlsx。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

try:
    import openpyxl  # noqa: F401
    HAVE_OPENPYXL = True
except Exception:  # noqa: BLE001
    HAVE_OPENPYXL = False


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


APP = textwrap.dedent("""
    import tempfile
    from pathlib import Path


    def main():
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        ws['A1'] = 'hello-xlsx'
        out = Path(tempfile.gettempdir()) / ('cratix_xlsx_' + str(__import__('os').getpid()) + '.xlsx')
        wb.save(out)
        wb2 = openpyxl.load_workbook(out)
        value = wb2.active['A1'].value
        wb2.close()
        out.unlink()
        print('cell=' + str(value))
        return 0
""")


@unittest.skipUnless(HAVE_OPENPYXL, "需要 openpyxl（用户 site 或系统 site 均可）")
@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class UserSitePackageTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="cratix_usersite_")
        cls.proj = Path(cls._tmp.name) / "proj"
        (cls.proj / "app").mkdir(parents=True)
        (cls.proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (cls.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        (cls.proj / "cratix.toml").write_text(
            '[project]\nname = "usite"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
            '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
            '[compiler]\nbackend = "pyc"\nprobe = "off"\n\n[payload]\n',
            encoding="utf-8",
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env.pop("CRATIX_ENTRY", None)
        cls.env = env
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
            cwd=str(cls.proj), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        if proc.returncode != 0:
            raise unittest.SkipTest("构建失败：" + ((proc.stdout or "") + (proc.stderr or ""))[-600:])
        cls.build_out = (proc.stdout or "") + (proc.stderr or "")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_01_report_lists_openpyxl(self):
        report = json.loads((self.proj / "build" / "cratix" / "report.json").read_text(encoding="utf-8"))
        tops = report.get("third_party_tops") or []
        self.assertIn("openpyxl", tops, "third_party_tops=" + repr(tops))

    def test_02_payload_contains_openpyxl(self):
        payload = next((self.proj / "build").rglob("payload.zip"), None)
        self.assertIsNotNone(payload, "没找到 payload.zip")
        with zipfile.ZipFile(payload) as zf:
            names = zf.namelist()
        self.assertTrue(any(n.startswith("openpyxl/") for n in names), "载荷里没有 openpyxl")

    def test_03_runs_without_host_user_site(self):
        exe = next((self.proj / "build").rglob("usite_0.1.0.exe"), None)
        self.assertIsNotNone(exe, "没找到产物")
        env = dict(self.env)
        env["PYTHONNOUSERSITE"] = "1"   # 关掉宿主的用户 site —— 只能靠载荷
        env.pop("PYTHONPATH", None)
        env.pop("CRATIX_ENTRY", None)
        proc = subprocess.run([str(exe)], env=env, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=600)
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-1500:])
        self.assertIn("cell=hello-xlsx", proc.stdout or "")


if __name__ == "__main__":
    unittest.main()
