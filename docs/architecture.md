# 架构总览（已实现版本）

本页描述 crft **当前实现**的结构（不是计划稿；计划与历史决策见 [PLAN.md](PLAN.md) / [ROADMAP.md](ROADMAP.md)）。

## 1. 一句话

把 Python 项目**编译**成原生扩展（自研 AOT 编译器，不依赖 Cython/mypyc），
连同解释器与全部依赖打包进**一个 exe**（或一个目录），运行期**不落盘**、构建**字节可复现**。

## 2. 一次构建的流水线

```
crft.toml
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
stub 编译               src/crft/stub/*.c -> 引导 exe（含 zlib/zstd 解码器）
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
| `src/crft/cli.py` | 命令解析与输出（build/deps/explain/verify/init/info/doctor，JSON 输出都在这里） |
| `src/crft/config.py` | `crft.toml` 解析、默认值合并、命令行覆盖 |
| `src/crft/build/pipeline.py` | 构建编排（阶段计时、报告、严格 AOT、闭包收集、site 查找） |
| `src/crft/compiler/frontend/` | AST 解析与**子集判定**（哪些函数/类能进 AOT） |
| `src/crft/compiler/optimize.py` | **IR 优化遍**（常量条件折叠、不可达剪除、恒真 `assert`）—— 只作用于函数体 |
| `src/crft/compiler/backend/codegen.py` | C 代码生成（表达式/语句/类/异常/match 等，含各条快路径） |
| `src/crft/compiler/backend/runtime.py` | 生成代码用的 C 运行时（字符串/容器/调用/异常注解等 helper） |
| `src/crft/compiler/driver.py` | 单模块编译编排（frontend + codegen + MSVC + 回退记录） |
| `src/crft/compiler/aot.py` | 多模块并发编译、指纹缓存、`<stem>.summary.json` 增量 |
| `src/crft/compiler/loader.py` | 从内存/磁盘加载编译产物（测试与引导共用） |
| `src/crft/packaging/` | 依赖闭包 / pyc / 载荷 zip / PE 追加 / stub 编译 / 原生依赖 / 验证 |
| `src/crft/runtime/crft_bootstrap.py` | 运行期引导模块（随包运行，本身也会被 AOT 编译） |
| `src/crft/stub/` | C 引导器：手工映射解释器、VFS/CRT 钩子、错误弹窗 |
| `src/crft/platforms/` | 平台接口（零落盘复检、无句柄启动、进程执行） |

## 4. AOT 编译器

- **输入**：一个模块的源码；**输出**：`<module>.pyd`（唯一 init 符号 `PyInit_crft_<sha1[:10]>`）。
- **粒度**：模块级判定 + **函数级回退** —— 不支持的函数保留在 `.pyc` 里按源码执行，其余照常编译。
- **子集**：表达式/控制流/类（含 slots、继承、property 链、classmethod/staticmethod）、异常、match、推导式等；
  生成器 / `async` / `yield from` 明确**不支持**（回退，见 [aot-coverage.md](aot-coverage.md)）。
- **语义护栏**：回退原因随报告输出（`crft explain`），`--strict-aot` 把回退变成构建失败。
- **IR**：`ir.py` 是语义树（kind/data/kids + `span`），带三条护栏 —— `walk()` 覆盖 `data` 里的子树、
  `validate()` 做结构自检、`dump()/load()` 做快照；`tests/test_ir_optimize.py` 覆盖它们。
- **绑定判定**：driver 把 `module_bindings()` 的集合交给 codegen（函数/方法/lambda/模块体），
  内建快路径（`len` / `range` / `enumerate` / 零参 `super()`）据此判断名字是否**仍然指向内建**。
- **IR 指纹门**：`scripts/ir_fingerprint.py` 把语料里每个函数**优化后的 IR 形状**（节点数 / 种类 / 名字绑定 / 整数读 /
  是否跑过常量传播）钉进 `tests/golden/ir_fingerprint.json`；优化器行为一变，评审里就会出现可读 diff
  （`--write` 重新生成）。实测：关掉常量折叠 → `fold_arith` 节点 37→61；关掉常量传播 → 4 个函数变化。
- **优化遍入口**：`optimize.optimize_body()` —— 一次调用跑完「绑定标注 -> 局部常量传播」，统计在 `gen.ir_stats`；
  `CRFT_IR_VALIDATE=1` 时顺带做 `ir.validate()` 结构自检（有坏形状就让该函数回退，原因进报告）。
- **优化遍**：`optimize.py` 在**函数体**上做语义无损的语句级简化（常量条件折叠、`return`/`raise`/`break`/`continue` 之后的不可达剪除、恒真 `assert` 丢弃）；
  **模块体不动**（driver 按语句下标对齐 fallback 与类插入点）。常量折叠本身仍在 `builder.py`（构建期，含规模上限）。
- **增量**：源码/配置指纹（`<stem>.fp`）+ 摘要缓存（`<stem>.summary.json`），命中时**跳过整个前端**。
- **IR 现状与下一步**（完整版见 [IR 优化](ir-optimization.md)：契约、管线、实测收益、负结果表）：
  **已经有**：`span` / 通用遍历（覆盖 `data` 里的子树）/ 结构自检 `validate()` / 快照 `dump+load`；
  构建期常量折叠（一元、比较、短路、位运算，带规模上限）；`optimize.py` 的函数体级优化遍（常量分支、
  不可达剪除、恒真 `assert`）；**模块符号表**（内建快路径认绑定，含 `super()`）；
  **条件上下文**（`if`/`while`/`assert`/三元/推导式过滤不再物化 True/False：单比较走最短形态、
  链式比较逐对短路、`in`/`not in` 走 `PySequence_Contains`、`while True:` 直接 `while (1)`）；
  `name` 节点的 `binding` 标注（local / cell / global / builtin / comp）；
  **局部常量传播**（`x = 10` 之后的读换成常量并再折一遍，只碰普通局部、不进嵌套作用域）；
  **静态可判定的脚手架一律不发**（无 `else` 的 `if` 不发空块、循环里没压帧就不发退栈段、整函数没压过帧就不发函数级退栈段）；
  **临时量按 epoch 复用**（只回收被显式置 NULL 且未进出 C 块的槽位）+ **操作数用完即放**；
  **类型事实落到 IR**（读节点带 `ty`：int / str / none / cls:名字；只认「单名字简单赋值」，
  `+=` / 注解赋值 / 解包 / `for` 目标 / `with ... as` / 海象 / import / `except ... as` / `del` 一律不给事实；
  **咨询性** —— 出任何问题都当没有事实，绝不影响编译）；
  **类属性类型事实**（`driver` 端预扫 `self.attr = Cls(...)`，同一属性在类内所有赋值点必须同类型）：
  `self.child.v` 这类**链式属性读**因此能走槽位快路径（读时仍有 `Py_TYPE` 守卫，猜错只退回通用路径）。
  **类型事实的第一个消费者**：`s = s + t` / `s += t` 在 `ty == "str"` 时走 `PyUnicode_Append` 原地追加
  （旧 `str_safe` 规则在 28 个标准库模块里命中 0 处，改按类型事实后有 5 处）。
  **整数事实落到 IR**（读节点带 `int_safe` 标注，`intflow` 结论的唯一来源）+ `len(局部名字)` 进整数流（`crft_len_ll` 只认内置精确类型）；
  **条件上下文里的整数比较直接比 C 值**（`while i < n` 两边都是整数事实时零分配；本地界实测 29.8×，形参界仍走通用路径）；
  **整数来源含 `len` / `ord` / `abs` / `min` / `max`**（实参必须是纯名字/字面量；只走内置精确类型），
  且「有内嵌 def/lambda/推导式就不做整数优化」的守卫**按函数判定**（以前整表传进去会把整个模块关掉，实测覆盖率 7 倍）。
  标注：`name` 节点现在带 `binding`（local / cell / global / builtin / comp，见 `optimize.annotate_bindings`），
  codegen 的内建快路径（`len` / `range` / `enumerate` / `super`）已经读它，字符串判断只作回退。
  **还没做**（按实测性价比重排）：
  1. **局部 CSE** —— 前提是**所有权模型**改造：每个临时量持有一份引用、多数发射点会「偷走」它，
     直接复用会让引用计数错乱；不做这层改造就不要做 CSE；
  2. **真正的 unboxing（类型化 IR 的终点）** —— 现在只有「事实层 + 三个消费者」（int 不装箱、str 原地追加、
     类槽位/链式读）。要让**值**整体不带箱子，得把 `intflow` 扩成通用类型格并重写运算发射，是重构级工作。
     实测支撑：`attribute_reads`（1.06~1.10×）的瓶颈**不是属性查找**（槽位快路径早就命中），而是每次
     `PyNumber_Add` 泛型加法；而「给 `PyNumber_*` 加精确 int 特判」已判负（#91），所以只剩这条路。
  3. **属性 inline cache（运行时）** —— 只救「接收者类型未知」，对现有基准帮助有限，优先级最低。

  **验证底线（每轮都跑）**：`ir.validate()` 三层（节点 kind / kids 元数 / **取值域与单节点字段**）+
  `CRFT_IR_VALIDATE=1` 全量扫（642 模块无违规）+ **IR 指纹门**（307 个函数的优化后形状）+
  **管线幂等性**（`optimize_body` 跑第二遍必须字节相同，实测 525/525）。


**每函数优化路径的实测覆盖率**（15 个标准库模块 / 218 个函数，`build/_probe_pathstats.py`）：
`METH_FASTCALL` 46.8%、`maybe_unbound` 11.9%、`local_types`（槽位快路径）5.0%、整数不装箱 3.7%、
`str_safe`（`s = s + t` 原地追加）**0%**。整数流被挡的原因 top：`赋值不是纯整数表达式` 2738、
`只在逃逸位置使用` 358、`属性赋值目标` 249、`非 range 的 for 目标` 239。

**已验证的负结果（别再试）**：

| 想法 | 实测 | 结论 |
| --- | --- | --- |
| 给 `str_safe` 补 `s += x` | 1320 个函数里只从 0 变 2 个（`getopt`） | 收益太小，不做 |
| `local_types` 复制传播（`q = p`）+ 未知赋值不清空（sticky） | 10 个文件（含 `examples/notes`、dataclasses、enum、pathlib）槽位守卫 131→131、直调 39→39 | 真实代码里触发不了，代码已撤（合成微基准能到 1.35×） |
| 整数流放宽赋值形状（`for` 目标 / 解包 / 海象 / 属性 / 下标） | 需要每个写入路径都维护 tag 不变式 | #434 类崩溃风险，不做 |
| 把 `fastcall` 扩到带默认值签名 | 要在 `emit_binding` 里复制整套默认值绑定 | 撞 #189/#427/#454 雷区，收益只是省一次小分配 |

**被推翻的负结果**：`%` / `//` 进不装箱在 #161 时期是负收益，第 21 轮重测为 **2.26× / 3.06×**
（tag 机制成熟 + 条件上下文零分配 + `crft_floor_div/mod` 助手之后），已落地；
教训是「负结果带时效」—— 基础设施变了要重测，而不是当成永久结论。
- **并发**：`--jobs` 同时作用于 AOT 模块编译与载荷压缩（默认自动 ≤4）。

## 5. 载荷格式

载荷是一个 zip ✅（onefile 时**追加在 exe 之后** ✅，onedir 时是旁置的 `payload.zip` ✅）：

| 条目 | 说明 |
| --- | --- |
| `entry.txt` | 入口 `module:attr`（stub 读；`CRFT_ENTRY` 可覆盖） |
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
     -> 装载引导模块 crft_bootstrap（AOT 产物优先，否则 .pyc）
        -> 读 meta（marshal 快路径）、装配 sys.frozen/sys._crft、隔离宿主 user site
        -> 装 AOT finder（按模块名从内存加载 .pyd）
     -> 导入入口模块并调用入口函数（协程入口会明确报错）
```

失败路径：GUI 形态弹窗 + 产物目录错误日志；`CRFT_NO_ERRORBOX=1` 关弹窗（自动化用）。
启动各阶段耗时可用 `CRFT_STARTUP_TIMING=1` 打印（见 [env-vars.md](env-vars.md)）。

## 7. 诊断与机器可读输出

- `crft info --json` / `doctor --json` / `deps --json` / `explain --json` / `build --json` / `verify --json`；
- **字段命名**：`report.json` 用 `aot.functions_aot` / `aot.functions_fallback`；
  `explain --json` 同时提供 `aot` / `fallback`（旧名，保留兼容）与 **`functions_aot` / `functions_fallback`**（与报告同名，推荐）。
- `report.json`（`build/crft/`）是构建的完整记录，JSON 命令是它的稳定投影；
- 运行期：`CRFT_DEBUG=1`（stub 日志）、`CRFT_STARTUP_TIMING=1`（阶段耗时）、`CRFT_CODE`（入口前脚本）。

## 8. 质量体系

`python scripts/check.py`（默认）→ 单元测试 + 示例严格 AOT + 文档/仓库自检 + AOT 覆盖率扫描
+ 冒烟 + 真实入口运行；`--full` 另加第三方包探针（pip/_pytest/openpyxl/pluggy）、克隆自检、性能基准（GEO 门槛 1.10x）。

护栏分层：单元测试（编译/回退/配置/CLI）、e2e（构建→运行→JSON）、**4 组差分模糊测试**
（表达式 / 字符串与列表方法 / 语句控制流 / 类与继承）、覆盖率扫描（崩溃必须为 0）。

## 9. 已知限制

- 生成器 / `async` / `yield from` 仍回退到源码执行（语义正确，只是不加速）；
- Linux/macOS 的引导器未实现（需要在目标机器上补 stub 与平台接口）；
- 产物路径超过 Windows MAX_PATH（260）会启动失败；
- AOT 函数的栈帧不在 traceback 里（用异常注解 `crft AOT: 模块:函数` 弥补）。

