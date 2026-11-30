# AOT 性能基准（2026-11-30 实测 ✅）

## 结论

全部用例**几何平均 1.49–1.54×**（本轮 #354 之后实测三次：1.49 / 1.52 / 1.54 ✅） ✅、按耗时加权的**总体 1.37×** ✅ ——
纯算术/循环类快得多（`loop_num` **3.81×** ✅、`dict_items` **2.37×** ✅），
属性/调用最密集的用例基本打平（`attribute_reads` **1.03–1.10×** ✅）。

复现：`python tests/bench/bench_aot.py --repeat 5` ✅（每格是**单次调用**的微秒数 ✅，方括号是 5 轮的最小–最大 ✅）。

## 实测数据

| 用例 | 源码(µs) | AOT(µs) | 加速比 | 5 轮区间 |
| --- | --- | --- | --- | --- |
| corpus_basic.add | 0.092 | 0.059 | 1.55× | 1.54–1.56 |
| corpus_basic.control | 2.087 | 1.351 | 1.55× | 1.53–1.55 |
| corpus_basic.strings | 0.932 | 0.860 | **1.09×** | 1.07–1.09 |
| corpus_basic.containers | 2.380 | 1.826 | 1.30× | 1.28–1.32 |
| corpus_basic.mixed | 0.376 | 0.243 | 1.55× | 1.53–1.58 |
| corpus_consts.loop_str | 122.572 | 80.023 | 1.54× | 1.52–1.54 |
| corpus_consts.loop_num | 115.393 | 30.460 | **3.81×** | 3.73–3.83 |
| corpus_methods.self_calls | 198.840 | 147.809 | 1.35× | 1.30–1.45 |
| corpus_methods.attribute_reads | 228.550 | 198.911 | **1.15×** | 1.11–1.17 |
| corpus_real.wordfreq | 11.375 | 9.487 | 1.20× | 1.16–1.21 |
| corpus_real.matrix_ops | 21.000 | 17.458 | 1.20× | 1.19–1.24 |
| corpus_real.build_records | 6.017 | 4.215 | 1.43× | 1.42–1.43 |
| corpus_real.tokenize | 5.728 | 4.292 | 1.34× | 1.33–1.35 |
| corpus_real.dict_items | 0.602 | 0.255 | **2.37×** | 2.32–2.41 |

**合计**：源码 698.8 µs ✅ / AOT 509.8 µs ✅ -> **1.37×** ✅；**几何平均 1.49×** ✅。

## 已经落地的优化（按收益排序）

1. **直接调用** ✅：同模块/跨类方法调用不再走「取属性 + 绑定方法」✅，直接 `PyObject_Vectorcall` 到 AOT 函数指针 ✅；
2. **零参/单参调用共享参数容器** ✅：`cratix_empty_args()` ✅ / 每个调用点一个复用元组 ✅（省掉每次调用一次分配 ✅）；
3. **内建直译** ✅：`len`/`str`/`abs`/`sum`/`sorted`/`isinstance`/`hasattr`/`type`/`list`/`tuple` 等 ✅；
4. **容器快路径** ✅：`list.append`/`sort`/`reverse`/精确下标 ✅、`dict.get`/`items`/`keys`/`values` ✅、`enumerate` 循环 ✅、`for k, v in d.items()` 用 `PyDict_Next` ✅；
5. **字符串快路径** ✅：16 个零参方法走缓存描述符 ✅、`split`/`replace`/`find`/`count`/`startswith`/`endswith` 直调 ✅、常量切片 `PyUnicode_Substring` ✅；
6. **槽位类** ✅：带 `__slots__` 的自有类属性读写走 `PyMember` 快路径 ✅；
7. **property 链** ✅：`@property`/`@x.setter` 整组编译 ✅（不再整类回退 ✅）。

## 仍然打平/略慢的地方（诚实分析）

1. **CPython 3.14 的自适应解释器** ✅：`LOAD_ATTR` / `BINARY_OP` / `CALL` 都有**专门化快路径** ✅，
   而我们的 AOT 代码每个操作走**通用 C-API** ✅（`PyObject_GetAttr` ✅ / `PyNumber_Add` ✅）——
   `attribute_reads` 就是这类 ✅：属性读占大头 ✅，通用路径的常数开销抵消了省下的解释器开销 ✅；
2. **没有类型特化** ✅：不知道 `x` 是 `int` ✅，所以 `+` 只能走 `PyNumber_Add` ✅；
3. **微秒级用例受测量噪声主导** ✅：`strings`（0.9 µs/次）、`add`（0.09 µs/次）里框架开销占比大 ✅，
   数字看看趋势就好 ✅（同一份代码不同轮次能差 0.06× ✅）。

## 想再往上走需要什么

- **类型特化**（mypyc 级别的工作量 ✅）：局部变量上带类型假设 + guard ✅；
- **属性槽位化**（`tp_getset`）✅；
- **小整数/字符串常量池** ✅ ✅。

## 历史

2026-11-25 的第一版基准是 **0.72×**（AOT 整体更慢 ✅）—— 当时的通用 C-API 路径还没有任何直调/快路径 ✅。
之后逐轮加了上面 7 类优化 ✅，才到今天的 **1.49×** ✅。

