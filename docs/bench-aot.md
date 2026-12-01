# AOT 性能基准（2026-12-01 实测）

## 结论

全部用例**几何平均 1.48–1.51×**（本轮三次实测：1.48 / 1.50 / 1.51）、按耗时加权的**总体 1.40–1.43×** ——
纯算术/循环类快得多（`loop_num` **3.71–3.81×**、`dict_items` **2.36×**），
属性/调用最密集的用例基本打平（`attribute_reads` **1.11–1.15×**、`strings` **1.09×**）。

复现：

```
python tests/bench/bench_aot.py --repeat 5          # 人类可读表格（每格是单次调用微秒数，方括号是 5 轮最小–最大）
python tests/bench/bench_aot.py --repeat 3 --json   # CI 用：JSON（cases / total_speedup / geo_mean）
```

## 实测数据

| 用例 | 源码(µs) | AOT(µs) | 加速比 | 5 轮区间 |
| --- | --- | --- | --- | --- |
| corpus_basic.add | 0.092 | 0.058 | 1.59× | 1.58–1.60 |
| corpus_basic.control | 2.067 | 1.345 | 1.54× | 1.53–1.54 |
| corpus_basic.strings | 0.927 | 0.852 | **1.09×** | 1.07–1.09 |
| corpus_basic.containers | 2.320 | 1.805 | 1.29× | 1.27–1.30 |
| corpus_basic.mixed | 0.370 | 0.241 | 1.53× | 1.52–1.55 |
| corpus_consts.loop_str | 123.000 | 82.223 | 1.51× | 1.48–1.50 |
| corpus_consts.loop_num | 116.542 | 31.332 | **3.71×** | 3.69–3.72 |
| corpus_methods.self_calls | 191.174 | 149.290 | 1.27× | 1.20–1.30 |
| corpus_methods.attribute_reads | 220.700 | 198.684 | **1.11×** | 1.10–1.15 |
| corpus_real.wordfreq | 11.388 | 9.660 | 1.17× | 1.16–1.20 |
| corpus_real.matrix_ops | 21.140 | 17.996 | 1.18× | 1.17–1.19 |
| corpus_real.build_records | 5.904 | 4.202 | 1.40× | 1.27–1.42 |
| corpus_real.tokenize | 5.785 | 4.330 | 1.34× | 1.33–1.34 |
| corpus_real.dict_items | 0.592 | 0.252 | **2.36×** | 2.33–2.37 |

加权总体 **1.40–1.43×**（源约 700–728 µs / AOT 约 488–517 µs）、几何平均 **1.48×** —— 与上一版文档（1.37× / 1.49–1.54×）相比：
加权总体略升（长用例受益于这几轮的容器/循环优化），几何平均持平（短用例噪声大）。

## 怎么看这些数字

1. **单次调用微秒数**：每格是 `iters` 次调用的总时间除以次数，取 `--repeat` 轮里最快的一轮；方括号是最小–最大，**方差大的格子（如 `self_calls` 1.20–1.30）别当精确值**。
2. **为什么不是全面 2×**：AOT 省的是解释器分派与字节码执行；属性访问、方法调用仍要查描述符/建绑定方法，所以那类用例接近 1×。
3. **优化过的热点**：容器快路径（`list.append`/`sort`/`reverse`/精确下标、`dict.get`/`items`、`enumerate` 循环）、常量池、整数/字符串的「靠 C 值」路径、`cratix_truth` 内联判断。
4. **历史趋势**：`--record` 会把每次结果追加到 `build/bench-history.jsonl`（一行一个 JSON），`--history N` 打印最近 N 次。
