# IR 优化：契约、事实、实测结论

这份文档把 AOT 编译器的**中间表示（IR）**与它上面的优化工作集中说清楚：
IR 的契约是什么、优化管线怎么跑、静态事实被谁消费、每一条优化**实测值多少**、
以及**哪些方向已经被证否**。目标读者是要改编译器的人，以及想知道"还能快多少"的人。

相关文档：[实现结构](architecture.md)（流水线全貌）、[AOT 基准](bench-aot.md)（跑分口径）、
[交接文档](ir-handoff.md)（要接着做的话从这里开始）、
[限制](limitations.md)（语义边界）。

## 1. 契约：IR 是什么，`validate()` 保证什么

IR 是**语义树**（不是 `ast`）：`Node(kind, data, kids, span)`。枚举式的约束全在 `ir.py` 的表里：

| 表 | 作用 |
| --- | --- |
| `KIND_FIELDS` | 每种 kind 允许哪些 `data` 字段（白名单，写错字段直接 `KeyError`） |
| `KIND_KIDS` | kids 元数 `(min, max)` |
| `KIND_STMT_LISTS` / `KIND_EXPR_LISTS` | 哪些字段装「语句列表」/「目标或表达式列表」 |
| `STMT_KINDS` | 哪些 kind 算语句 |

`validate()` 分三层：

1. **kind 与字段**：节点类型已登记、`data` 字段在白名单内、kids 元数正确、语句表里只放语句；
2. **子树形态**：kids 只允许 `Node` / `None` / 推导式三元组 `(target, iter, ifs)`；语句表里只放语句；
3. **取值域与单节点字段**：`name.ctx ∈ {load,store,del}`、`name.binding ∈ {local,cell,global,builtin,comp}`、
   `name.ty ∈ {int,str,none} 或 cls:*`、`call.keywords` 每条是「名字+节点」二元组、
   `assign.targets`/`classdef.bases`/`delete.targets` 里只能放节点。

第三层是**踩过坑才补的**：`annassign` 的目标曾经是个 tuple 却被当节点用，抛 `AttributeError` 后
静默把 340 个函数变成回退（单测全绿，靠 20 模块基线快照才发现）。

**快照层**（`dump` / `load`，给优化遍做单测与 IR 指纹门用）必须**无损且可 JSON 化**：
`tuple` / `dict` / `bytes` / NaN·±inf / **复数** / **frozenset** / **`...`** 都有 `$` 标签保留形态。
漏一个标签的后果不是"少个字段"，而是**整条工具链抛 TypeError** —— 第 26 轮就这么踩到：
任何含 `1j` 的函数都会让 `json.dumps(dump(...))` 直接失败。

两个**受测的不变量**：

- **全量可验证**：`CRFT_IR_VALIDATE=1` 打开后，642 个标准库模块 + pip 全部通过（`scripts/check_coverage.py` 默认打开）；
- **管线幂等**：`optimize_body` 在同一份 IR 上跑第二遍必须字节相同（语料 + 15 个模块共 525 个函数实测全部幂等）。

## 2. 管线：一遍 IR 上跑什么

```
AST --builder--> IR（构建期：常量折叠、常量分支简化、不可达剪除）
                     |
        optimize.optimize_body：
          1) annotate_bindings   名字绑定事实（local/cell/global/builtin/comp）
          2) propagate_constants 局部常量传播（只碰普通局部、不进嵌套作用域）
          3) annotate_types      类型事实（int/str/none/cls:名字，咨询性）
                  ↓
               codegen --消费事实--> C
```

注意两点：**优化遍只在函数体上跑**（模块体由 driver 按语句索引对齐，改动会错位），
以及**事实层是咨询性的** —— `annotate_types` 出任何问题都当「没有事实」，绝不允许它让函数回退。

## 3. 事实与消费者（每条都实测过收益）

| 事实 | 来源 | 消费者 | 实测 |
| --- | --- | --- | --- |
| `binding` | `annotate_bindings` | 内建快路径（`len`/`range`/`enumerate`/`super`）不再被遮蔽 | 修掉 `def f(len): ...` 误用内建 |
| `int_safe` | `intflow`（整数流） | 局部**不装箱**（tag + `long long`）、条件比较零分配 | `while i < n`（本地界）**29.8×** |
| 整数来源 | `len/ord/abs/min/max` + **`//`/`%`** + **`& | ^ << >>`** + **值级**（三元 / `int(x)` / `~x`） | 累加器进整数流 | `total += len(x)` **1.54×**、`ord` 累加 **4.93×**、
| | | | `%`/`//` 累加 **2.26× / 3.06×**（第 21 轮，推翻 #161）；位运算循环 **16.5×**（第 37 轮）；
| | | | 三元表达式 **2.33×**、`int(x)` 恒等 **26.7×**、`~x` **25.4×**（第 38 轮，值级事实） |
| 列表元素整数推测 | `xs[i]`（纯接收者/下标）+ 双守卫 | 累加器进整数流 | A/B **1.16×**；bench `matrix_ops` **1.22× -> 1.54×**（第 39 轮） |
| `ty == "str"` | `annotate_types` | `s = s + t` / `s += t` -> `PyUnicode_Append` | 追加点 0 -> 5 处（28 模块）；循环拼接 **1.16×** |
| `ty == "cls:X"` | `annotate_types` + 类属性预扫 | 槽位读、跨类直调、**链式** `self.child.v` | 链式读 9 处（22 模块）；守卫兜底，猜错只变慢 |
| 条件上下文 | `emit_condition` | `if`/`while`/`assert`/三元/推导式过滤不物化 `True/False` | C 体积 `re/_parser` −41.7 KB（该轮） |
| 整数局部 + **复合赋值** | 第 24 轮：`+= -= *= //= %=` 有 C 值路径（复用 `emit_int_value` 的溢出/除零守卫） |
| | | `total += i` 循环 **2.84×**（A/B，同一份源码只切换这一条路径） |
| 临时量复用 | `emit` 钩子 + epoch | 复用「刚被置 NULL」的槽位 | C 体积 `re/_parser` −97 KB、`random` −72 KB |
| 静态脚手架 | 编译期可判定 | 不发空 `else` / 无用退栈段 | `re/_parser` −33 KB（叠加上一条） |

## 4. 实测：每条路径的覆盖率

15 个标准库模块 / 218 个函数（`build/_probe_pathstats.py`）：

| 路径 | 覆盖 |
| --- | --- |
| `METH_FASTCALL`（免建参数 tuple） | **46.8%** |
| `maybe_unbound`（省读前 NULL 检查） | 11.9% |
| `local_types`（槽位快路径） | 5.0% |
| 整数不装箱（含 `//`/`%`） | 3.7%（第 21 轮起运算符集更宽） |
| `str_safe`（旧规则） | **0.0%**（已由类型事实取代） |

整数流被挡的原因 top：`赋值不是纯整数表达式` **2738**、`只在逃逸位置使用` 358、
`属性赋值目标` 249、`非 range 的 for 目标` 239、`推导式目标` 230。

## 5. 已验证的负结果（别再试）

| 想法 | 实测 | 结论 |
| --- | --- | --- |
| 给 `PyNumber_Add` 包「精确 int 快路径」 | **第 22 轮重测（同一份生成代码只替换那一行）0.93×**，与大循环 #91 的结论一致 | 泛型实现已高度优化，要快只能**不装箱** |
| 给 `PyObject_RichCompareBool` 包「精确 int 快路径」 | 第 22 轮重测 **1.02~1.04×**（比 #161 记录的负结果好） | 3% 不足以抵消每处比较 ~8 行 C（体积会碰 #185 上限），**先不做**；若体积不再是约束可优先捡这条 |
| 比较进不装箱 | 负收益（#161） | 仍不做 |
| ~~`%` / `//` 进不装箱~~ | **#161 时期的负结果，第 21 轮被推翻**：现在实测 `total += i % 10` **2.26×**、
  `total += i // 3` **3.06×**（400k 轮，同一份源码只切换运算符集） | 已落地：floor 语义走 `crft_floor_div/mod` 助手，
  除零/溢出退回装箱（`ZeroDivisionError` 与任意精度语义不变） |
| 方法 `FASTCALL` / 局部接收者直调 | 负收益（#191/#192/#193） | tuple 复用不足以抵消额外分支 |
| 给 `str_safe` 补 `s += x` | 1320 个函数里 0 -> 2 个 | 收益太小，改由类型事实处理 |
| `local_types` 复制传播（`q = p`）+ 类型不清空 | 10 个真实文件里槽位守卫/直调 **+0** | 别名形状很少和属性读同时出现 |
| 整数流放宽赋值形状（for/解包/海象/属性/下标） | 每条写入路径都要维护 tag 不变式 | **#434 类崩溃**的温床，不做 |
| `fastcall` 扩到带默认值签名 | 要复制整套默认值绑定逻辑 | 撞 #189/#427/#454 雷区，只省一次小分配 |
| **参数**（带入口守卫）进整数流 —— 第 23 轮实现后撤回，**第 25 轮重试并落地** |
  第一次：合成循环 2.60×/26.8×，但基准 **GEO 1.55 -> 1.51**（`add` 1.29、`control` 1.70）-> 撤回。
  两条根因已修：① 纯参数互相证明 → **锚点规则**（函数里要有非参数整数局部）；
  ② 被复合赋值的参数 → 第 24 轮补了 `+=`/`-=`/`*=`/`//=`/`%=` 的 C 值路径。
  重试结果：**GEO 1.53 -> 1.57**、加权 1.37 -> 1.39、`control` **1.71 -> 2.36**、`add` 1.58（无回归）；
  覆盖率与 C 体积几乎不变（`csv` +4 KB、`random` +5 KB），语义 0 mismatch | **已落地** |
| `for x in list` 改成下标循环 | A/B **1.019×** | 不赚：`list_iterator` 本身就是 C 循环，没有 Python 层调用可省 |
| 把 `enumerate(xs)` 内联成手写索引循环 | 手写索引 **0.67×**（比 `enumerate` 还慢） | 不赚：CPython 的 `enumerate` + 元组 freelist 已比"取下标 + 装箱索引"更快 |
| 局部 CSE | IR 里可安全复用的纯子表达式几乎只有常量（已走常量池） | 真正的 CSE 需要先重构**所有权模型** |

### 5.0 已经有的「方法调用守卫」（别再重复加）

| 形状 | 现成的快路径 |
| --- | --- |
| `lst.append(x)` | `PyList_CheckExact` + `PyList_Append`（命中不建绑定方法） |
| `d.get(k, 默认)` | `PyDict_GetItemWithError`（未命中才回落，默认值 INCREF） |
| `x in d` / `x in lst` | `PySequence_Contains` + 精确类型分支 |
| `o[i]`（列表/元组 + 精确 int 下标） | `PyList_GET_ITEM` / `PyTuple_GET_ITEM` 守卫 |
| `o[i] = v`（精确 list + 精确 int） | 第 29 轮补：`PyList_CheckExact` + 直接写槽位（A/B **1.079×**） |
| 选定 `str` 方法（`lower`/`strip`/`isalnum`… 0 参） | `crft_str_call0`（调**未绑定描述符**，不建绑定方法） |
| `s.startswith(x)` / `s.endswith(x)` | `PyUnicode_Tailmatch`（CPython 公开 API） |
| `s.find/index/count/rfind/rindex(x)` | `PyUnicode_Find` / `PyUnicode_Count`（未命中返回 -1，不抛） |
| `s.split()` / `s.split(sep)` / `s.rsplit` / `s.splitlines()` | `PyUnicode_Split` / `PyUnicode_RSplit` / `PyUnicode_Splitlines` |
| `s.replace(a, b)` / `sep.join(xs)` | `PyUnicode_Replace` / `PyUnicode_Join` |
| `"…%d…" % x`（**字面量**格式串） | 第 32 轮补：编译期换成 `PyUnicode_Format`（A/B 1.03×，运行时零分支） |
| `s[a:b]`（常量边界） | `PyUnicode_Substring` |
| `xs[a:b]`（精确 list + 常量边界） | 第 30 轮补：`PyList_GetSlice`（A/B **2.17×**；**负数边界要自己折算** —— 这个 C API 把负数直接钳成 0） |
| `t[a:b]`（精确 tuple + 常量边界） | 第 31 轮补：`PyTuple_GetSlice`（A/B **4.78×**，同一个负数坑） |
| `lst.sort()` / `lst.reverse()` | `PyList_Sort` / `PyList_Reverse` |

第 28 轮、第 30 轮各踩过一次：想给 `list.append` / `s.split(sep)` 加「新」特判，A/B 只量到 **1.008× / 0.989×** ——
一查发现路径早就存在，
那次实验实际是在既有快路径的 `else` 分支里又套了一层。**加特判前先 grep 一遍 `codegen.py`。**

### 5.1 一个可复用的 A/B 方法（判断「装箱特判」值不值）

不要靠直觉，也不要在编译器里加开关：**拿同一份生成的 C，只替换那一条语句，再各编一次测时**。
现成工具是 [scripts/probe_int_ab.py](../scripts/probe_int_ab.py)：

```powershell
python scripts/probe_int_ab.py                 # 加号 / 比较两组，各跑一次
python scripts/probe_int_ab.py --repeat 15     # 更稳的重复次数
```

实现方式就三步：`driver.compile_module` 正常编 → 把 `mc.c_source` 里那**一行**换掉 → `driver.build_pyd` 用不同
`fingerprint` 再编一份，两个模块各自测时。差异完全归因于那一行，不受其它优化影响。

第 22 轮就是用这个方法量出「加号特判 0.93×、比较特判 1.03×」的 —— 两者只差在那一行，
所以差异全部归因于这个改写，不受其它优化影响。

## 5.5 收益台账（落地项，按实测加速排序）

这一节是三十三轮工作的**账本**：每一条都写清楚「改了什么、实测多少、怎么测的」。
数字都来自仓库内的探针或 `tests/bench/bench_aot.py --repeat 5`（机器不同会有 ±5% 波动）。

| 实测 | 改动 | 测量方式 |
| --- | --- | --- |
| **26.8×** | 整数参数（入口守卫）让 `while i < n` 变成 C 比较 | `build/_probe_params.py`：`count_while(300k)` |
| **4.78×** | 元组常量切片 → `PyTuple_GetSlice` | 探针：300k 轮 `pair[1:4]` |
| **4.9×** | `ord` 累加进整数流 | `IntSourceTest` 对比源码 |
| **2.84×** | 复合赋值 `+=/-=/*=//=%=` 的 C 值路径 | A/B：同一份源码只切换该路径 |
| **2.6×** | `len()` 累加进整数流 / 整数参数版 `loop_sum` | `IntSourceTest`、`_probe_params.py` |
| **2.38×** | 条件上下文零分配（`while n > 0:` + `n -= 1`） | bench `corpus_basic.control` |
| **2.3×** | `//` 与 `%` 进整数流（含负数地板语义） | A/B 400k 轮：`total + i // 3` |
| **2.17×** | 列表常量切片 → `PyList_GetSlice` | A/B：300k 轮 `xs[1:4]` |
| **1.6×** | 内建快路径认绑定（`len`/`range`/`enumerate`/`super`） | bench `add` / `mixed` / `build_records` |
| **1.55×** | **整体 GEO**（14 个用例）/ 1.35× 耗时加权 | `bench_aot.py --repeat 5` |
| **1.42×** | 字面量 `%` 格式串 → `PyUnicode_Format`（对照 Python 源码） | 探针 200k 轮 |
| **1.3×** | 字符串切片 → `PyUnicode_Substring`；槽位属性读写 | bench `strings` / `containers` |
| **1.16×** | `s += t` 走 `PyUnicode_Append`（类型事实） | 探针 20k 轮 |
| **1.03×** | `PyUnicode_Format` vs `PyNumber_Remainder`（隔离 A/B） | A/B |
| **≈0.95×** | 生成 C 的体积（临时量复用 + 静态脚手架剪除） | C 体积指纹门：`re/_parser` −97 KB |

### 5.6 账本的另一半：被证否的方向（别再试）

| 实测 | 方向 |
| --- | --- |
| 0.93× | 给 `PyNumber_Add` 包精确 int 特判（#91，第 22 轮复测） |
| 0.989× | 用"未绑定描述符"加速 `s.split(sep)`（第 30 轮） |
| 1.008× | 给 `list.append` 加守卫（**早就有了**，第 28 轮） |
| 0.94× | 槽位属性 `p.value` 的整数推测（`Py_TYPE` 守卫 + 取 C 值，第 34 轮） |
| 1.019× | `for x in list` 改成下标循环（第 32 轮） |
| 0.67× | 把 `enumerate(xs)` 内联成手写索引循环（第 32 轮） |
| ±0 | 参数 unboxing 的第一次尝试（第 23 轮撤回，第 25 轮修完前置后落地） |
| ±0 | `local_types` 复制传播 / 属性 inline cache / 别名形状特化（第 18、20 轮） |

> 一句话总结：**能省掉"我们自己创建的分配"或"装箱"的改动都有两位数到一位数的收益；
> 凡是"重新实现一遍 CPython 已有的 C 快速路径"的改动，收益都在 1.0× 附近。**
## 6. 还剩什么（按实测性价比重排）

1. **真正的 unboxing（类型化 IR 的终点）** —— 现在只有「事实 + 消费者」，运算仍然是 `PyNumber_*`。
   要让**值**整体不带箱子，得把 `intflow` 扩成通用类型格并重写运算发射：重构级，风险最高、上限也最高。
   证据：`attribute_reads`（1.06~1.10×）的瓶颈**不是属性查找**（槽位快路径早就命中），而是每次泛型加法。
2. **覆盖率**：生成器 / async 占全部函数回退的 87%（状态机化，与 IR 无关但收益最实在）。
3. **属性 inline cache（运行时）**：只救「接收者类型未知」，对现有基准帮助有限。

## 7. 怎么跑这些验证

```powershell
python scripts/check_fast.py          # 快档门禁（含 IR 单测 175 项）
python scripts/check_coverage.py      # 全量扫：CRFT_IR_VALIDATE 默认打开
python scripts/ir_fingerprint.py      # IR 形状指纹（改优化器后要 --write）
python scripts/c_size_fingerprint.py  # C 体积指纹（改 codegen 后要 --write）
python scripts/shape_inventory.py     # 形状 -> 生成 C 用了哪些快路径（动手前先看）
python tests/bench/bench_aot.py --repeat 5   # AOT 基准
```

定位 IR 问题的落点：`crft explain --ir`（每函数的节点数 / 名字绑定 / 整数读 / 类型事实 / 优化遍命中）、
`crft explain --only fallback`（为什么回退）、`CRFT_IR_VALIDATE=1`（结构自检）。
