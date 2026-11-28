"""真实第三方包：packaging + pygments（纯 Python ✅）走 AOT 打包 ✅。"""
from __future__ import annotations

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


def _have_packages() -> bool:
    try:
        import packaging.version  # noqa: F401
        import pygments.lexers  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _have_native_packages() -> bool:
    try:
        import PIL.Image  # noqa: F401
        import pymysql.converters  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


NATIVE_MAIN = (
    "import io\n"
    "\n"
    "from PIL import Image\n"
    "from pymysql.charset import charset_by_name\n"
    "from pymysql.converters import escape_string\n"
    "\n"
    "\n"
    "def main():\n"
    "    img = Image.new('RGB', (4, 3), (255, 0, 0))\n"
    "    img.putpixel((1, 1), (0, 255, 0))\n"
    "    buf = io.BytesIO()\n"
    "    img.save(buf, format='PNG')\n"
    "    reopened = Image.open(io.BytesIO(buf.getvalue()))\n"
    "    print('size=' + str(reopened.size))\n"
    "    print('pixel=' + str(reopened.getpixel((1, 1))))\n"
    "    print('escaped=' + escape_string(\"a'b\"))\n"
    "    print('charset=' + charset_by_name('utf8mb4').name)\n"
    "    return 0\n"
)


def _have_docs_packages() -> bool:
    try:
        import docx  # noqa: F401
        import pypdf  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


DOCS_MAIN = (
    "import io\n"
    "\n"
    "import docx\n"
    "from pypdf import PdfReader, PdfWriter\n"
    "\n"
    "\n"
    "def main():\n"
    "    doc = docx.Document()\n"
    "    doc.add_paragraph('hello cratix')\n"
    "    buf = io.BytesIO()\n"
    "    doc.save(buf)\n"
    "    loaded = docx.Document(io.BytesIO(buf.getvalue()))\n"
    "    print('docx_text=' + loaded.paragraphs[0].text)\n"
    "    writer = PdfWriter()\n"
    "    writer.add_blank_page(width=72, height=72)\n"
    "    pdf = io.BytesIO()\n"
    "    writer.write(pdf)\n"
    "    reader = PdfReader(io.BytesIO(pdf.getvalue()))\n"
    "    print('pdf_pages=' + str(len(reader.pages)))\n"
    "    return 0\n"
)


MAIN = (
    "from packaging.version import Version\n"
    "from packaging.specifiers import SpecifierSet\n"
    "from pygments import highlight\n"
    "from pygments.formatters import TerminalFormatter\n"
    "from pygments.lexers import PythonLexer\n"
    "\n"
    "\n"
    "def main():\n"
    "    version = Version('1.4.2')\n"
    "    spec = SpecifierSet('>=1.0,<2.0')\n"
    "    print('in_spec=' + str(version in spec))\n"
    "    text = highlight('x = 1\\n', PythonLexer(), TerminalFormatter())\n"
    "    print('highlighted=' + str(len(text) > 0))\n"
    "    return 0\n"
)


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class RealPackagesTest(unittest.TestCase):

    @unittest.skipUnless(_have_packages(), "需要 packaging 与 pygments")
    def test_packaging_and_pygments_run_aot(self):
        with tempfile.TemporaryDirectory(prefix="cratix_real_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(MAIN, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "realpkg"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=3600,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-2000:])
            exe = next((proj / "build").rglob("realpkg_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=180)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob[-2000:])
            self.assertIn("in_spec=True", run.stdout or "", blob[-2000:])
            self.assertIn("highlighted=True", run.stdout or "", blob[-2000:])

    @unittest.skipUnless(_have_docs_packages(), "需要 python-docx 与 pypdf")
    def test_pypdf_and_docx_run_aot(self):
        with tempfile.TemporaryDirectory(prefix="cratix_real_docs_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(DOCS_MAIN, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "realdocs"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=3600,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-2000:])
            exe = next((proj / "build").rglob("realdocs_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=240)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob[-2000:])
            self.assertIn("docx_text=hello cratix", run.stdout or "", blob[-2000:])
            self.assertIn("pdf_pages=1", run.stdout or "", blob[-2000:])

    @unittest.skipUnless(_have_native_packages(), "需要 Pillow 与 PyMySQL")
    def test_pillow_and_pymysql_run_aot(self):
        with tempfile.TemporaryDirectory(prefix="cratix_real_native_") as tmp:
            proj = Path(tmp) / "proj"
            (proj / "app").mkdir(parents=True)
            (proj / "app" / "__init__.py").write_text("", encoding="utf-8")
            (proj / "app" / "main.py").write_text(NATIVE_MAIN, encoding="utf-8")
            (proj / "cratix.toml").write_text(
                '[project]\nname = "realnative"\nversion = "0.1.0"\nentry = "app.main:main"\n\n'
                '[build]\ntargets = ["onefile"]\nconsole = true\n\n'
                '[compiler]\nbackend = "aot"\nprobe = "off"\n\n[payload]\n',
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env.pop("CRATIX_ENTRY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "cratix", "build", "--config", "cratix.toml"],
                cwd=str(proj), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=3600,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, out[-2000:])
            exe = next((proj / "build").rglob("realnative_0.1.0.exe"), None)
            self.assertIsNotNone(exe, "没找到产物")
            run_env = dict(env)
            run_env.pop("PYTHONPATH", None)
            run = subprocess.run([str(exe)], env=run_env, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=240)
            blob = (run.stdout or "") + (run.stderr or "")
            self.assertEqual(run.returncode, 0, blob[-2000:])
            self.assertIn("size=(4, 3)", run.stdout or "", blob[-2000:])
            self.assertIn("pixel=(0, 255, 0)", run.stdout or "", blob[-2000:])
            self.assertIn("charset=utf8mb4", run.stdout or "", blob[-2000:])


if __name__ == "__main__":
    unittest.main()
