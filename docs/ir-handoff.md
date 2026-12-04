# IR 交接：现状、三个方向的切入点、踩过的坑

这份文档写给**接手继续干的人**（或下一轮的我）。它不重复 [IR 优化](ir-optimization.md) 里的
收益台账与负结果表，而是回答：**现在是什么状态、往哪走、每一步怎么验证、哪些地方别碰**。

## 1. 现状（三十多轮之后）

| 维度 | 状态 | 证据 |
| --- | --- | --- |
| IR 数据模型 | 稳定：`span` / 通用遍历 / 三层 `validate()` / 无损快照 `dump+load` | `src/crft/compiler/ir.py`，`tests/test_ir_optimize.py` 的 `IrContractTest` |
| 优化遍 | `annotate_bindings` -> `propagate_constants` -> `annotate_types`，**幂等** | `optimize.optimize_body`；`test_optimize_pipeline_is_idempotent` |
| 静态事实 | `binding` / `int_safe` / `ty`（int、str、none、cls:X）**咨询性**，出错绝不影响编译 | `optimize.annotate_types`、`intflow.analyze_int_locals` |
| codegen 快路径 | 方法、容器、切片、遍历、格式化**基本全覆盖**（34 种形状的清单） | `python scripts/shape_inventory.py` |
| 质量门 | 单测 573 / 差分 fuzz / IR 指纹 / C 体积指纹 / 覆盖率扫描 | `scripts/check.py`（940 s，八步 PASS） |

**一句话**：在当前架构（语义树 IR + 逐表达式发射 + 装箱值）下，
「看起来能省一次调用」的地方已经挖完 —— 见 `ir-optimization.md` 的负结果表。

## 2. 三个方向怎么切进去

### 方向 A：真正的 unboxing（类型化 IR 的终点）

**为什么只有它还能动**：`attribute_reads` 1.08×、`matrix_ops` 1.21× 的上限都是「装箱的泛型算术」。
给它加检查是负收益（四次实测），唯一出路是让**值本身**不带箱子。

**切入点（按风险从低到高）**：

1. `intflow` 的结论只覆盖「名字级的整数局部」。第一步可以把它换成**值级的类型格**：
   `optimize.annotate_types` 已经有 per-`name` 的 `ty`，把它扩成 per-表达式（binop 结果、调用结果、下标结果）的类型；
   仍然只做**咨询性**标注，先不改变发射。验证：`ir_fingerprint` 的 `t` 字段覆盖率（现在 29/305 函数有事实）。
2. 第二步让 `codegen.emit_expr` 对「确定是 int 的表达式」走 `emit_int_value`（现在只有赋值点会走）。
   风险点：**每个值都要有 tag**，所以一旦进入这条路径，读写两侧都要维护它 —— 这是为什么要先做值级类型格。
3. 只有在 1、2 都稳定后，才考虑「把 tag 放进实例槽位」（属性级 unboxing）—— 那要改结构体布局与类槽位映射。

**每一步的验证方式（缺一不可）**：`tests.test_no_leak`、`test_differential_fuzz`、`scripts/check_coverage.py`（642 模块 / 0 崩溃）、
`build/_snapshot2.py`（20 模块基线 1450/26）、`tests/bench/bench_aot.py --repeat 5`（GEO 不低于 1.55×）。

### 方向 B：覆盖率（生成器 / async）

> **进度（第 40 轮）**：管道已打通（`yield` 进 IR、`CRFT_GENERATORS` 开关、诚实回退、测试钉住），
> 状态机未实现。详细分步计划与设计见 [生成器实现计划](generators.md)。


**量级**：stdlib 的 453 个函数回退里 **397 个（88%）** 是生成器或 async。与 IR 无关，纯 codegen 工作量。

**切入点**：`codegen.FunctionGen` 现在假设「一个函数一次调用跑到底」；生成器需要状态机。
最小可行切片：先支持**没有 `try/finally` 包裹、也没有 `with` 跨越 `yield`** 的生成器（真实代码里占多数），
状态机只保存「局部变量 + 恢复点编号」，`yield` 处 `return` 一个值并把上下文挂到生成器对象上。
**不要**一开始就碰 `throw` / `close` / `yield from`（`YieldFrom` 目前有 9 个函数回退）。

### 方向 C：把已完成的工作交付出去

33 个文件、约 8.5k 行改动**全部暂存未提交**。建议按五组拆分（每组都能独立通过门禁）：

1. IR 基础设施：`ir.py`（快照/validate/遍历）、`tests/test_ir_optimize.py` 的 IrTools/Contract、`tests/test_ir_fingerprint.py`；
2. 优化遍与事实：`optimize.py`、`intflow.py`、`driver._int_safe/_str_safe`、对应测试与语料；
3. codegen 快路径：`codegen.py` 的整数/字符串/切片/下标/格式化分支、`runtime.py` 助手；
4. 门禁与工具：`scripts/ir_fingerprint.py`、`scripts/c_size_fingerprint.py`、`scripts/shape_inventory.py`、`scripts/check_coverage.py` 的 `CRFT_IR_VALIDATE`；
5. 文档：`docs/ir-optimization.md`、`docs/architecture.md`、`docs/testing.md`、`CHANGELOG.md`。

## 3. 十条别踩的坑（都是真踩过的）

1. **加特判前先 `grep` 一遍 `codegen.py`**：`list.append`、`s.split(sep)`、`str.find` 都"早就有了"，我白白做了三次 A/B。
2. **不要给装箱算术/比较/属性读"加检查"**：`PyNumber_Add` 特判 0.93×、属性取 C 值 0.94×。
3. **负结果带时效**：`%`/`//` 进不装箱在 #161 是负的，第 21 轮重测是 2.3~3.1×（因为 tag 机制成熟了）。
4. **`PyList_GetSlice` / `PyTuple_GetSlice` 不折算负索引**（把 `-3` 钳成 0），负边界必须自己算。
5. **临时量复用的簿记按"行首形态"识别**：把装箱回退缩进成 `else { ... }` 会让复用失效（6 个槽位涨到 13）。
   用 `if (ok) { ...; goto done; }` + 原样回退 + `done: ;`。
6. **`codegen` 里没有 `import ir`**：合成本 binop 节点前先确认导入，否则 `NameError` 会让整个模块回退。
7. **`ir.dump` 的 `$` 标签必须覆盖所有非常规常量**（复数 / `frozenset` / `...`），漏一个就让整条工具链抛 `TypeError`。
8. **事实层必须"咨询性"**：任何异常都要降级成"没有事实"（第 16 轮 `annassign` 的 tuple 让 340 个函数静默回退，单测全绿）。
9. **改 codegen 后要跑 `c_size_fingerprint.py`**：等价但变胖也是一种回归（第 23 轮 `pprint` +23 KB）。
10. **基准必须 5 轮**：3 轮会把 1.51× 量成 1.47×；基准是 GEO + 耗时加权两个口径，单看一个会误判。

## 4. 每轮开工清单

```powershell
python scripts/check_fast.py           # 3 分钟内知道有没有砸（271 项）
python scripts/shape_inventory.py      # 想加特判之前：先看这张表里已有的
python tests/bench/bench_aot.py --repeat 5
```

改动落地前的完整验证顺序（我每轮都按这个跑）：

1. `python -m unittest tests.test_ir_optimize`（IR 层单测，约 2 s）
2. 差分：`tests.test_differential_fuzz*` + `tests.test_no_leak`
3. `python scripts/check_coverage.py`（642 模块 / 0 崩溃 / AOT 15013）
4. `python build/_snapshot2.py`（20 模块基线：AOT 1450 / 回退 26 / `problems: none`）
5. `python scripts/ir_fingerprint.py` 与 `c_size_fingerprint.py`（有意改动再 `--write`）
6. `python scripts/check_fast.py`，提交前 `python scripts/check.py`
