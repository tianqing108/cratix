# 架构总览（已实现版本）

本页描述 cratix **当前实现**的结构（不是计划稿；计划与历史决策见 [PLAN.md](PLAN.md) / [ROADMAP.md](ROADMAP.md)）。

## 1. 一句话

把 Python 项目**编译**成原生扩展（自研 AOT 编译器，不依赖 Cython/mypyc），
连同解释器与全部依赖打包进**一个 exe**（或一个目录），运行期**不落盘**、构建**字节可复现**。

## 2. 一次构建的流水线

```
cratix.toml
   |  load_config / defaults（配置合并 + 裁剪表）
   v
deps.collect            入口 -> 项目模块 + 标准库闭包 + 第三方包
   |
   v
pyc 编译                compileall（载荷里 zipimport 直接吃）
   |
   v
AOT 编译（可并发）      每个模块 -> 判定子集 -> C 源码 -> MSVC -> .pyd
   |                    函数级粒度：能编就编，编不了就**回退**（见 §4）
   v
载荷写出                zip：meta.json + meta.marshal + entry.txt + 模块与原生依赖
   |                    压缩策略：STORED / DEFLATE / ZSTD（见 §5）
   v
stub 编译               src/cratix/stub/*.c -> 引导 exe（含 zlib/zstd 解码器）
   |
   v
assemble                载荷追加到 stub 之后（onefile）/ 旁置 payload.zip（onedir）
   |                    最终写 report.json + 打印阶段耗时
   v
build/public/<name>_<version>[.exe]
```

各阶段耗时（示例工程 hello，本机实测）：引导模块 0.01 s ✅ / 载荷写出 + stub 编译 ~0.8 s ✅ / 拼装 ~0.9 s ✅。

## 3. 源码地图

| 目录 | 职责 |
| --- | --- |
| `src/cratix/cli.py` | 命令解析与输出（build/deps/explain/verify/init/info/doctor，JSON 输出都在这里） |
| `src/cratix/config.py` | `cratix.toml` 解析、默认值合并、命令行覆盖 |
| `src/cratix/build/pipeline.py` | 构建编排（阶段计时、报告、严格 AOT、闭包收集、site 查找） |
| `src/cratix/compiler/frontend/` | AST 解析与**子集判定**（哪些函数/类能进 AOT） |
| `src/cratix/compiler/backend/codegen.py` | C 代码生成（表达式/语句/类/异常/match 等，含各条快路径） |
| `src/cratix/compiler/backend/runtime.py` | 生成代码用的 C 运行时（字符串/容器/调用/异常注解等 helper） |
| `src/cratix/compiler/driver.py` | 单模块编译编排（frontend + codegen + MSVC + 回退记录） |
| `src/cratix/compiler/aot.py` | 多模块并发编译、指纹缓存、`<stem>.summary.json` 增量 |
| `src/cratix/compiler/loader.py` | 从内存/磁盘加载编译产物（测试与引导共用） |
| `src/cratix/packaging/` | 依赖闭包 / pyc / 载荷 zip / PE 追加 / stub 编译 / 原生依赖 / 验证 |
| `src/cratix/runtime/cratix_bootstrap.py` | 运行期引导模块（随包运行，本身也会被 AOT 编译） |
| `src/cratix/stub/` | C 引导器：手工映射解释器、VFS/CRT 钩子、错误弹窗 |
| `src/cratix/platforms/` | 平台接口（零落盘复检、无句柄启动、进程执行） |

## 4. AOT 编译器

- **输入**：一个模块的源码；**输出**：`<module>.pyd`（唯一 init 符号 `PyInit_cratix_<sha1[:10]>`）。
- **粒度**：模块级判定 + **函数级回退** —— 不支持的函数保留在 `.pyc` 里按源码执行，其余照常编译。
- **子集**：表达式/控制流/类（含 slots、继承、property 链、classmethod/staticmethod）、异常、match、推导式等；
  生成器 / `async` / `yield from` 明确**不支持**（回退，见 [aot-coverage.md](aot-coverage.md)）。
- **语义护栏**：回退原因随报告输出（`cratix explain`），`--strict-aot` 把回退变成构建失败。
- **增量**：源码/配置指纹（`<stem>.fp`）+ 摘要缓存（`<stem>.summary.json`），命中时**跳过整个前端**。
- **并发**：`--jobs` 同时作用于 AOT 模块编译与载荷压缩（默认自动 ≤4）。

## 5. 载荷格式

载荷是一个 zip ✅（onefile 时**追加在 exe 之后** ✅，onedir 时是旁置的 `payload.zip` ✅）：

| 条目 | 说明 |
| --- | --- |
| `entry.txt` | 入口 `module:attr`（stub 读；`CRATIX_ENTRY` 可覆盖） |
| `meta.json` | 清单（模块表、扩展表、覆盖率、哈希；诊断与工具读） |
| `meta.marshal` | 同一份清单的 marshal 形式（引导层快路径，省掉 `import json`） |
| `native/*` | 解释器 DLL 等原生依赖 |
| `<包>/...pyc` / `*.pyd` | 标准库、第三方包、项目模块与编译产物 |

**压缩策略**：原生二进制走 ZSTD（体积大头，stub 解压），`.pyc`/文本/元数据走 DEFLATE（zipimport 原生支持），
`zlib1.dll` 与清单类极小条目 STORED。构建是**字节可复现**的（同一输入两次 sha256 一致）。

## 6. 运行期

```
exe 启动
  -> stub（C）：解析载荷 zip -> 手工内存映射 pythonXXX.dll（零落盘）
     -> 注入 VFS/CRT 钩子（让 Python 的 open/stat 能读载荷内文件）
     -> Py_InitializeEx()
     -> 装载引导模块 cratix_bootstrap（AOT 产物优先，否则 .pyc）
        -> 读 meta（marshal 快路径）、装配 sys.frozen/sys._cratix、隔离宿主 user site
        -> 装 AOT finder（按模块名从内存加载 .pyd）
     -> 导入入口模块并调用入口函数（协程入口会明确报错）
```

失败路径：GUI 形态弹窗 + 产物目录错误日志；`CRATIX_NO_ERRORBOX=1` 关弹窗（自动化用）。
启动各阶段耗时可用 `CRATIX_STARTUP_TIMING=1` 打印（见 [env-vars.md](env-vars.md)）。

## 7. 诊断与机器可读输出

- `cratix info --json` / `doctor --json` / `deps --json` / `explain --json` / `build --json` / `verify --json`；
- **字段命名**：`report.json` 用 `aot.functions_aot` / `aot.functions_fallback`；
  `explain --json` 同时提供 `aot` / `fallback`（旧名，保留兼容）与 **`functions_aot` / `functions_fallback`**（与报告同名，推荐）。
- `report.json`（`build/cratix/`）是构建的完整记录，JSON 命令是它的稳定投影；
- 运行期：`CRATIX_DEBUG=1`（stub 日志）、`CRATIX_STARTUP_TIMING=1`（阶段耗时）、`CRATIX_CODE`（入口前脚本）。

## 8. 质量体系

`python scripts/check.py`（默认）→ 单元测试 + 示例严格 AOT + 文档/仓库自检 + AOT 覆盖率扫描
+ 冒烟 + 真实入口运行；`--full` 另加第三方包探针（pip/_pytest/openpyxl/pluggy）、克隆自检、性能基准（GEO 门槛 1.10x）。

护栏分层：单元测试（编译/回退/配置/CLI）、e2e（构建→运行→JSON）、**4 组差分模糊测试**
（表达式 / 字符串与列表方法 / 语句控制流 / 类与继承）、覆盖率扫描（崩溃必须为 0）。

## 9. 已知限制

- 生成器 / `async` / `yield from` 仍回退到源码执行（语义正确，只是不加速）；
- Linux/macOS 的引导器未实现（需要在目标机器上补 stub 与平台接口）；
- 产物路径超过 Windows MAX_PATH（260）会启动失败；
- AOT 函数的栈帧不在 traceback 里（用异常注解 `cratix AOT: 模块:函数` 弥补）。

