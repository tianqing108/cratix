"""字符串 / 字节 / 格式化的差分模糊测试。

覆盖面：split/strip/pad/case/replace/find/join、`str.format` 各种 spec、`%` 格式化、
str 谓词矩阵、translate/maketrans、unicode 与 bytes、切片步长、int(x, 0) 边界。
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


def _have_msvc() -> bool:
    return Path(r"C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe").exists()


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_str_split():\\n    text = \\\" a,b ,c,,d \\\"\\n    return [text.split(\\\",\\\"), text.split(\\\",\\\", 2), text.rsplit(\\\",\\\", 2), text.split(), text.split(None, 2), text.partition(\\\",\\\")]\\n\\n\\ndef op_str_strip():\\n    text = \\\"xx hello xx\\\"\\n    return [text.strip(\\\"x\\\"), text.lstrip(\\\"x\\\"), text.rstrip(\\\"x\\\"), text.strip(), \\\"  \\\\\\\\t a \\\\\\\\n\\\".strip()]\\n\\n\\ndef op_str_pad():\\n    words = [\\\"a\\\", \\\"abc\\\", \\\"abcdef\\\"]\\n    return [[w.ljust(6, \\\".\\\"), w.rjust(6, \\\".\\\"), w.center(7, \\\"-\\\"), w.zfill(5)] for w in words]\\n\\n\\ndef op_str_case():\\n    text = \\\"hEllo WOrld\\\"\\n    return [text.upper(), text.lower(), text.title(), text.capitalize(), text.swapcase(), text.casefold()]\\n\\n\\ndef op_str_replace():\\n    text = \\\"a-b-c-d\\\"\\n    return [text.replace(\\\"-\\\", \\\"+\\\"), text.replace(\\\"-\\\", \\\"+\\\", 2), text.replace(\\\"\\\", \\\".\\\"), text[::-1], text[1:-1:2]]\\n\\n\\ndef op_str_find():\\n    text = \\\"abcabcabc\\\"\\n    return [text.find(\\\"bc\\\"), text.rfind(\\\"bc\\\"), text.index(\\\"cab\\\"), text.count(\\\"abc\\\"), text.find(\\\"zz\\\"), text.startswith(\\\"abc\\\"), text.endswith(\\\"bc\\\")]\\n\\n\\ndef op_str_join():\\n    return [\\\",\\\".join([\\\"a\\\", \\\"b\\\", \\\"c\\\"]), \\\"\\\".join([]), \\\"-\\\".join((\\\"x\\\",)), \\\"|\\\".join(map(str, range(4)))]\\n\\n\\ndef op_str_format():\\n    return [\\n        \\\"{} and {}\\\".format(1, 2),\\n        \\\"{0}-{0}\\\".format(\\\"z\\\"),\\n        \\\"{name}:{value}\\\".format(name=\\\"n\\\", value=7),\\n        \\\"{:>6}\\\".format(\\\"ab\\\"),\\n        \\\"{:<6}|\\\".format(\\\"ab\\\"),\\n        \\\"{:^7}\\\".format(\\\"ab\\\"),\\n        \\\"{:08.3f}\\\".format(3.14159),\\n        \\\"{:x} {:X} {:o} {:b}\\\".format(255, 255, 8, 5),\\n        \\\"{:,}\\\".format(1234567),\\n        \\\"{:.2%}\\\".format(0.1234),\\n    ]\\n\\n\\ndef op_str_percent():\\n    return [\\n        \\\"%s-%d\\\" % (\\\"a\\\", 3),\\n        \\\"%5.2f\\\" % 3.14159,\\n        \\\"%(k)s/%(v)d\\\" % {\\\"k\\\": \\\"x\\\", \\\"v\\\": 9},\\n        \\\"%r\\\" % (\\\"q\\\",),\\n        \\\"%05d\\\" % 42,\\n        \\\"%-6s|\\\" % \\\"ab\\\",\\n    ]\\n\\n\\ndef op_str_predicates():\\n    samples = [\\\"abc\\\", \\\"ABC\\\", \\\"a1\\\", \\\"1\\\", \\\" \\\", \\\"\\\", \\\"\\\\\\\\n\\\", \\\"_x\\\"]\\n    keys = [\\\"isalpha\\\", \\\"isdigit\\\", \\\"isalnum\\\", \\\"isspace\\\", \\\"isupper\\\", \\\"islower\\\", \\\"isidentifier\\\"]\\n    return [[getattr(s, k)() for k in keys] for s in samples]\\n\\n\\ndef op_str_translate():\\n    table = str.maketrans({\\\"a\\\": \\\"A\\\", \\\"b\\\": None})\\n    return [\\\"abcab\\\".translate(table), \\\"abc\\\".translate(str.maketrans(\\\"abc\\\", \\\"xyz\\\")), \\\"ab\\\".translate(str.maketrans(\\\"ab\\\", \\\"AB\\\"))]\\n\\n\\ndef op_str_unicode():\\n    text = \\\"héllo — 世界 👋\\\"\\n    return [len(text), text[1], text[7:9], text.encode(\\\"utf-8\\\"), text.upper(), text.split(\\\" \\\"), [hex(ord(ch)) for ch in text[:4]]]\\n\\n\\ndef op_bytes_ops():\\n    raw = b\\\"a,b,,c\\\"\\n    return [raw.split(b\\\",\\\"), raw.replace(b\\\",\\\", b\\\"|\\\"), raw.decode(\\\"utf-8\\\"), b\\\"x\\\" * 3, raw.upper(), raw.find(b\\\"b\\\"), list(raw[:3]), bytes(range(4))]\\n\\n\\ndef op_str_slicing_steps():\\n    text = \\\"abcdefgh\\\"\\n    steps = (1, 2, 3, -1, -2)\\n    return [[text[::s], text[1::s], text[::-s], text[-2::-s]] for s in steps]\\n\\n\\ndef op_str_number_edges():\\n    values = [\\\"42\\\", \\\"-0\\\", \\\"+7\\\", \\\"3.5\\\", \\\"1e3\\\", \\\"0x10\\\", \\\" 9 \\\"]\\n    out = []\\n    for value in values:\\n        try:\\n            out.append(int(value, 0))\\n        except ValueError as exc:\\n            out.append(type(exc).__name__)\\n    return out\\n\"\nFUNCS = [\"op_str_split\",\"op_str_strip\",\"op_str_pad\",\"op_str_case\",\"op_str_replace\",\"op_str_find\",\"op_str_join\",\"op_str_format\",\"op_str_percent\",\"op_str_predicates\",\"op_str_translate\",\"op_str_unicode\",\"op_bytes_ops\",\"op_str_slicing_steps\",\"op_str_number_edges\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_strfuzz_\"))\nsrc_path = tmp / \"strfuzz_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"strfuzz_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\nfallback_names = sorted(mc.fallback_names)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"strfuzz_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nchecked = 0\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:80]]\n    checked += 1\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\"ok\": True, \"checked\": checked, \"bad\": bad, \"fallback\": fallback_names}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StringFuzzTest(unittest.TestCase):

    def test_string_semantics_match_source(self):
        with tempfile.TemporaryDirectory(prefix="cratix_strfuzzrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            proc = subprocess.run(
                [sys.executable, str(script), str(Path(tmp)), str(SRC)],
                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
            )
            blob = (proc.stdout or "") + (proc.stderr or "")
            self.assertEqual(proc.returncode, 0, blob[-2000:])
            data = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(data.get("ok"), blob[-1500:] + repr(data))
            self.assertEqual(data["bad"], [], "AOT 与源码不一致：" + repr(data["bad"]))
            self.assertGreaterEqual(data["checked"], 14, "用例太少")
            self.assertEqual(data.get("fallback") or [], [],
                             "字符串用例出现回退：" + repr(data.get("fallback")[:10]))


if __name__ == "__main__":
    unittest.main()
