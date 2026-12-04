# crft

自研 Python 打包工具：**AOT 编译器（自研）** + **单文件 / 目录发行版打包**。

设计要点：

- **编译部分自研**：把 Python 模块编译成原生扩展（CPython C-API 后端），**不依赖 Cython / mypyc / mypy**；
- **打包部分复用已验证实现**：vendor 自 `tools/cypack`（内存加载 stub + 载荷容器 + 可复现构建），已去业务化；
- **运行期零落盘**：onefile 形态把解释器 / 标准库 / 项目代码全部放进 exe 内存，运行期不写磁盘；
- **可复现**：连续两次构建产物 sha256 一致。

第一次用？直接看 [上手教程](docs/tutorial.md)（从 `crft init` 到发布，每步附真实输出）；想知道**测试与两档门禁**怎么跑，看 [测试与质量门](docs/testing.md)。遇到问题先翻 [常见问题排查](docs/troubleshooting.md)。CI / 编辑器集成看 [机器可读输出](docs/report-json.md)。

**这一版能做什么、不能做什么**：见 [现状快照](docs/status.md)。

完整设计与里程碑见 [docs/PLAN.md](docs/PLAN.md) 与 [docs/ROADMAP.md](docs/ROADMAP.md)。

真实包实测清单（哪些包跑通过 ✅）见 [docs/compat.md](docs/compat.md)。

构建期/运行期环境变量（诊断开关 ✅、启动耗时 ✅）见 [docs/env-vars.md](docs/env-vars.md)。

实现结构（构建流水线 ✅、AOT 编译器 ✅、载荷格式 ✅、运行期引导 ✅）见 [docs/architecture.md](docs/architecture.md)；
IR 契约、优化管线、每条优化的**实测收益**与**已被证否的方向**见 [docs/ir-optimization.md](docs/ir-optimization.md)；
要接着往下做（unboxing / 覆盖率 / 交付）看 [交接文档](docs/ir-handoff.md)（现状、切入点、十条坑、每轮开工清单）。

---

## 现状（2026-11-27）

| 里程碑 | 状态 |
| --- | --- |
| M0 骨架 + vendor | ✅ 完成 |
| M1 运行期 + 双形态 | ✅ 完成（onefile + onedir 双形态 + 零落盘 + 可复现） |
| M2 AOT 内核 | ✅ 完成（自研编译器产出 .pyd，已接入打包链，运行期从内存加载 ✅） |
| 真实代码体检 | 🟢 **标准库（不含 test）642 个模块：0 崩溃**、640 个编译成功、函数 AOT **15013 / 97.1%**；**真实第三方包 pip：396 / 404 个模块编译成功 / 0 崩溃 / 函数 AOT 4219 / 93.4%**（其中 8 个模块因"重名顶层 def + 模块级装饰器"整模块回退，语义正确但无加速 —— 见 [已知限制](docs/limitations.md) 的 #461 行）（详见 [覆盖率报告](docs/aot-coverage.md) ✅；限制与取舍见 [已知限制](docs/limitations.md) ✅） |
| 真实模块探针 | 🟢 对 pip / pytest / openpyxl / pluggy 里 **共 110 个真实模块**做 源码版 vs AOT 版的命名空间差分：**0 差异 / 0 失败** （`scripts/probe_package.py --strict`，已进质量门；pip 侧因批量加载偶发崩溃可稳定覆盖 61/78，见 #212） |
| M3 子集扩展 | ✅ **完成**（含 `from … import` ✅ / `global` ✅ / 非局部复合赋值 ✅；自测语料 AOT 覆盖率 **99.0%**（34 个模块 / 317 个函数，实测））（类 / try-except / **try-else · try-finally ✅** / with / 循环 else / 装饰器 / property / 推导式（含多生成器·解包·嵌套）/ 生成器表达式（真惰性）/ 元数据保真） |
| M4 增量/可复现 | ✅ 完成（指纹增量 + report.json + 可复现） |
| M5 性能 | 🟡 全部用例几何平均 **1.50×**（含 4 个"真实负载"用例）；`loop_num` **3.7–4.4×**、`add` 1.58–1.64×、`control` 1.55×、`loop_str` 1.55–1.6×；AOT 覆盖率报告 + strict-aot 严格模式 |
| M6 跨平台 | ✅ 四接口 ✅ + Windows 全走接口 ✅ + **Linux/macOS 编译路径已实现 ✅**（引导器待做 ⬜） |

**当前可用能力（实测于 2026-11-26）**

- **打包**：`onefile` 单文件 exe 与 `onedir` 目录发行版；**零落盘**运行；**字节级可复现**
  第三方依赖从**系统 + 用户 site** 一起收集（`pip install --user` 的包也会进载荷，换台机器不靠宿主环境）；
  运行期默认**不启用宿主用户 site**（启动期不执行其 `sitecustomize`、`sys.path` 里也没有；
  漏声明的动态依赖会明确报错；`CRFT_ALLOW_USER_SITE=1` 放行）
  （两个示例连续构建两次，`sha256` 完全一致）；AOT **增量编译**（指纹命中跳过 cl+link，热构建约 3 s）。
- **AOT**：自研编译器把项目模块编成原生扩展，运行期从**内存**加载；
  覆盖率 **stdlib 97.1% / pip 93.4%**（0 崩溃）；真实模块探针 **0 差异 / 0 加载失败**。
- **产物退出码**：入口返回 `int` 就是进程退出码；`raise SystemExit(code)` 按 CPython 顶层语义
  （None→0 / int→该值 / 其他→打印后 1）；其他异常→4。`verify --entry` 现在能真正抓到业务失败。
- **语言子集**：类（含属性槽位 / 原生方法描述符 / 元类 / 枚举 / `Generic[T]`）、闭包与 `nonlocal`、`try/except/else/finally`、`with`、推导式与生成器表达式、`match`（常用形态）、装饰器跳板、模块级注解。
- **性能**：全部用例几何平均 **1.50×**（按耗时加权 1.39×；`--full` 内置基准实测 1.50× / 1.39×，`--repeat 5` 实测 1.49×。上一版是 1.51× —— 为修「读未绑定局部」这个 P0 加了 NULL 检查，随后按**数据流**只给「可能未绑定」的名字加，代价收到约 1.3%）
  数字是 `--repeat 5` 的多次实测**区间**（同一份代码在不同机器负载下会差 10%+，所以不写单点值）；方法调用 **1.14–1.29×**（直调 + 元组，见 ROADMAP #191~#193 的取舍记录）。
- **质量门**：`python scripts/check.py` 默认跑快速步骤 —— **619 项测试** + **仓库自检** + **文档自检** +
  **AOT 覆盖率扫描（642 个标准库模块 + pip 全量编译，崩溃必须为 0）** + 三个示例的严格 AOT 构建 +
  零落盘冒烟 + **产物真实入口运行**（本轮实测 **1500.0 s / PASS**（`--full` 全量 ✅；测试并行 4 路 ✅），其中 **434 项测试 1044.8 s**、覆盖率扫描 27.2 s；**`--full` 全量 1500.0 s 也 PASS**（含 4 个第三方包探针 / 克隆自检 / 基准 1.48×），含 4 个第三方包探针 / 克隆自检 / 基准 ——
  端到端测试会**真打包真运行**，所以它占大头）；
  **`python scripts/check_fast.py`（约 27 s）** 只跑不编 C 的 309 项用例 + 文档/仓库自检，给「改一行就想知道有没有砸」的场景用（**提交前仍要跑完整门禁**）。
加 **`--full`** 额外跑**四个**第三方包探针（pip / pytest / openpyxl / pluggy）+ **克隆自检** + 性能基准（带 `--min-geo 1.10` 回归护栏，约 +5 分钟，适合夜间/发版前，一条命令覆盖全部）。
- **克隆自检**：`python scripts/check_clone.py` —— 克隆到临时目录、**用克隆自己的 `src`** 构建示例并跑一组测试，
  验证仓库自洽（历史上 `.gitignore` 曾把 `src/crft/build/` 源码包忽略掉，本地正常但克隆后无法构建）。

**变更记录**见 [CHANGELOG.md](CHANGELOG.md)（每个版本的新增 / 修复 / 已知限制）。

**已知限制**：生成器 / `async` 走**源码回退**（正确但无 AOT 加速，约占剩余回退的 78%，见 ROADMAP #203 的可行性拆解）；AOT 帧不进 traceback（#205），但**未捕获异常会自动补 `crft AOT: 模块:函数` 备注**（调用链可见）。

---

## 快速开始

```powershell
# 环境：CPython 3.14（需含 include/ 与 libs/）+ MSVC（vswhere 可定位）

# 构建示例工程
$env:PYTHONPATH = "src"
python -m crft build --config examples/hello/crft.toml
python -m crft build --config examples/stats/crft.toml     # 更接近真实 CLI 的示例

# 从零开始
python -m crft init myapp --name myapp --package myapp
cd myapp && python -m crft build

# 运行产物
./examples/hello/build/public/hello_0.1.0.exe

# 验收（零落盘 / 无标准句柄启动 / 冒烟）
python -m crft verify --config examples/hello/crft.toml --zero-disk
python -m crft verify --config examples/hello/crft.toml --no-console

# 测试
python -m unittest discover -s tests -p "test_*.py"

# 性能基准（--full 会带 --min-geo 1.10 做回归护栏）
python tests/bench/bench_aot.py --repeat 5
```

---

## 示例

三个示例覆盖不同的复杂度，**都进质量门做严格 AOT 构建**：

| 示例 | 演示什么 | AOT 覆盖 |
| --- | --- | --- |
| [`examples/hello`](examples/hello/README.md) | 最小可用（一次 `print`） | — |
| [`examples/notes`](examples/notes/README.md) | 类 / 继承异常 / JSON / 子命令 | **16/16** |
| [`examples/stats`](examples/stats/README.md) | 枚举 / `try-finally` / `argparse` / 相对路径语义 | **12/12** |

每个示例的 README 里都有「怎么构建、怎么自检、已知限制」。

---

## 命令

```
crft build   [--config crft.toml] [--target onefile|onedir] [--entry mod:attr]
                [--console|--no-console] [--icon path] [--backend pyc|aot] [--probe on|off|strict]
                [--strict-aot] [--include-module 顶层模块] [--include-file 通配符] [--jobs N] [--clean] [--ext-scope all|closure] [--stdlib-scope all|closure] [--compile-only]  # N = 并发路数（压缩 + AOT 模块编译；0 自动、1 串行）；--compile-only 只编不打包
crft deps    [--config crft.toml] [--entry mod:attr] [--json]  # 项目内模块 -> 文件
crft explain [--config crft.toml] [--module 子串] [--only fallback] [--json] [--limit N] [--top N] [--ir]  # 为什么没 AOT；--ir 附带每函数 IR 统计
crft payload [--payload zip/exe] [--top N] [--json]     # 载荷体积解读
crft verify  [--config crft.toml] [--json] [--exe path|onedir目录] [--zero-disk] [--no-console] [--entry]  # 默认冒烟；--entry 跑应用真实入口
crft init    <目录> [--name 名称] [--package 包名] [--force]   # 脚手架（默认不覆盖已有文件）
crft info    [--config crft.toml] [--json]             # 生效配置（--json：机器可读） + 工具链 + site 根/裁剪表/动态声明/数据文件 + 上次构建摘要
crft doctor [--config crft.toml] [--json]            # 环境 + 项目体检：逐条判定能不能构建（含共享缓存体积）
crft cache   [list|clear] [--name stdlib|compress|stub] [--json]   # 共享缓存：看体积 / 清掉（默认 list）
```

退出码：

| 码 | 含义 |
| --- | --- |
| `0` | 成功 |
| `1` | 构建失败（依赖 / 编译 / 探针 / 载荷 / `--strict-aot`） |
| `2` | `verify` 的运行期校验失败（产物退出码非 0 也算） |
| `3` | 用法或配置错误（参数、找不到入口源码等） |

---

### CI 集成

两条最常用的门禁：

```yaml
# 1) 严格 AOT：任何函数回退都让构建失败（放行已知可接受的用白名单）
- crft build --config crft.toml --backend aot --strict-aot
  --strict-aot-allow 生成器

# 2) 覆盖率门禁：结构化的 explain --json
- crft explain --config crft.toml --json > coverage.json
```

`build/crft/report.json`（构建报告，CI 可直接读；字段稳定，新增字段只做向后兼容扩展）：

| 字段 | 含义 |
| --- | --- |
| `product` / `version` | 产品名与版本（产物文件名由它们拼出） |
| `exe` / `exe_bytes` / `exe_sha256` | 第一个产物路径 / 体积 / sha256（onedir 时 sha256 为空） |
| `targets` / `artifacts` | 产物路径列表 / 每个产物的 `{path, bytes}`（含 onedir 目录体积） |
| `entry_count` | 载荷条目数 |
| `planned_modules` / `compiled_modules` / `fallback_modules` | 计划 / AOT 成功 / 回退模块数 |
| `compiler_class` | `{aot, pyc}` 分类计数 |
| `aot_modules` / `pyc_modules` | 具体模块名列表 |
| `aot` | 覆盖率明细（`functions_total/aot/fallback/ratio`） |
| `strict_aot` / `bootstrap_backend` | 严格 AOT 是否开启 / 引导后端（`pyc`/`native`） |
| `compile_failures` / `probe_failures` | AOT 编译失败 / 差分探针失败详情 |
| `missing_tops` | 静态 import 了但站点里找不到的第三方顶层模块 |
| `empty_include_patterns` | 没匹配到文件的 `include_files` 模式 |
| `project_data_files` | 通过 `include_files` 进载荷的项目数据文件 |
| `third_party_tops` | 实际收进载荷的第三方顶层包 |
| `native_deps_missing` | 原生依赖闭包里找不到的 DLL（诊断用） |
| `timings` / `total_seconds` | 各阶段耗时 / 总耗时 |

`build --quiet`：只保留**警告/错误**与精简摘要（产物路径 + 体积 + 总耗时），进度行与阶段耗时表静默，适合 CI 日志。

`explain --json` 的字段：`modules[]`（每模块 `aot` / `fallback` / `module_ok` / `module_reason`）、
`fallbacks[]`（**函数级**回退：模块/函数/原因）、`module_fallbacks[]`（**模块级**回退：模块/原因）、
`aot`、`fallback`、`ratio`（0~1）、`reasons[]`（原因与计数）。

加 `--ir` 再多一份 `ir[]`：每个 AOT 函数的**优化后 IR 统计**（`nodes` / `kinds` / `bindings`（local·cell·global·builtin·comp）/ `stats`）。
不带 `--ir` 时这个字段不出现 —— CI 拿到的 JSON 结构不会被诊断信息污染。

```powershell
# PowerShell 例：覆盖率跌破 95% 就失败
$data = crft explain --config crft.toml --json | ConvertFrom-Json
if ($data.ratio -lt 0.95) { throw "AOT 覆盖率 $($data.ratio) 低于 0.95" }
```

退出码含义见[上面的表](#命令)（0 成功 / 1 构建失败 / 2 verify 校验失败 / 3 用法或配置错误）。

### 产物（打包后的 exe）退出码

入口函数的**返回值就是退出码**（以前恒为 0，入口返回 1 也会被当成成功）：

| 入口行为 | 产物退出码 |
| --- | --- |
| 返回 `None` / 没有 `return` | 0 |
| 返回 `int`（如 `return 3`） | 3 |
| `raise SystemExit(None)` / `sys.exit()` | 0 |
| `raise SystemExit(5)` / `sys.exit(5)` | 5 |
| `sys.exit("用法错误")` | 1（消息写到 stderr） |
| `async def main` 直接当入口 | 构建后启动会**明确报错**（退出码 3）：入口返回了协程。改成 `def main(): return asyncio.run(_main())`，或把入口换成同步函数 |
| 重新构建卡住几十秒 | 产物正在运行或被杀毒软件扫描占用；构建会提示“等待文件释放（拼装 onefile 产物）”，关掉正在运行的产物即可 |
| 构建报「构建目录不可写」 | 产物固定写到 `<项目根>/build/` 下；只读源码目录（CI checkout / 只读共享盘）请先复制到可写位置再构建 |
| 产物启动报 `WinError 206` | 产物路径超过 Windows MAX_PATH（260）—— CreateProcess 对 exe 路径有这个硬限制；构建期会警告。把项目移到更短路径，或缩短 `name`/`version` |
| 构建报「项目 .py 编译失败」 | 语法错误会直接带行号（`app/bad.py（第 1 行：invalid syntax）`）；其它原因用 `crft explain` 查 |
| 图标报「不是有效的 .ico」 | 文件头不对：PNG/文本改名成 `.ico` 会在这里被拦下（期望 `00 00 01 00 <图标数量>`）；用图像工具导出真正的 `.ico` |
| 入口抛其他异常 | 4（GUI 形态弹窗；`CRFT_NO_ERRORBOX=1` 关） |
| 入口模块导入失败 / 属性不存在 | 3 |

所以 `crft verify --entry` 与 CI 里的直接运行都能用退出码判成败。

## 配置（crft.toml）

```toml
[project]
name = "hello"
version = "0.1.0"
entry = "hello.app:main"

[build]
targets = ["onefile"]          # onefile / onedir（至少一个）
console = true                 # false = GUI 形态（无控制台）
# icon = "icon.ico"            # 只支持 .ico
# root = "."                   # 源码根；产物在 <root>/build/public

[compiler]
backend = "pyc"     # pyc = 只打包字节码；aot = 走自研 AOT 编译器（M2）
probe = "on"        # on / off / strict
# strict_aot = true            # 只在 backend = "aot" 时生效
# strict_aot_allow = ["生成器"]
# scope / packages / skip 是**预留项**（当前没实现，设置了会打印提示）

[payload]
exclude_modules = []      # 按模块名/前缀排除第三方包（含包内子模块，如 ["pkg.tests"]）
exclude_stdlib = []       # 排除标准库模块（如 ["json"]）
exclude_stdlib_extensions = []  # 排除 C 扩展（如 ["_ssl"]）
exclude_packages = []     # 排除整个第三方包（语义更直白的同义键）
qt_keep_plugins = []     # 预留项（Qt 插件最小集还没接；设置了会打印提示）
native_in_package = []   # 追加额外原生库；解释器本体/前向器/zlib1 始终保留（漏写会警告并补回）
project_tops = []        # 额外声明项目自有顶层包（项目根下的包/模块会自动登记；同名站点包不会被收）
include_modules = []     # 动态导入/插件式依赖的显式清单（顶层模块名，例如 ["pluggy"]；CLI 用 --include-module）
include_files = []       # 项目数据文件（相对项目根的 glob，例如 ["app/*.json"]；CLI 用 --include-file）
```

未知配置项会**报错并给出建议**（拼错 `target` 会提示 `targets`）；纯附加信息
（例如 `[project] description`）打印提示后忽略。`--strict-aot` 配 `--backend pyc` 会报用法错误
（pyc 后端一个函数都不 AOT，这个门禁等于没做检查）。

配置文件也可以用 `CRFT_CONFIG` 环境变量指定（`--config` 显式路径最高；都没给才从当前目录向上找）。

`multiprocessing`（Windows spawn）也可用：产物启动时识别 `--multiprocessing-fork`，
交给 stdlib 的 `freeze_support()`（Pool/Process 的子进程不会重跑应用入口）。

项目自己的数据文件（模板/词表等）用 `[payload] include_files = ["app/*.json"]` 显式收进载荷（相对项目根的 glob；应用里 `Path(__file__).with_name(...)` 能读到）。模式**没匹配到文件**时构建会警告（`report.json` 的 `empty_include_patterns` 可查）—— 拼错不会静默漏包。

第三方依赖的 `*.dist-info/METADATA` 与 `entry_points.txt` 会收进载荷（产物里
`importlib.metadata.version("pluggy")` / `entry_points(group=...)` 可用 —— 很多包在 import 期靠它算版本，插件式应用靠它发现插件）。

第三方依赖默认从**用户 site + 系统 site** 收集（顺序同解释器 `sys.path`）；需要自定义根时设
`CRFT_SITE_PACKAGES`（多个根用 `;`（Windows）/`:`（POSIX）分隔）。

---

## 常见错误与排查

> **求助/报问题前先跑 `crft info`** —— 它会打印生效配置 + 工具链（Python 版本与路径、平台、MSVC 路径）+ **第三方包的 site 根**，
> 这几行贴出来能省掉最常问的第一轮："你是什么环境"。

### 构建期

| 现象 | 处理 |
| --- | --- |
| `找不到 cl.exe` / `vcvars` 定位失败 | 装 **MSVC Build Tools**（VS 生成工具，含 C++ 工作负载）；`crft info` 会打印生效配置 |
| 某个函数没有 AOT（但程序能跑） | `crft explain --only fallback` 看它为什么回退；回退走**源码 exec**，语义正确、只是没有加速 |
| 回退原因写「函数体过大」 | 单个函数生成的 C 超过上限（120 KB）会自动回退；**把大函数拆小**即可重新 AOT |
| 想强制每个函数都 AOT | `crft build --strict-aot` —— 只要还有回退就构建失败（CI 用） |
| 严格模式下有"已知可接受"的回退 | 用白名单：`--strict-aot-allow 生成器`（按**原因子串**匹配，可重复）；也可写进 `crft.toml` 的 `[compiler] strict_aot_allow = ["生成器"]`。被放行的会打印「严格 AOT 白名单：放行 N 处回退」，其余照旧失败 |
| `项目模块与标准库同名（运行时无法共存）：json` | 改名；确实要这个文件名就放进包内（`mypkg/json.py`，导入名变成 `mypkg.json` 就不冲突）。产物里项目模块与标准库共用一个导入命名空间，同名必定互相覆盖（`json/` 包会覆盖标准库，连引导模块都启动不了） |
| `--icon` 报 `图标必须是 .ico` | 图标只支持 `.ico`；配置文件与 `--icon` 现在都在**配置阶段**校验（以前要拖到 rc.exe 才报 `RC2175`） |
| `[build] 未知配置项 'target'（你是不是想写 'targets'？）` | 拼错的配置项现在**构建前报错**（带最接近的名字）；纯附加项（如 `[project] description`）只打印“已忽略”提示 |
| `--strict-aot 需要 --backend aot` | `--strict-aot` 配 pyc 后端是没有意义的门禁（一个函数都不 AOT）；改用 `--backend aot`，或去掉这个参数 |
| `入口属性在源码里找不到：app.main:mian` | 构建期就会做一次**静态检查**（模块里没有任何叫 `mian` 的绑定）：检查 `entry` 拼写。属性若是 `exec` / `globals` / 模块 `__getattr__` / `import *` 动态注入的，这个检查会自动跳过 |
| `[build] console 必须是 true / false` | TOML 里 `console = "false"`（带引号）是**字符串**，以前会变成 `True`（形态正好写反）；现在非布尔值直接报错。同理 `targets` / `exclude_modules` 等必须是字符串数组 |
| `项目名不能包含文件名保留字符（'/'）` | `[project] name` / `version` 会拼进产物文件名 `<name>_<version>.exe`，带路径分隔符或 `* ? " < >` 等字符会把产物写到 `build/public` 之外；中文、空格、`1.2.3-beta.1+build5` 这类版本都支持 |

### 运行期（打包产物）

| 现象 | 处理 |
| --- | --- |
| 双击没反应 | 设 `CRFT_DEBUG=1` 再跑，看控制台日志；GUI 形态失败会**弹窗 + 写 `stub_error.log`**（优先 exe 同目录；目录只读时回退 `%TEMP%\crft_<exe>_stub_error.log`，弹窗里显示实际路径）（`CRFT_NO_ERRORBOX=1` 可关弹窗，自动化里用） |
| `ModuleNotFoundError` | 先看是不是**裁剪表**裁掉了（`[payload]` 的 `exclude_modules` / `exclude_stdlib`）—— 构建时会**扫项目源码的 import**，命中就警告：`警告：这些模块被裁剪表排除，但项目源码里 import 了：json`（只警告不拦，因为裁剪常用于可选依赖）。其次用 `crft deps --config crft.toml` 看依赖闭包；**动态导入**用 `[payload] include_modules = ["pluggy"]` 显式声明进包（只写顶层模块名）—— 字面量 `importlib.import_module('x')` 依赖扫描能识别，变量/拼接出来的模块名才算真动态。产物运行期默认**不会**从宿主用户 site 捡包（所以漏声明会明确报错，而不是“本机能跑、换机崩”）；确实要从宿主用户 site 加载（插件场景）时设 `CRFT_ALLOW_USER_SITE=1` |
| 产物里 `importlib.metadata.version("x")` 报 `PackageNotFoundError` | 第三方包的 `*.dist-info/METADATA` 会被收进载荷（0.1 起）；若仍找不到，确认这个包是**第三方**收进来的（`report.json` 的 `third_party_tops`），而不是项目内 vendored |
| 构建“成功”、运行才报 `ModuleNotFoundError` | 看构建末尾的**警告**和 `report.json` 的 `missing_tops`（静态 import 了但站点里找不到的第三方模块）。可选依赖（`try/except ImportError`）属正常；真实依赖要 `pip install`，或用 `CRFT_SITE_PACKAGES` / `include_modules` 显式声明 |
| 本机能跑、**换台机器 `ModuleNotFoundError`** | 依赖是不是装在**用户 site**（`pip install --user`）？0.1 起系统 + 用户 site 都会进载荷；已打进包仍报错，用 `crft deps` 看闭包，并确认没被 `[payload]` 裁剪表排除 |
| 相对路径找不到文件 | 产物**默认保留调用者的工作目录**；需要「锚定到 exe 旁边」时设 `CRFT_CHDIR_EXE_DIR=1`（exe 目录也能从 `CRFT_EXE_DIR` 读） |
| 报错只有一行、没有调用栈 | 入口是 **AOT 编译的 C 代码**，没有 Python 帧；用 `raise X from Y` 或把上下文拼进消息（见 ROADMAP #205） |
| 想确认产物没在盘上写东西 | `crft verify --config crft.toml --zero-disk` |
| 手上只有产物、没有项目配置 | `crft verify --exe <exe 或 onedir 目录>` —— 不需要 `crft.toml`（发行/CI 机器常用）；onedir 目录里只有一个 `.exe` 时会自动选；`--zero-disk` / `--no-console` 也能一起用 |
| 想验证应用**真实入口**能不能起来 | `crft verify --entry` —— 不覆盖入口，直接跑你配置的 `entry`；退出码非 0 即 FAIL（入口返回非 0 / `SystemExit` 也算，默认跑的是内置冒烟入口） |
| 想确认无控制台启动正常 | `crft verify --config crft.toml --no-console` |

**退出码**见上一节；CLI：`1` 构建失败 · `2` verify 校验失败 · `3` 用法或配置错误；产物：`3` 入口导入失败 · `4` 入口执行抛异常。

---

## 目录结构

```
src/crft/
  cli.py              命令行
  config.py           crft.toml 读取与校验
  paths.py            路径常量
  build/              构建编排 + report.json
  compiler/           自研 AOT 编译器（M2 起）
  packaging/          打包半边（vendor 自 cypack + crft 自有增强）
    deps.py  pe.py  payload.py  assemble.py  stubbuild.py   # vendor
    defaults.py  sysdll.py  verify.py                       # crft 自有
  platforms/          平台接口（M6 ✅）：base 接口 + windows 实现 + linux/darwin 占位
  runtime/            随包运行的引导模块（单一 Python 源码）
  stub/               启动器 C 源码（memdl / VFS / TLS 修补 / zip 读取）
scripts/vendor_sync.py  vendor 同步（改名 + 去业务化改写，幂等）
tests/                 单元 + 端到端（只用标准库 unittest）
examples/hello/        最小示例工程
examples/notes/        **真实一点的示例**（类/异常/JSON/子命令，跑 --strict-aot）
examples/stats/        **真实 CLI 示例**（枚举 / 类 / try-finally / argparse / json），质量门会构建它
```

---

## 设计约束（改动时勿破坏）

1. **仓库源码零改动** —— 构建期所有改写只发生在暂存副本；
2. **每个包的 `__init__.pyc` 必须进 zip** —— 否则子模块不可达；
3. **缺非系统 DLL 依赖即构建失败** —— 不是警告；
4. **`.pyc` / 包数据 / 元数据用 DEFLATE、原生二进制走预压缩 zstd** —— 产物里 `zipfile` 只能直接读 STORED/DEFLATE（`importlib.metadata` / `importlib.resources` 依赖它）；
5. **可复现**：集合遍历一律 `sorted()`、zip 条目固定时间戳、`cl`/`link` 均加 `/Brepro`；
6. **stub 的 C 代码只做枚举内改动** —— memdl/VFS/TLS 属安全敏感的手工内存代码；
7. **`stub/stub.c` 是 crft 自有文件** —— `vendor_sync` 不覆盖它，并用标记校验防止改动被冲掉。