"""`pyproject.toml` 的打包契约（#473）。

为什么值得钉：`cratix` 安装后要**能找到 stub 的 C 源码**（编译引导器）和**运行时引导脚本** ——
这靠 `[tool.setuptools.package-data]` 的 glob 保证。少一条，装出来的包在 `cratix build` 时就会报
"stub 源码缺失"，而这种问题**只在安装形态下出现**，在仓库里跑测试永远看不见。

> 说明：本机没装 `setuptools`（`pip install .` 需要联网拉构建依赖），所以这里只校验**元数据与打包声明**，
> 不真的构建 wheel —— 真构建留给有网络的 CI。
"""
from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PyprojectTest(unittest.TestCase):

    def setUp(self):
        self.data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    def test_project_metadata(self):
        project = self.data["project"]
        self.assertEqual(project["name"], "cratix")
        self.assertTrue(project["version"])
        self.assertTrue(project["description"])
        # **readme 要指到真实文件**：PyPI / pip show 的长描述靠它
        self.assertEqual(project["readme"], "README.md")
        self.assertTrue((ROOT / project["readme"]).is_file(), "readme 指向的文件不存在")
        self.assertIn(">=3.12", project["requires-python"])
        self.assertEqual(project["scripts"]["cratix"], "cratix.cli:main")
        self.assertGreaterEqual(len(project["classifiers"]), 5, "classifiers 太少")
        self.assertTrue(any(c.startswith("Operating System :: Microsoft :: Windows") for c in project["classifiers"]))

    def test_package_data_covers_stub_and_runtime(self):
        data = self.data["tool"]["setuptools"]["package-data"]["cratix"]
        self.assertIn("stub/**/*", data, "装出来的包会缺 stub 的 C 源码 -> 无法构建")
        self.assertIn("runtime/*.py", data, "装出来的包会缺运行时引导脚本")
        # 这些文件**真的**存在（glob 指到空目录时上面那条也过不了这个）
        stub_dir = ROOT / "src" / "cratix" / "stub"
        self.assertTrue(any(stub_dir.glob("*.c")), "stub 目录里没有 .c")
        self.assertTrue(any((ROOT / "src" / "cratix" / "runtime").glob("*.py")), "runtime 目录里没有 .py")

    def test_src_layout_declared(self):
        tool = self.data["tool"]["setuptools"]
        self.assertEqual(tool["package-dir"], {"": "src"})
        self.assertEqual(tool["packages"]["find"]["where"], ["src"])


if __name__ == "__main__":
    unittest.main()
