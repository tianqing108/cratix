# 测试与质量门

这份文档回答三件事：**有哪些测试**、**什么时候跑哪个**、**它们分别守住什么**。

## 1. 两档门禁

| 档 | 命令 | 实测耗时 | 用途 |
| --- | --- | --- | --- |
| 快档 | `python scripts/check_fast.py` | **约 30 s** | 改一行就想知道有没有砸 |
| 完整 | `python scripts/check.py` | **约 880 s**（测试并行 4 路；串行约 2500 s） | 提交前 / 发布前 |
| 全量 | `python scripts/check.py --full` | 约 1800 s | 夜间 / 发版（多 4 个第三方包探针 + 克隆自检 + 性能基准） |

> **并行会放大耗时**：`tests/test_fast_gate.py` 在并行时会把快档再跑一遍（它自己就是那条测试），
> 抢 CPU 的情况下实测 140-200 s（串行 25 s）。所以它的**耗时上限在并行时自动放宽到 900 s**，
> 串行仍是 180 s —— 只放宽这一条，其它耗时断言不受影响。

**测试默认并行**（`scripts/run_tests.py --jobs N`）：按**模块**起子进程（不是按用例）✅，
同一模块里的用例常共用工程/缓存，拆开跑会互相踩 ✅。实测 176 个模块 4 路 **0 失败** ✅、
墙钟从 **约 41 分钟降到约 14 分钟** ✅；`CRFT_TEST_JOBS=1` 可强制串行 ✅。

**快档的名单是显式的**（`scripts/run_tests.py` 里的 `FAST_MODULES`）：只有**不编 C** 的模块进名单。
为什么不在运行时按耗时过滤？实测过：按名字猜（跳过含 `e2e` / `fuzz` / `semantics` 的）会漏掉
`test_fallback`（34 s）、`test_bench_json`（33 s）、`test_scripts_console`（28 s）这些**名字里不带关键词但照样编 C** 的用例，
结果"快档"跑成了 599 s。**显式名单才靠得住。**

## 2. 完整门禁的八个步骤

| 步骤 | 守住什么 | 典型耗时 |
| --- | --- | --- |
| 单元测试 | 见下面第 3 节 | 约 825 s（并行 4 路；串行约 2480 s） |
| 示例工程构建（stats / notes · 严格 AOT） | 真实 CLI 形态能过严格 AOT | 各 4~18 s |
| 文档自检 | 文档里的仓库路径与相对链接都真实存在 | 0.2 s |
| 仓库自检 | `src` 下每个 `.py` 都被 git 跟踪（曾被裸 `build/` 忽略整个源码包） | 0 s |
| AOT 覆盖率扫描 | 标准库 642 + pip 404 个模块：**0 崩溃**，并记录 AOT 函数占比 | 约 27 s |
| hello 严格 AOT | 最小工程 | 约 5 s |
| 产物冒烟运行 | 产物能独立跑（零落盘复检） | 0.7 s |
| 产物真实入口运行 | 走 `--entry` 真入口，退出码 0 | 0.6 s |

## 3. 单元测试的几类

| 类别 | 例子 | 守住什么 |
| --- | --- | --- |
| **差分**（AOT vs 源码） | `test_shape_matrix`（37 种语句形态）、`test_numeric_semantics`、`test_string_formatting`、`test_exception_control_flow` | 同一段源码在 AOT 里跑出**逐字符一致**的结果 |
| **随机 fuzz** | `test_random_program_fuzz`（整数域）、`test_random_container_fuzz`（容器/字符串） | 我们**想不到**的形态组合；固定种子可复现 |
| **e2e / 打包** | `test_cache_command`、`test_reproducible_build`、`test_long_path_guard` | 产物、缓存、长路径、可复现性这些**流程**行为 |
| **语义细节** | `test_unbound_locals`、`test_int_optimized_unbound`、`test_metaclass_semantics`、`test_protocol_methods` | 优化路径不能破坏语义 |
| **前端/CLI 文案** | `test_cli_*`、`test_doctor*`、`test_info_*` | 命令输出、JSON 契约、文档同步 |
| **指纹门** | `test_ir_fingerprint`（优化后的 IR 形状）、`test_c_size_fingerprint`（生成的 C 字节数） | 「**语义不变但形状/体积变了**」这类回归：IR 侧与 codegen 侧各一道闸 |

## 4. 差分测试怎么写（模板）

```python
# 子进程里：同一份源码，一边 compile+build_pyd+load，一边直接 exec
mc = driver.compile_module(src_path, "mod")
pyd = driver.build_pyd(mc, tmp)
aot = loader.load_compiled_module(pyd, mc.init_symbol)
ns = {}
exec(compile(SOURCE, str(src_path), "exec"), ns)

for name in FUNCS:
    expected = outcome(ns[name])      # ["ok", repr(...)] 或 ["exc", 类型名]
    actual = outcome(getattr(aot, name))
    assert expected == actual, (name, expected, actual)
```

**要点**：每个用例要么比 `repr(返回值)`，要么比**异常类型**——不要只比"没崩"。
随机 fuzz 还要**保证生成程序能终止**（我们踩过：生成器把 `while` 计数器当成随机变量改，把 fuzz 卡了 30 分钟）。

## 5. 什么时候跑哪个

- **边写边跑**：`python scripts/check_fast.py`（30 s）。
- **改编译器核心**（`codegen.py` / `intflow.py` / `driver.py`）：至少再跑「差分 + fuzz」那几套：
  `python -m unittest tests.test_shape_matrix tests.test_random_program_fuzz tests.test_unbound_locals`。
- **提交前**：完整门禁。它会告诉你每步耗时与最慢的用例。
- **性能改动**：`python tests/bench/bench_aot.py --repeat 5`（**必须 5 轮**：3 轮会把 1.51× 量成 1.47×）。
- **改 codegen 之后**：`python scripts/c_size_fingerprint.py` —— 它比对每个语料的 C 字节数，
  专门抓「等价但变胖」（第 23 轮那次实验让 `pprint`/`random` 各涨 ~20 KB，就是这类）。有意改动跑 `--write`。

## 6. 卡住了怎么排查

| 现象 | 先看哪儿 |
| --- | --- |
| 门禁红了 | `build/check-fail-<步骤>.log`（每步失败都会落盘） |
| 某个用例慢 | 门禁输出末尾的「最慢的 N 项」 |
| AOT 覆盖率掉 | `crft explain --only fallback --top 20`，或跑 `scripts/check_coverage.py` |
| 产物跑不起来 | `crft verify <exe>`（零落盘复检）、`crft explain` |
