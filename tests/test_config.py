"""配置读取与校验的单元测试。"""

from __future__ import annotations

import textwrap
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.config import ConfigError, load_config


class ConfigTest(unittest.TestCase):
    def _write(self, root: Path, body: str) -> Path:
        path = root / "cratix.toml"
        path.write_text(textwrap.dedent(body), encoding="utf-8")
        return path

    def test_minimal_config(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pkg").mkdir()
            (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
            path = self._write(
                root,
                """
                [project]
                name = "demo"
                version = "1.2.3"
                entry = "pkg.app:main"
                """
            )
            cfg = load_config(path)
            self.assertEqual(cfg.name, "demo")
            self.assertEqual(cfg.version, "1.2.3")
            self.assertEqual(cfg.entry_module, "pkg.app")
            self.assertEqual(cfg.entry_attr, "main")
            self.assertEqual(cfg.targets, ["onefile"])

    def test_entry_must_be_module_attr(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, """[project]\nentry = "nocolon"\n""")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_entry_attr_must_be_identifier(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, """[project]\nentry = "pkg:a.b"\n""")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_unknown_target_rejected(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(
                root,
                """
                [project]
                entry = "pkg:main"
                [build]
                targets = ["weird"]
                """
            )
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_cli_override(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, """[project]\nentry = "pkg:main"\n""")
            cfg = load_config(path, {"target": ["onedir"], "entry": "pkg:other"})
            self.assertEqual(cfg.targets, ["onedir"])
            self.assertEqual(cfg.entry_attr, "other")

    # **`--icon` 以前只检查“文件存在”** ✅：非 .ico 一路进到 rc.exe ✅ ->
    # `RC2175 ... is not in 3.00 format` ✅（用户看不懂 ✅，还发生在构建后半段 ✅）。
    def test_icon_override_must_be_ico(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, """[project]\nentry = "pkg:main"\n""")
            bad = root / "bad.txt"
            bad.write_text("not an icon", encoding="utf-8")
            with self.assertRaises(ConfigError) as ctx:
                load_config(path, {"icon": str(bad)})
            self.assertIn("必须是 .ico", str(ctx.exception))

    def test_icon_override_must_exist(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, """[project]\nentry = "pkg:main"\n""")
            with self.assertRaises(ConfigError) as ctx:
                load_config(path, {"icon": str(root / "missing.ico")})
            self.assertIn("不存在", str(ctx.exception))

    # **ICO 头** ✅：PNG/文本改名成 .ico 以前一路进到 rc.exe -> RC2175（看不懂 + 构建后半段）。
    def test_icon_override_rejects_non_ico_content(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, """[project]\nentry = "pkg:main"\n""")
            fake = root / "fake.ico"
            fake.write_bytes(b"not an icon")
            with self.assertRaises(ConfigError) as ctx:
                load_config(path, {"icon": str(fake)})
            self.assertIn("不是有效的 .ico", str(ctx.exception))

    def test_icon_override_accepts_valid_header(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, """[project]\nentry = "pkg:main"\n""")
            good = root / "good.ico"
            # 1 张图标的目录项（16 字节）+ 一点数据
            good.write_bytes(bytes([0, 0, 1, 0, 1, 0]) + b"\x00" * 16 + b"\x00" * 8)
            cfg = load_config(path, {"icon": str(good)})
            self.assertEqual(str(cfg.icon), str(good))

    def test_icon_override_must_not_be_empty(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, """[project]\nentry = "pkg:main"\n""")
            empty = root / "empty.ico"
            empty.write_bytes(b"")
            with self.assertRaises(ConfigError) as ctx:
                load_config(path, {"icon": str(empty)})
            self.assertIn("为空", str(ctx.exception))

    # **name/version 会拼进产物文件名** ✅：带 / 或 \\ 时构建会把产物写到 public 之外 ✅，
    # 而 verify 又按 glob 取到旧产物 -> 验错对象 ✅（实测 name="../evil" ✅）。
    def test_product_name_rejects_path_separators(self):
        for bad in ("a/b", "..\\evil", "x?y"):
            with self.subTest(name=bad), TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = self._write(root, '[project]\nname = "' + bad.replace('\\', '\\\\') + '"\nentry = "pkg:main"\n')
                with self.assertRaises(ConfigError) as ctx:
                    load_config(path)
                self.assertIn("保留字符", str(ctx.exception))

    def test_version_rejects_path_separators(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nname = "ok"\nversion = "1.0/rc1"\nentry = "pkg:main"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("保留字符", str(ctx.exception))

    def test_unicode_name_and_prerelease_version_allowed(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nname = "我的 应用"\nversion = "1.2.3-beta.1+build5"\nentry = "pkg:main"\n')
            cfg = load_config(path)
            self.assertEqual(cfg.name, "我的 应用")
            self.assertEqual(cfg.version, "1.2.3-beta.1+build5")

    def test_config_icon_also_validated(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bad.txt").write_text("not an icon", encoding="utf-8")
            path = self._write(
                root,
                """
                [project]
                entry = "pkg:main"
                [build]
                icon = "bad.txt"
                """
            )
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("必须是 .ico", str(ctx.exception))


    # **TOML 类型**：引号写错是最常见的配置事故 —— `console = "false"` 以前会变成 True（正好写反）。
    def test_console_must_be_bool(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[build]\nconsole = "false"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("true / false", str(ctx.exception))

    def test_console_false_is_accepted(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[build]\nconsole = false\n')
            self.assertFalse(load_config(path).console)

    def test_targets_must_be_str_list(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[build]\ntargets = "onedir"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("字符串数组", str(ctx.exception))

    def test_payload_lists_must_be_str_lists(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\nexclude_modules = "json"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("[payload] exclude_modules", str(ctx.exception))

    def test_compiler_lists_must_be_str_lists(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[compiler]\npackages = "requests"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("[compiler] packages", str(ctx.exception))

    def test_sections_must_be_tables(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, 'project = "x"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("TOML 表", str(ctx.exception))


    # **未知项不能静默生效**：拼错 targets -> target 会一路用默认值构建。
    def test_unknown_key_typo_is_error_with_suggestion(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[build]\ntarget = ["onedir"]\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            msg = str(ctx.exception)
            self.assertIn("target", msg)
            self.assertIn("targets", msg)

    def test_unknown_key_without_similar_name_is_warning(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\ndescription = "hello"\nentry = "pkg:main"\n')
            cfg = load_config(path)
            self.assertTrue(any("description" in line for line in cfg.warnings), cfg.warnings)

    def test_unknown_section_typo_is_error(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[buld]\ntargets = ["onedir"]\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("[build]", str(ctx.exception))

    def test_unknown_section_without_similar_name_is_warning(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[tool.other]\nx = 1\n')
            cfg = load_config(path)
            self.assertTrue(any("[tool]" in line for line in cfg.warnings), cfg.warnings)

    def test_key_outside_section_is_error(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, 'name = "x"\n[project]\nentry = "pkg:main"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("[project]", str(ctx.exception))

    def test_reserved_compiler_keys_warn(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[compiler]\npackages = ["requests"]\n')
            cfg = load_config(path)
            self.assertTrue(any("预留项" in line for line in cfg.warnings), cfg.warnings)

    def test_qt_keep_plugins_is_warned_as_reserved(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\nqt_keep_plugins = ["platforms/qwindows.dll"]\n')
            cfg = load_config(path)
            self.assertTrue(any("qt_keep_plugins" in line and "预留项" in line for line in cfg.warnings), cfg.warnings)

    def test_empty_targets_is_error(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[build]\ntargets = []\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("空数组", str(ctx.exception))


    # **动态导入的显式清单**（`[payload] include_modules`）。
    # **CRATIX_CONFIG 环境变量**：文档写着优先级最高，但以前构建期会被 cfg.policy 覆盖掉。
    def test_cratix_config_env_is_honored(self):
        import os
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / 'proj'
            root.mkdir()
            path = self._write(root, '[project]\nname = "envcfg"\nversion = "1.2.3"\nentry = "pkg:main"\n')
            old = os.environ.get('CRATIX_CONFIG')
            os.environ['CRATIX_CONFIG'] = str(path)
            try:
                from cratix.config import find_config
                self.assertEqual(find_config(), path.resolve())
                self.assertEqual(load_config().name, 'envcfg')
            finally:
                if old is None:
                    os.environ.pop('CRATIX_CONFIG', None)
                else:
                    os.environ['CRATIX_CONFIG'] = old

    def test_cratix_config_env_missing_is_error(self):
        import os
        with TemporaryDirectory() as tmp:
            old = os.environ.get('CRATIX_CONFIG')
            os.environ['CRATIX_CONFIG'] = str(Path(tmp) / 'nope.toml')
            try:
                from cratix.config import find_config
                with self.assertRaises(ConfigError) as ctx:
                    find_config()
                self.assertIn('CRATIX_CONFIG', str(ctx.exception))
            finally:
                if old is None:
                    os.environ.pop('CRATIX_CONFIG', None)
                else:
                    os.environ['CRATIX_CONFIG'] = old

    def test_include_modules_accepted(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_modules = ["pluggy"]\n')
            self.assertEqual(load_config(path).include_modules, ["pluggy"])

    def test_include_modules_must_be_list(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_modules = "pluggy"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("字符串数组", str(ctx.exception))

    def test_include_modules_must_be_top_level_names(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_modules = ["pluggy._hooks"]\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("顶层模块名", str(ctx.exception))

    def test_include_modules_cli_override_merges(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_modules = ["pluggy"]\n')
            cfg = load_config(path, {"include_modules": ["yaml", "pluggy"]})
            self.assertEqual(cfg.include_modules, ["pluggy", "yaml"])

    def test_include_modules_cli_override_validated(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path, {"include_modules": ["pkg.sub"]})
            self.assertIn("--include-module", str(ctx.exception))

    def test_include_files_accepted(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_files = ["app/*.txt"]\n')
            self.assertEqual(load_config(path).include_files, ["app/*.txt"])

    def test_include_files_absolute_is_error(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_files = ["C:/x/*.txt"]\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("相对路径", str(ctx.exception))

    def test_include_files_parent_dir_is_error(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_files = ["../x/*.txt"]\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path)
            self.assertIn("不能包含 ..", str(ctx.exception))

    def test_include_files_cli_override_merges(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_files = ["app/*.txt"]\n')
            cfg = load_config(path, {"include_files": ["assets/*.json", "app/*.txt"]})
            self.assertEqual(cfg.include_files, ["app/*.txt", "assets/*.json"])

    def test_include_files_cli_override_validated(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n')
            with self.assertRaises(ConfigError) as ctx:
                load_config(path, {"include_files": ["/abs/*.txt"]})
            self.assertIn("--include-file", str(ctx.exception))

    def test_include_modules_stdlib_is_warned(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self._write(root, '[project]\nentry = "pkg:main"\n[payload]\ninclude_modules = ["json"]\n')
            cfg = load_config(path)
            self.assertTrue(any("标准库" in line for line in cfg.warnings), cfg.warnings)


if __name__ == "__main__":
    unittest.main()