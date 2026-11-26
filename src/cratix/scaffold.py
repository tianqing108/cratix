"""项目脚手架 ✅（`cratix init` ✅）。

生成一个**最小可用**的 cratix 项目 ✅：
    <dir>/cratix.toml     配置 ✅
    <dir>/<pkg>/__init__.py
    <dir>/<pkg>/app.py    入口 ✅
    <dir>/README.md       构建与运行说明 ✅
"""

from __future__ import annotations

from pathlib import Path

TOML_TEMPLATE = """
[project]
name = "{name}"
version = "0.1.0"
entry = "{pkg}.app:main"

[build]
targets = ["onefile", "onedir"]
console = true

[compiler]
# pyc = 只打包字节码；aot = 用自研编译器把项目模块编成原生扩展（更快）
backend = "pyc"
# on = 差分探针（源码版 vs AOT 版命名空间比对）；off = 关掉；strict = 不一致就失败
probe = "on"
# 严格模式：任何函数/模块回退都让构建失败（CI 里建议开）
# strict_aot = true
# 严格模式白名单：回退原因含这些关键字时**不算失败**（按子串匹配）
# 例：项目里有生成器/async 时可以放行它们，其余回退仍然拦截
# strict_aot_allow = ["生成器", "async"]

[payload]
# 想进一步瘦身可以裁掉用不到的模块/标准库/第三方包
exclude_modules = []
exclude_stdlib = []
exclude_packages = []
"""

# **注意** ✅：模板里含 docstring ✅ —— 外层用单引号 ✅（避免三引号嵌套 ✅ ✅）。

def scaffold(target: Path, name: str | None = None, package: str | None = None,
             force: bool = False) -> tuple[list, list]:
    """生成项目骨架。返回 (创建的文件, 跳过的文件)。

    **已存在的文件默认不覆盖**（实测踩过：静默重写把用户改过的 cratix.toml 冲掉）。
    要强制覆盖传 force=True。
    """
    target = Path(target)
    name = name or target.name or "demo"
    package = package or "app"
    pkg_dir = target / package
    pkg_dir.mkdir(parents=True, exist_ok=True)

    created = []
    skipped = []

    def _write(path: Path, text: str) -> None:
        if path.exists() and not force:
            skipped.append(path)
            return
        path.write_text(text, encoding="utf-8")
        created.append(path)

    _write(target / "cratix.toml", TOML_TEMPLATE.format(name=name, pkg=package))
    _write(pkg_dir / "__init__.py", INIT_PY.format(pkg=package))
    _write(pkg_dir / "app.py", APP_PY.format(pkg=package))
    _write(target / "README.md", README.format(name=name))

    return created, skipped

INIT_PY = '"""' + "{pkg} 示例包。" + '"""' + "\n"

APP_PY = '"""' + "{pkg} 的入口 ✅ —— 被打包成 exe ✅。" + '"""' + """

import sys


def greet(name: str = "world") -> str:
    return f"hello, {{name}}"


def main() -> int:
    sys.stdout.write(greet() + "\\n")
    return 0
"""

README = """
# {name}

## 构建

```powershell
$env:PYTHONPATH = "<cratix 仓库>/src"
python -m cratix build --config cratix.toml
```

产物在 `build/public/` ✅：`{name}_0.1.0.exe`（单文件 ✅）与 `{name}_0.1.0/`（目录版 ✅）。

## 运行

```powershell
./build/public/{name}_0.1.0.exe
```

## 验收

```powershell
python -m cratix verify --config cratix.toml --zero-disk
```
"""