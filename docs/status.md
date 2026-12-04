# 现状快照（这一版能做什么、不能做什么）

> 这份文档给"第一次接手 / 隔了几个月回来"的人看：**一句话结论 → 能力与证据 → 已知边界 → 下一步 → 怎么验证**。
> 数字都是门禁实测，命令在每节末尾。

## 一句话

**自研 Python 打包工具**：把 Python 工程**编译成原生 `.pyd`**（自己写的 AOT 编译器，走 CPython C-API），
再打进**单文件 exe / 目录**；产物**零落盘**（模块从内存加载）、**字节可复现**（同代码两次构建 sha256 一致）。

## 能力矩阵（每条都有可跑的证据）

| 能力 | 状态 | 证据 |
| --- | --- | --- |
| 单文件 / 目录产物 | ✅ | `crft build`（`examples/hello`），门禁每轮跑「产物冒烟 + 真实入口」 |
| AOT 编译（函数级） | ✅ 标准库 **15225 / 98.4%**、pip **4308 / 95.3%** | `python scripts/check_coverage.py` |
| 崩溃 | ✅ **0**（标准库 642 模块 + pip 404 模块） | 同上 |
| 字节可复现 | ✅ | `tests/e2e/test_reproducible_build.py` |
| 零落盘运行 | ✅ | `crft verify`（零落盘复检） |
| 严格 AOT（CI 用） | ✅ 失败会**列出函数与原因** | `crft build --strict-aot` |
| 资源嵌入 | ✅ 图标 / 版本资源 / DPI 感知清单 / `[build] uac` 提权级别 | `tests/e2e/test_version_resource.py`、`test_manifest.py`、`test_manifest_xml.py` |
| 测试规模 | ✅ **619 项**（完整门禁约 16 分钟） | `python scripts/check.py`（`CRFT_TEST_JOBS=1` 可强制串行） |
| 性能 | ✅ 几何平均 **1.71×**（加权 1.43×） | `python tests/bench/bench_aot.py --repeat 5` |
| 差分探针（AOT vs 源码） | ✅ 4 个真实包 **0 差异 / 0 失败** | `python scripts/check.py --full` |
| 性能（热点用例） | ✅ `control` 2.51× / `loop_num` 4.26× / `matrix_ops` 1.81× | 同上 |
| 资源嵌入（图标 / 版本 / 清单 / UAC） | ✅ VS_VERSIONINFO + DPI 感知清单 + `[build] uac` | `tests/e2e/test_version_resource.py`、`test_manifest.py` |
| 环境体检 | ✅ 逐条判定 + 具体路径 | `crft doctor` |
| 机器可读输出 | ✅ 8 个命令的 `--json` 契约 | `docs/report-json.md` |

## 已知边界（都是**有意**的取舍）

| 边界 | 说明 |
| --- | --- |
| **生成器**（第 40~49 轮） | ✅ **完整**：参数/局部变量/整数 tag 跨挂起、`for`/`while`/`if`/嵌套循环、
跨 `yield` 的 `try/except`/`finally`/`with`、`close`/`throw`/`send`、`yield from`、`return x`（`StopIteration.value`）；
默认打开（`CRFT_GENERATORS=0` 可关）。见 [生成器实现计划](generators.md) |
| **async**（第 50~58 轮） | ✅ `async def`（无 await）/ `await`（整句 + 表达式内 + `while` 条件）/ `async for` / `async with` / **async 生成器** 均已编译并默认打开；只剩短路 `await` 按源码回退。见 [async 计划](async.md) |
| 剩余回退 | **247**（标准库）/ **211**（pip），主要是 `async with`、async 生成器、模块级语句、超大函数 |
| AOT 帧不进 traceback | 异常每离开一个编译函数补一条 `crft AOT: 模块:函数` 备注，从内到外就是调用链 |
| 重名 def + 模块级装饰器 | 整模块回退（#461，语义正确）；9 个模块受影响 |
| 长路径 > 260 | 构建期**提前报错**（`link.exe` 不支持 `\\?\`） |
| Linux / macOS | 交叉编译未实现（扩展模块能编、引导器没有） |
| `vars(obj)` / `__dict__` | AOT 类的实例属性住 C 结构槽位，只显示动态加的属性 |

## 下一步（按价值排序）

1. **`async with` / async 生成器**：生成器与 async 的"常用语法面"已闭环，剩下这两块都有明确原因
（`async with` 需要把错误分派改成可恢复状态机；async 生成器需要 `asend`/`athrow`/`aclose` 三套协议）；
2. **装饰器安装按源码位置插入**：可让那 9 个模块回到 AOT（配方在 ROADMAP #464）；
3. **Linux 引导器**：`memfd_create` + `dlopen('/proc/self/fd/N')`；
4. **测试并行化**：门禁现在约 42 分钟，420+ 项里有大量真实构建。

## 怎么验证（三档）

```bash
python scripts/check_fast.py     # 约 25 s：改一行就想知道有没有砸
python scripts/check.py          # 约 15 分钟（测试并行 4 路）：提交前（单元测试 + 示例构建 + 覆盖率 + 冒烟 + 真实入口）
python scripts/check.py --full   # 约 50 分钟：发版前（多 4 个第三方包探针 + 克隆自检 + 基准）
```

细节：门禁每步守住什么 → [测试与质量门](testing.md)；出问题 → [常见问题排查](troubleshooting.md)。

