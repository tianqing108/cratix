"""字符串与格式化的差分（#448）。

**为什么高危** ✅：字符串是 AOT 里**特化最多**的类型 ✅ —— 常量池 ✅、`s = s + t` 原地追加 ✅、
`str` 局部"一定是字符串"的快路径 ✅、f-string 的**编译期拆解** ✅。任何一处猜错类型 ✅，语义就变 ✅。

覆盖 ✅：f-string（基础 ✅ / 对齐与精度说明符 ✅ / `!r`/`!s` ✅ / 嵌套宽度与动态精度 ✅）、
`%` 格式化（含映射键 ✅）、`str.format`（位置/关键字/对齐/精度 ✅）、常用方法 ✅、
切片（负索引 / 步长 / 反向 / 越界 ✅）、Unicode（中文 + emoji ✅）、bytes ✅、循环拼字符串 ✅、
比较与哈希（字典键 / 排序 ✅）、多行与转义 ✅、字符串乘法 ✅。

**一处已知差异** ✅：`('ab' + 'c') is 'abc'` ✅ —— CPython 常量折叠后为 True ✅，AOT 运行时拼接为 False ✅。
字符串身份不是语言保证 ✅，这条**单独观察并断言** ✅（详见 `docs/limitations.md`）✅。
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


CHILD = "import json, sys, tempfile\nfrom pathlib import Path\n\nsys.path.insert(0, sys.argv[2])\nfrom cratix.compiler import driver, loader\n\nSOURCE = \"def op_fstring_basic():\\n    name, count = 'items', 3\\n    return f'{name}: {count} ({count * 2})'\\n\\n\\ndef op_fstring_specs():\\n    value = 3.14159\\n    return [f'{value:.2f}', f'{value:>10.3f}', f'{42:08.3f}', f'{-7:+d}', f'{255:#x}', f'{0.5:%}']\\n\\n\\ndef op_fstring_conversions():\\n    text = 'AbC'\\n    return [f'{text!r}', f'{text!s}', f'{text.lower()!r}', f'{123!r}']\\n\\n\\ndef op_fstring_nested():\\n    width = 6\\n    value = 1.5\\n    return [f'{value:>{width}}', f'{value:{width}.2f}', f'{[1, 2]!r}']\\n\\n\\ndef op_percent_format():\\n    return ['%s-%d' % ('a', 5), '%05.2f' % 3.14159, '%r' % 'x', '%(key)s' % {'key': 'v'}]\\n\\n\\ndef op_str_format_method():\\n    return [\\n        '{} {}'.format('a', 'b'),\\n        '{0}-{1}-{0}'.format('x', 'y'),\\n        '{name}={value}'.format(name='k', value=9),\\n        '{:>5}'.format('z'),\\n        '{:.1f}'.format(2.345),\\n    ]\\n\\n\\ndef op_string_methods():\\n    text = '  Hello World  '\\n    return [\\n        text.strip(),\\n        text.strip().lower(),\\n        text.strip().upper(),\\n        '-'.join(['a', 'b', 'c']),\\n        'a,b,,c'.split(','),\\n        'abc'.replace('b', 'B'),\\n        'hello'.startswith('he'),\\n        'hello'.find('l'),\\n    ]\\n\\n\\ndef op_string_slicing():\\n    text = 'abcdefg'\\n    return [text[0], text[-1], text[1:4], text[::2], text[::-1], text[1:-2], text[:100], len(text)]\\n\\n\\ndef op_unicode_strings():\\n    text = '中文 emoji 🙂 café'\\n    return [len(text), text[0], text[-1], text.upper() != text, '中文' in text]\\n\\n\\ndef op_bytes_basics():\\n    data = b'hello'\\n    return [data[0], data[1:3], data.upper(), data.decode('ascii'), len(data), b'a' + b'b']\\n\\n\\ndef op_string_concat_loop():\\n    parts = []\\n    for index in range(3):\\n        parts.append(str(index))\\n    combined = ''\\n    for part in parts:\\n        combined += part + ';'\\n    return [combined, ''.join(parts), len(combined)]\\n\\n\\ndef op_string_compare_and_hash():\\n    first, second = 'abc', 'ab' + 'c'\\n    mapping = {first: 1}\\n    return [first == second, mapping[second], hash(first) == hash(second), sorted(['b', 'A', 'a', 'B'])]\\n\\n\\ndef op_string_identity():\\n    # **已知差异（docs/limitations.md）**：CPython 把 `'ab' + 'c'` 常量折叠成同一个 `'abc'` 对象 -> True；\\n    # AOT 在运行时拼接 -> 新对象 -> False。字符串身份不是语言保证，这里单独观察。\\n    return ('ab' + 'c') is 'abc'\\n\\n\\ndef op_multiline_and_escapes():\\n    text = '''line1\\nline2'''\\n    escaped = 'tab\\\\there\\\\nnew'\\n    return [text.splitlines(), escaped.splitlines(), len(escaped), repr('q\\\\'q')]\\n\\n\\ndef op_str_multiplication():\\n    pattern = 'ab'\\n    return [pattern * 3, 3 * pattern, pattern * 0, '-' * 4]\\n\"\nFUNCS = [\"op_fstring_basic\",\"op_fstring_specs\",\"op_fstring_conversions\",\"op_fstring_nested\",\"op_percent_format\",\"op_str_format_method\",\"op_string_methods\",\"op_string_slicing\",\"op_unicode_strings\",\"op_bytes_basics\",\"op_string_concat_loop\",\"op_string_compare_and_hash\",\"op_multiline_and_escapes\",\"op_str_multiplication\"]\n\ntmp = Path(tempfile.mkdtemp(prefix=\"cratix_str_\"))\nsrc_path = tmp / \"str_mod.py\"\nsrc_path.write_text(SOURCE, encoding=\"utf-8\")\nmc = driver.compile_module(src_path, \"str_mod\")\nif not mc.module_ok:\n    print(json.dumps({\"ok\": False, \"why\": \"module_ok\", \"reason\": mc.module_reason}))\n    sys.exit(0)\npyd = driver.build_pyd(mc, tmp)\naot = loader.load_compiled_module(pyd, mc.init_symbol)\nns = {\"__name__\": \"str_source\"}\nexec(compile(SOURCE, str(src_path), \"exec\"), ns)\n\nbad = []\nfor name in FUNCS:\n    try:\n        expected = [\"ok\", repr(ns[name]())]\n    except BaseException as exc:\n        expected = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    try:\n        actual = [\"ok\", repr(getattr(aot, name)())]\n    except BaseException as exc:\n        actual = [\"exc\", type(exc).__name__, str(exc)[:120]]\n    if expected != actual:\n        bad.append({\"op\": name, \"expected\": expected, \"actual\": actual})\n\nprint(json.dumps({\n    \"ok\": True,\n    \"checked\": len(FUNCS),\n    \"bad\": bad,\n    \"fallback\": sorted(mc.fallback_names),\n    \"identity_source\": bool(ns[\"op_string_identity\"]()),\n    \"identity_aot\": bool(getattr(aot, \"op_string_identity\")()),\n}, ensure_ascii=False))"


@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class StringFormattingTest(unittest.TestCase):

    def test_strings_and_formatting(self):
        with tempfile.TemporaryDirectory(prefix="cratix_strrun_") as tmp:
            script = Path(tmp) / "child.py"
            script.write_text(CHILD, encoding="utf-8")
            env = dict(os.environ)
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            env["PYTHONIOENCODING"] = "utf-8"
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
            # **已知差异钉住** ✅：源码 True（常量折叠 ✅）/ AOT False（运行时拼接 ✅）
            self.assertTrue(data["identity_source"], "源码侧应当因常量折叠得到 True")
            self.assertFalse(data["identity_aot"], "AOT 侧应为 False（与 docs/limitations.md 一致）")


if __name__ == "__main__":
    unittest.main()
