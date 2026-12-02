"""cratix.toml 配置读取与校验。

配置是**唯一**的裁剪/裁剪表来源（见 packaging/defaults.py）：
    [project]  name / version / entry
    [build]    targets / console / icon / root
    [compiler] backend / probe / scope / packages / skip
    [payload]  裁剪表（exclude_* / native_in_package / project_tops）
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG_NAME = "cratix.toml"


class ConfigError(Exception):
    """配置错误（用法错误 → 退出码 3）。"""


@dataclass
class Config:
    path: Path
    project_root: Path
    name: str
    version: str
    entry: str
    entry_module: str
    entry_attr: str
    targets: list[str] = field(default_factory=lambda: ["onefile"])
    console: bool = False
    # **UAC 级别**（#475）：写进应用清单的 requestedExecutionLevel
    uac: str = "asInvoker"
    icon: Path | None = None
    # **并发压缩路数** ✅：0 = 自动（CPU 一半、上限 8）✅；1 = 串行（低配机器/CI 限流）✅。
    jobs: int = 0
    backend: str = "pyc"
    probe: str = "on"
    # **AOT 严格模式** ✅：任何函数回退 / 模块回退都算构建失败 ✅（CI 用 ✅）
    strict_aot: bool = False
    # 严格模式白名单：允许"已知可接受"的回退（按原因子串匹配）
    strict_aot_allow: list = field(default_factory=list)
    scope: str = "project"
    packages: list[str] = field(default_factory=list)
    skip: list[str] = field(default_factory=list)
    policy: dict = field(default_factory=dict)
    # **动态导入/插件式依赖的显式清单**（顶层模块名）—— 静态扫描看不见的第三方依赖
    include_modules: list = field(default_factory=list)
    # **项目数据文件**（相对项目根的 glob）—— 应用用 Path(__file__) 读的模板/词表等
    include_files: list = field(default_factory=list)
    ext_scope: str = "all"
    stdlib_scope: str = "all"
    compile_only: bool = False
    # 配置里的“非致命但容易踩”的信息（未知项 / 预留项），由 CLI 打印
    warnings: list = field(default_factory=list)

    @property
    def build_dir(self) -> Path:
        return self.project_root / "build" / "cratix"

    @property
    def out_dir(self) -> Path:
        return self.project_root / "build" / "public"


def _split_entry(entry: str) -> tuple[str, str]:
    """校验 module:attr —— attr 必须是单个标识符（不做点号路径 ✅ 与 cypack 同口径 ✅）。"""
    if not entry or ":" not in entry:
        raise ConfigError(f"entry 必须是 module:attr 形式：{entry!r}")
    module, _, attr = entry.partition(":")
    if not module or not attr:
        raise ConfigError(f"entry 必须是 module:attr 形式：{entry!r}")
    if ":" in attr:
        raise ConfigError(f"entry 的 attr 不能含冒号：{entry!r}")
    if not attr.isidentifier():
        raise ConfigError(f"entry 的 attr 必须是单个标识符：{entry!r}")
    if module != module.strip() or attr != attr.strip():
        raise ConfigError(f"entry 不能含首尾空白：{entry!r}")
    return module, attr


def _validated_icon(icon: Path) -> Path:
    """图标校验（配置文件与 `--icon` 走同一条路 ✅）。

    **以前只有配置文件的图标会校验** ✅：`--icon foo.txt` 一路进到 rc.exe ✅ ->
    `RC2175 ... is not in 3.00 format` ✅（用户看不懂 ✅，还发生在构建后半段 ✅）。
    """
    if not icon.is_file():
        raise ConfigError(f"图标文件不存在：{icon}")
    if icon.suffix.lower() != ".ico":
        raise ConfigError(f"图标必须是 .ico：{icon}")
    if icon.stat().st_size == 0:
        raise ConfigError(f"图标文件为空：{icon}")
    # **ICO 头也要验** ✅：`bad.ico` 里塞文本/PNG 时 ✅，以前一路进到 rc.exe ✅ ->
    # `RC2175 : resource file ... is not in 3.00 format` ✅（用户看不懂 ✅，还发生在构建后半段 ✅）。
    # ICO 头：reserved=0 / type=1 / count>=1，随后是 16 字节/张的目录项 ✅。
    import struct

    try:
        with icon.open("rb") as fh:
            head = fh.read(6)
            size = icon.stat().st_size
    except OSError as exc:
        raise ConfigError(f"图标文件读不了：{icon}（{exc}）") from exc
    if len(head) < 6:
        raise ConfigError(f"图标文件不是有效的 .ico（文件头太短）：{icon}")
    reserved, kind, count = struct.unpack("<HHH", head)
    if reserved != 0 or kind != 1 or count < 1:
        raise ConfigError(
            f"图标文件不是有效的 .ico（缺少 ICO 头）：{icon}\n"
            "  期望文件头是 00 00 01 00 <图标数量>；把 PNG/文本改名成 .ico 会在这里被拦下。"
        )
    if size < 6 + 16 * count:
        raise ConfigError(f"图标文件不完整（目录项缺失）：{icon}")
    return icon


# **产物文件名由 <name>_<version>.exe 拼出来** ✅：这两个值里出现文件名保留字符时 ✅
# Windows 会把它们当**路径分隔符/通配** ✅ —— 实测 name="../evil" 时构建成功 ✅、
# 产物写到 build/（public 之外）✅，而 verify 又按 glob 取到**旧产物** ✅ -> 验错对象 ✅。
_BAD_FILENAME_CHARS = set('<>:"/\\|?*')


def _validated_product_part(value: str, label: str) -> str:
    """校验会进产物文件名的 name / version ✅（不允许路径分隔符与文件名保留字符 ✅）。"""
    if not value.strip():
        raise ConfigError(f"{label}不能为空或全是空白")
    bad = sorted({ch for ch in value if ch in _BAD_FILENAME_CHARS or ord(ch) < 32})
    if bad:
        shown = " ".join(repr(ch) for ch in bad)
        raise ConfigError(
            f"{label}不能包含文件名保留字符（{shown}）：{value!r} —— "
            "产物文件名是 <name>_<version>.exe，带 / 或 \\ 会把产物写到 build/public 之外"
        )
    return value


# **TOML 类型必须校验** ✅ —— 引号写错是最常见的配置事故 ✅：
# `console = "false"` 以前走 `bool("false")` -> **True**（窗口形态刚好写反 ✅，还没有任何提示 ✅）；
# `targets = "onedir"` 被 `list()` 拆成字符 -> 报 "未知构建目标：o" ✅；
# `exclude_modules = "json"` 被 `tuple()` 拆成字符 -> 静默裁掉 j/s/o/n 开头的模块 ✅。
def _expect_table(value, label: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"[{label}] 必须是 TOML 表（[section] 表头）：收到 {value!r}")
    return value


def _expect_str(value, label: str, default: str = "") -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"{label} 必须是字符串（TOML 里要加引号）：收到 {value!r}")
    return value


def _expect_bool(value, label: str, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConfigError(f"{label} 必须是 true / false（TOML 布尔值，不要加引号）：收到 {value!r}")
    return value


def _expect_str_list(value, label: str, example: str = '["onefile"]') -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ConfigError(f"{label} 必须是字符串数组（例如 {example}）：收到 {value!r}")
    bad = [item for item in value if not isinstance(item, str)]
    if bad:
        raise ConfigError(f"{label} 里只能是字符串：收到 {bad[0]!r}")
    return list(value)


# **已知配置项** ✅ —— 未知项不再静默忽略 ✅：
# 拼错成 `target`（少个 s）时会一路用默认值构建 ✅，用户以为改了配置 ✅（实测 ✅）。
_KNOWN_SECTIONS = {
    "project": {"name", "version", "entry"},
    "build": {"targets", "console", "icon", "root", "jobs", "uac"},
    "compiler": {"backend", "probe", "strict_aot", "strict_aot_allow", "scope", "packages", "skip"},
    "payload": {
        "exclude_modules", "exclude_stdlib", "exclude_stdlib_extensions",
        "exclude_packages", "qt_keep_plugins", "native_in_package", "project_tops",
        "include_modules", "include_files", "ext_scope", "stdlib_scope",
    },
}
# **预留但还没实现** ✅：先响亮地提示 ✅，别让用户以为设了就生效 ✅（PLAN 里有、代码里没接 ✅）。
_UNIMPLEMENTED_KEYS = {
    "compiler": {"scope", "packages", "skip"},
    # Qt 插件最小集还没接（upstream_trims 里有清单，payload 目前只收 PySide6 纯 Python 部分）
    "payload": {"qt_keep_plugins"},
}


def _check_unknown_keys(data: dict, warnings: list) -> None:
    """未知配置项 / 段：**像拼错的直接报错**（带建议 ✅），纯附加信息记 warning ✅。"""
    import difflib

    sections = list(_KNOWN_SECTIONS)
    for key in data:
        if key in _KNOWN_SECTIONS:
            continue
        # 段外裸键：`name = "x"` 写在第一个表头之前（TOML 里很常见的失误）
        owner = next((name for name, keys in _KNOWN_SECTIONS.items() if key in keys), None)
        if owner:
            raise ConfigError(
                f"配置项 {key!r} 写在了段外：它属于 [{owner}]（先写 [{owner}] 表头，再写 {key} = ...）"
            )
        close = difflib.get_close_matches(str(key), sections, n=1, cutoff=0.6)
        if close:
            raise ConfigError(
                f"未知配置段 [{key}]（你是不是想写 [{close[0]}]？）；"
                "cratix.toml 支持：project / build / compiler / payload"
            )
        warnings.append(f"未知配置段 [{key}] 已忽略（cratix.toml 支持：project / build / compiler / payload）")

    for section, keys in _KNOWN_SECTIONS.items():
        table = data.get(section)
        if not isinstance(table, dict):
            continue  # 类型错误由 _expect_table 报（这里不抢先）
        for key in table:
            if key in keys:
                continue
            close = difflib.get_close_matches(str(key), sorted(keys), n=1, cutoff=0.6)
            if close:
                raise ConfigError(
                    f"[{section}] 未知配置项 {key!r}（你是不是想写 {close[0]!r}？）；"
                    f"[{section}] 支持：{', '.join(sorted(keys))}"
                )
            warnings.append(
                f"[{section}] 未知配置项 {key!r} 已忽略；[{section}] 支持：{', '.join(sorted(keys))}"
            )
        for key in sorted(set(_UNIMPLEMENTED_KEYS.get(section, ())) & set(table)):
            warnings.append(f"[{section}] {key} 是预留项（当前还没实现），本次构建不会生效")


def _validated_include_files(patterns, label: str = "[payload] include_files") -> list:
    """`include_files` 的校验（配置文件与 `--include-file` 共用 ✅）。"""
    result = [str(pattern) for pattern in patterns]
    for pattern in result:
        pat = Path(pattern)
        if not pattern.strip():
            raise ConfigError(label + " 不能有空字符串")
        # **Windows 的 `/abs` 不是 is_absolute()** ✅：盘符/根前缀都要拒绝 ✅。
        if pat.is_absolute() or pat.drive or pat.root:
            raise ConfigError(label + " 必须是项目根下的相对路径/通配符：" + repr(pattern))
        if ".." in pat.parts:
            raise ConfigError(label + " 不能包含 ..（会跑出项目目录）：" + repr(pattern))
    return result


def _validated_include_modules(names, warnings: list, label: str) -> list:
    """`include_modules` 的校验（配置文件与 `--include-module` 共用 ✅）。"""
    bad = [name for name in names if not str(name).isidentifier()]
    if bad:
        raise ConfigError(
            label + " 只能写顶层模块名（例如 \"pluggy\"；不要写包内路径）："
            + ", ".join(repr(name) for name in bad)
        )
    stdlib_names = [name for name in names if name in getattr(sys, "stdlib_module_names", ())]
    if stdlib_names:
        warnings.append(label + " 里的标准库模块无需声明（已经自带）：" + ", ".join(stdlib_names))
    return [str(name) for name in names]


def find_config(start: Path | None = None) -> Path | None:
    """找配置：**CRATIX_CONFIG 环境变量优先**，否则从当前目录向上找 cratix.toml（最多 5 层）。

    环境变量以前只有 `defaults.load_policy()`（导入期）认 ✅ —— 构建期的 `apply_policy(cfg.policy)`
    会覆盖它 ✅ -> 设了 `CRATIX_CONFIG` 也不生效 ✅（文档却写着“优先级最高” ✅）。现在统一到这里 ✅。
    """
    env_path = os.environ.get("CRATIX_CONFIG")
    if env_path and env_path.strip():
        candidate = Path(env_path.strip()).expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        candidate = candidate.resolve()
        if not candidate.is_file():
            raise ConfigError(f"CRATIX_CONFIG 指向的文件不存在：{candidate}")
        return candidate
    cur = (start or Path.cwd()).resolve()
    for _ in range(5):
        candidate = cur / DEFAULT_CONFIG_NAME
        if candidate.is_file():
            return candidate
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def load_config(path: Path | None = None, overrides: dict | None = None) -> Config:
    """读取并校验配置。overrides 覆盖 CLI 显式给出的值（None 表示未指定）。"""
    overrides = overrides or {}
    if path is None:
        path = find_config()
    if path is None:
        raise ConfigError("找不到 cratix.toml（用 --config 指定）")
    path = Path(path).resolve()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 配置错误统一转成 ConfigError
        raise ConfigError(f"配置解析失败：{path}：{exc}（TOML 语法错误；对照 README 配置一节，或 cratix init 生成模板照抄）") from exc

    project = _expect_table(data.get("project"), "project")
    build = _expect_table(data.get("build"), "build")
    compiler = _expect_table(data.get("compiler"), "compiler")
    payload = _expect_table(data.get("payload"), "payload")
    _warnings: list = []
    _check_unknown_keys(data, _warnings)

    _name_raw = _expect_str(project.get("name"), "[project] name")
    _version_raw = _expect_str(project.get("version"), "[project] version")
    name = _validated_product_part(_name_raw or path.parent.name, "项目名（[project] name）")
    version = _validated_product_part(_version_raw or "0.0.0", "版本号（[project] version）")
    entry = _expect_str(project.get("entry"), "[project] entry")
    entry_module, entry_attr = _split_entry(entry)

    root = Path(_expect_str(build.get("root"), "[build] root", "."))
    project_root = (path.parent / root).resolve()
    if not project_root.is_dir():
        raise ConfigError(f"项目根不存在：{project_root}")

    targets = _expect_str_list(build.get("targets"), "[build] targets")
    if "targets" in build and not targets:
        raise ConfigError("[build] targets 不能是空数组：至少写一个（onefile / onedir）")
    if not targets:
        targets = ["onefile"]
    for target in targets:
        if target not in ("onefile", "onedir"):
            raise ConfigError(f"未知构建目标：{target}（可选 onefile / onedir）")

    icon_raw = _expect_str(build.get("icon"), "[build] icon")
    icon = _validated_icon((path.parent / icon_raw).resolve()) if icon_raw else None

    console = _expect_bool(build.get("console"), "[build] console", False)
    # **UAC 级别**（#475）：`asInvoker`（默认 ✅）/ `admin`（需提权 ✅）/ `highest`（能提就提 ✅）。
    # 它写在应用清单的 `requestedExecutionLevel` 里 ✅ —— 没清单的程序提权行为全靠猜 ✅。
    _uac_raw = _expect_str(build.get("uac"), "[build] uac", "asInvoker").strip().lower()
    _uac_map = {"asinvoker": "asInvoker", "admin": "requireAdministrator", "highest": "highestAvailable"}
    if _uac_raw not in _uac_map:
        raise ConfigError(
            "[build] uac 只支持 asInvoker / admin / highest；收到：" + repr(_uac_raw)
        )
    uac = _uac_map[_uac_raw]
    # **并发压缩路数** ✅：`jobs = 0` 自动 ✅、`jobs = 1` 串行 ✅（负数和布尔值都不行 ✅）。
    _jobs_raw = build.get("jobs", 0)
    if isinstance(_jobs_raw, bool) or not isinstance(_jobs_raw, int) or _jobs_raw < 0:
        raise ConfigError(
            "[build] jobs 必须是 >= 0 的整数（0 = 自动；1 = 串行）；收到：" + repr(_jobs_raw)
        )
    jobs = _jobs_raw

    backend = _expect_str(compiler.get("backend"), "[compiler] backend", "pyc")
    if backend not in ("pyc", "aot"):
        raise ConfigError(f"未知编译后端：{backend}（可选 pyc / aot）")
    probe = _expect_str(compiler.get("probe"), "[compiler] probe", "on")
    if probe not in ("on", "off", "strict"):
        raise ConfigError(f"未知 probe 模式：{probe}（可选 on / off / strict）")
    _strict_aot = _expect_bool(compiler.get("strict_aot"), "[compiler] strict_aot", False)
    _strict_allow = _expect_str_list(compiler.get("strict_aot_allow"), "[compiler] strict_aot_allow", '["生成器"]')

    # **[payload] 的裁剪表必须是字符串数组** ✅：写成字符串会被 tuple("json") 拆成字符 ✅
    # -> 以 j/s/o/n 开头的模块被静默裁掉 ✅（实测 ✅）。
    for _key in (
        "exclude_modules", "exclude_stdlib", "exclude_stdlib_extensions",
        "exclude_packages", "qt_keep_plugins", "native_in_package", "project_tops",
    ):
        if _key in payload:
            _expect_str_list(payload[_key], "[payload] " + _key, '["json"]')

    # **动态导入/插件式依赖的显式清单** ✅：静态扫描看不见的第三方包靠它进载荷 ✅
    # （以前只能“靠宿主机器上装着” ✅ —— 换台机器就 ModuleNotFoundError ✅）。
    _include_modules = _validated_include_modules(
        _expect_str_list(payload.get("include_modules"), "[payload] include_modules", '["pluggy"]'),
        _warnings,
        "[payload] include_modules",
    )

    # **标准库 C 扩展的收录口径** ✅：
    #   all（默认 ✅）—— 收全部 DLLs/*.pyd ✅（动态 import 也能跑 ✅）；
    #   closure —— 只收**模块闭包里出现过的** ✅（hello 这种小工具能省下 tcl/tk/libcrypto 等 ✅ 约 5 MB ✅）。
    _ext_scope = _expect_str(payload.get("ext_scope"), "[payload] ext_scope", "all").strip()
    if _ext_scope not in ("all", "closure"):
        raise ConfigError('[payload] ext_scope 只能是 "all" 或 "closure"（当前：' + _ext_scope + '）')

    _stdlib_scope = _expect_str(payload.get("stdlib_scope"), "[payload] stdlib_scope", "all").strip()
    if _stdlib_scope not in ("all", "closure"):
        raise ConfigError('[payload] stdlib_scope 只能是 "all" 或 "closure"（当前：' + _stdlib_scope + '）')

    # **项目数据文件** ✅（相对项目根的 glob ✅）：应用用 `Path(__file__)` 读模板/词表等 ✅。
    _include_files = _validated_include_files(
        _expect_str_list(payload.get("include_files"), "[payload] include_files", '["app/*.json"]')
    )

    cfg = Config(
        path=path,
        project_root=project_root,
        name=name,
        version=version,
        entry=entry,
        entry_module=entry_module,
        entry_attr=entry_attr,
        targets=targets,
        console=console,
        uac=uac,
        icon=icon,
        jobs=jobs,
        backend=backend,
        probe=probe,
        scope=_expect_str(compiler.get("scope"), "[compiler] scope", "project"),
        packages=_expect_str_list(compiler.get("packages"), "[compiler] packages", '["requests"]'),
        skip=_expect_str_list(compiler.get("skip"), "[compiler] skip", '["模块名"]'),
        policy=payload,
        include_modules=_include_modules,
        include_files=_include_files,
        ext_scope=_ext_scope,
        stdlib_scope=_stdlib_scope,
        warnings=_warnings,
    )

    # CLI 覆盖
    if overrides.get("target"):
        cfg.targets = list(overrides["target"])
    if overrides.get("entry"):
        cfg.entry = str(overrides["entry"])
        cfg.entry_module, cfg.entry_attr = _split_entry(cfg.entry)
    if cfg.backend == "aot":
        cfg.strict_aot = _strict_aot
        cfg.strict_aot_allow = list(_strict_allow)
    if overrides.get("strict_aot") is not None:
        cfg.strict_aot = bool(overrides["strict_aot"])
        if overrides.get("strict_aot_allow"):
            cfg.strict_aot_allow = list(cfg.strict_aot_allow) + [
                str(item) for item in overrides["strict_aot_allow"]
            ]
    if overrides.get("console") is not None:
        cfg.console = bool(overrides["console"])
    if overrides.get("jobs") is not None:
        _jobs_ov = overrides["jobs"]
        if isinstance(_jobs_ov, bool) or not isinstance(_jobs_ov, int) or _jobs_ov < 0:
            raise ConfigError("[cratix] --jobs 必须是 >= 0 的整数（0 = 自动；1 = 串行）")
        cfg.jobs = _jobs_ov
    if overrides.get("icon"):
        cfg.icon = _validated_icon(Path(str(overrides["icon"])).resolve())
    if overrides.get("include_files"):
        _extra_files = [str(pattern) for pattern in overrides["include_files"]]
        cfg.include_files = _validated_include_files(
            list(dict.fromkeys(cfg.include_files + _extra_files)), "[cratix] --include-file"
        )
    if overrides.get("include_modules"):
        _extra = [str(name) for name in overrides["include_modules"]]
        # **去重且保持顺序** ✅：配置文件与 CLI 都写了同一个包时只收一次 ✅。
        cfg.include_modules = _validated_include_modules(
            list(dict.fromkeys(cfg.include_modules + _extra)), _warnings, "[cratix] --include-module"
        )
    if overrides.get("probe"):
        cfg.probe = str(overrides["probe"])
    if overrides.get("backend"):
        cfg.backend = str(overrides["backend"])
    if overrides.get("stdlib_scope"):
        _s_scope_ov = str(overrides["stdlib_scope"])
        if _s_scope_ov not in ("all", "closure"):
            raise ConfigError('--stdlib-scope 只能是 "all" 或 "closure"（当前：' + _s_scope_ov + '）')
        cfg.stdlib_scope = _s_scope_ov
    if overrides.get("compile_only"):
        cfg.compile_only = True
    if overrides.get("ext_scope"):
        _scope_ov = str(overrides["ext_scope"])
        if _scope_ov not in ("all", "closure"):
            raise ConfigError('--ext-scope 只能是 "all" 或 "closure"（当前：' + _scope_ov + '）')
        cfg.ext_scope = _scope_ov
    return cfg