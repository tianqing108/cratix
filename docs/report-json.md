# 机器可读输出（`--json` 与 `report.json`）

CI / 编辑器集成只需要看这里：**每个命令的 `--json` 契约**，以及磁盘上的 `report.json`。
所有 `--json` 模式下 **stdout 只有一份 JSON**（人读的提示走 stderr），解析不会被打断。

## 共同约定

- 编码：UTF-8；换行：`\n`；顶层是**对象**（不是数组）。
- 失败时**仍输出 JSON**（`ok: false` + `error`），退出码非零 —— 不要只靠退出码判断细节。
- 字段**只增不减**：新字段可能出现在任何版本，解析请按名字取、不要按下标。

## `cratix build --json`

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `ok` | bool | 构建是否成功 |
| `error` | string | 失败原因（成功时为空串） |
| `product` / `version` | string | 产品名与版本（来自 `[project]`） |
| `targets` | string[] | 产物路径（onefile / onedir） |
| `exe` / `exe_bytes` / `exe_sha256` | string / int / string | 主产物路径、字节数、SHA-256（onedir 时 `exe` 是目录、sha 为空） |
| `aot` | object | 函数级统计：`functions_aot` / `functions_fallback` / `ratio` … |
| `modules` | object | 模块级统计：`aot` / `pyc` / `fallback` |
| `entry_count` | int | 载荷条目数 |
| `timings` | object | 各阶段耗时（秒） |
| `total_seconds` | float | 总耗时 |
| `settings` | object | **构建时的实际设置**（#484）：`name` / `version` / `console` / `icon` / `uac` / `backend` / `targets_requested`。这些值都会**编进 exe**（版本资源 / 清单 / 子系统），事后无法从产物反推 |
| `strict_aot` | bool | 是否启用了严格 AOT |
| `missing_tops` | string[] | 静态 import 了但站点里找不到的第三方顶层包 |
| `empty_include_patterns` | string[] | `include_files` 里没匹配到任何文件的模式 |
| `report` | string | 对应 `report.json` 的路径 |
| `artifacts` | object[] | 产物明细 |

## `cratix explain --json`

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `modules` | object[] | 每模块 `{module, aot, fallback, module_ok, module_reason}` |
| `fallbacks` | object[] | 每回退函数 `{module, function, reason}` |
| `module_fallbacks` | object[] | 模块级回退 `{module, reason}` |
| `aot` / `fallback` | int | 函数计数 |
| `functions_aot` / `functions_fallback` | int | 同上（旧字段名，保留兼容） |
| `ratio` | float | AOT 占比 |
| `reasons` / `top_reasons` | object / object[] | 回退原因分布 |
| `generator_fallbacks` / `other_fallbacks` | int | 设计性回退（生成器/async）与真缺口 |

## `cratix doctor --json`

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `ok` | bool | 全部必检项通过 |
| `checks` | object[] | `{name, ok, detail}`，含 `Resource Compiler (rc.exe)` 等 |
| `failed` | string[] | 未通过的检查名 |
| `advisories` | string[] | 不影响构建的建议 |
| `toolchain` | object | 工具链摘要 |
| `caches` | object[] | 三处共享缓存 `{name, path, bytes}` |

## `cratix info --json`

输出**生效配置**（含命令行/环境变量覆盖后的值）：`config`、`project_root`、`product`、`entry`、`targets`、
`console`、`backend`、`probe`、`strict_aot`、`stdlib_scope`、`ext_scope`、`include_modules`、`include_files`、
`jobs`、`policy`、`site_roots`、`toolchain`、`last_build`、`warnings`。

## `cratix payload --json`

`payload`（总字节） / `total_uncompressed` / `total_compressed` / `entry_count` /
`by_category` / `by_top` / `top_entries`（占地方的条目）。

## `cratix deps --json`

`modules` / `module_count` / `file_count` / `unresolved` / `include_modules`。

## `cratix cache --json`

`caches`（`{name, path, bytes}` 数组） + `total_bytes`。

## `cratix verify --json`

`ok` / `exe` / `checks`（逐项 `{name, ok, ...}`，含零落盘、真实入口运行）。

## `report.json`（磁盘）

路径：`<项目>/build/cratix/report.json`（构建产物目录随 `[build] out`）。**严格 AOT 失败时也会写**，
所以 CI 拿不到 `ok: true` 也能读到明细。

| 字段 | 含义 |
| --- | --- |
| `version` / `product` / `entry_count` | 同 `build --json` |
| `aot` / `aot_modules` / `pyc_modules` / `planned_modules` / `compiled_modules` / `fallback_modules` | 模块级明细 |
| `compile_failures` / `probe_failures` | 编译失败与差分探针失败（模块 -> 原因） |
| `strict_aot` / `compile_only` | 本次构建的模式 |
| `timings` / `total_seconds` | 阶段耗时 |
| `exe` / `exe_bytes` / `exe_sha256` / `artifacts` | 产物与摘要 |
| `missing_tops` / `empty_include_patterns` / `native_deps_missing` | 三类"没找到"的清单 |
| `third_party_tops` / `project_data_files` | 收进来的第三方顶层包与项目数据文件 |
| `compiler_class` / `bootstrap_backend` | AOT 编译器与引导后端 |

> 这份文档的字段名由 `tests/test_json_contract.py` 机器校验 —— 命令输出的顶层键少了会红。

