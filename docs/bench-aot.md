# AOT 性能基准（2026-12-02 实测）

## 结论

全部用例**几何平均 1.51×**（本轮五次重复实测 ✅），按耗时加权的**总体 1.42×** ——
纯算术/循环类快得多（`loop_num` **3.94×**、`dict_items` **2.30×**），
属性/调用最密集的用例接近打平（`attribute_reads` **1.09×**、`strings` **1.09×**）。

**这一版是一次「回归检查」** ✅：最近十几轮改的都是**语义/崩溃**（复合赋值传给 `PyNumber_InPlace*` 的对象槽 ✅、
链式赋值的引用所有权 ✅、`**=` 的三参调用 ✅、类体多个 `del` 的重复声明 ✅、整数优化开关 ✅），
很容易顺手把快路径改慢 ✅ —— 实测几何平均仍是 **1.51×** ✅，与上一版一致 ✅。

复现：

```
python tests/bench/bench_aot.py --repeat 5          # 人类可读表格（每格是单次调用微秒数，方括号是 5 轮最小–最大）
python tests/bench/bench_aot.py --repeat 3 --json   # CI 用：JSON（cases / total_speedup / geo_mean）
```

## 实测数据（`--repeat 5` ✅）

| 用例 | 源码(µs) | AOT(µs) | 加速比 | 5 轮区间 |
| --- | --- | --- | --- | --- |
| corpus_basic.add | 0.091 | 0.057 | 1.59× | 1.58–1.60 |
| corpus_basic.control | 2.118 | 1.383 | 1.52× | 1.51–1.53 |
| corpus_basic.strings | 0.933 | 0.855 | **1.09×** | 1.09–1.10 |
| corpus_basic.containers | 2.350 | 1.795 | 1.31× | 1.30–1.31 |
| corpus_basic.mixed | 0.377 | 0.241 | 1.57× | 1.55–1.59 |
| corpus_consts.loop_str | 126.173 | 74.177 | 1.70× | 1.68–1.71 |
| corpus_consts.loop_num | 117.499 | 29.930 | **3.94×** | 3.89–3.95 |
| corpus_methods.self_calls | 191.216 | 151.707 | 1.26× | 1.26–1.28 |
| corpus_methods.attribute_reads | 219.948 | 202.414 | **1.09×** | 1.09–1.09 |
| corpus_real.wordfreq | 11.426 | 9.454 | 1.19× | 1.18–1.21 |
| corpus_real.matrix_ops | 20.901 | 17.628 | 1.18× | 1.17–1.20 |
| corpus_real.build_records | 5.850 | 4.090 | 1.43× | 1.27–1.44 |
| corpus_real.tokenize | 5.696 | 4.302 | 1.33× | 1.32–1.33 |
| corpus_real.dict_items | 0.586 | 0.254 | **2.30×** | 2.30–2.31 |

加权总体 **1.42×**（源约 705 µs / AOT 约 498 µs）、几何平均 **1.51×**。

## 怎么看这些数字

1. **单次调用微秒数**：每格是 `iters` 次调用的总时间除以次数，取 `--repeat` 轮里最快的一轮；方括号是最小–最大，**方差大的格子（如 `build_records` 1.27–1.44）别当精确值**。
2. **`--repeat` 取小了会骗人** ✅：同一份代码 `--repeat 3` 量到 geo **1.47×** ✅、`--repeat 5` 量到 **1.51×** ✅ —— 短用例（`add` 约 60 ns ✅）受频率抖动影响大 ✅，**回报数字一律用 5 轮** ✅。
3. **为什么不是全面 2×**：AOT 省的是解释器分派与字节码执行；属性访问、方法调用仍要查描述符/建绑定方法，所以那类用例接近 1×。
4. **优化过的热点**：容器快路径（`list.append`/`sort`/`reverse`/精确下标、`dict.get`/`items`、`enumerate` 循环）、常量池、整数/字符串的「靠 C 值」路径、`cratix_truth` 内联判断。
5. **历史趋势**：`--record` 会把每次结果追加到 `build/bench-history.jsonl`（一行一个 JSON），`--history N` 打印最近 N 次。
