# 现状快照（这一版能做什么、不能做什么）

> 这份文档给"第一次接手 / 隔了几个月回来"的人看：**一句话结论 → 能力与证据 → 已知边界 → 下一步 → 怎么验证**。
> 数字都是门禁实测，命令在每节末尾。

## 一句话

**自研 Python 打包工具**：把 Python 工程**编译成原生 `.pyd`**（自己写的 AOT 编译器，走 CPython C-API），
再打进**单文件 exe / 目录**；产物**零落盘**（模块从内存加载）、**字节可复现**（同代码两次构建 sha256 一致）。

## 能力矩阵（每条都有可跑的证据）

| 能力 | 状态 | 证据 |
| --- | --- | --- |
| 单文件 / 目录产物 | ✅ | `cratix build`（`examples/hello`），门禁每轮跑「产物冒烟 + 真实入口」 |
| AOT 编译（函数级） | ✅ 标准库 **15011 / 97.1%**、pip **4218 / 93.3%** | `python scripts/check_coverage.py` |
| 崩溃 | ✅ **0**（标准库 642 模块 + pip 404 模块） | 同上 |
| 字节可复现 | ✅ | `tests/e2e/test_reproducible_build.py` |
| 零落盘运行 | ✅ | `cratix verify`（零落盘复检） |
| 严格 AOT（CI 用） | ✅ 失败会**列出函数与原因** | `cratix build --strict-aot` |
| 资源嵌入 | ✅ 图标 / 版本资源 / DPI 感知清单 / `[build] uac` 提权级别 | `tests/e2e/test_version_resource.py`、`test_manifest.py`、`test_manifest_xml.py` |
| 测试规模 | ✅ **434 项 / 179 个模块**，并行 4 路约 **17 分钟** | `python scripts/check.py`（`CRATIX_TEST_JOBS=1` 可强制串行） |
| 性能 | ✅ 几何平均 **1.48×**（加权 1.35×） | `python tests/bench/bench_aot.py --repeat 5` |
| 差分探针（AOT vs 源码） | ✅ 4 个真实包 **0 差异 / 0 失败** | `python scripts/check.py --full` |
| 性能 | ✅ 几何平均 **1.50×**（加权 1.35×） | `python tests/bench/bench_aot.py --repeat 5` |
| 资源嵌入（图标 / 版本 / 清单 / UAC） | ✅ VS_VERSIONINFO + DPI 感知清单 + `[build] uac` | `tests/e2e/test_version_resource.py`、`test_manifest.py` |
| 环境体检 | ✅ 逐条判定 + 具体路径 | `cratix doctor` |
| 机器可读输出 | ✅ 8 个命令的 `--json` 契约 | `docs/report-json.md` |

## 已知边界（都是**有意**的取舍）

| 边界 | 说明 |
| --- | --- |
| 生成器 / `async` 走源码回退 | 语义正确、无加速；占剩余回退的约 87%。见 [已知限制](limitations.md) |
| AOT 帧不进 traceback | 异常每离开一个编译函数补一条 `cratix AOT: 模块:函数` 备注，从内到外就是调用链 |
| 重名 def + 模块级装饰器 | 整模块回退（#461，语义正确）；9 个模块受影响 |
| 长路径 > 260 | 构建期**提前报错**（`link.exe` 不支持 `\\?\`） |
| Linux / macOS | 交叉编译未实现（扩展模块能编、引导器没有） |
| `vars(obj)` / `__dict__` | AOT 类的实例属性住 C 结构槽位，只显示动态加的属性 |

## 下一步（按价值排序）

1. **生成器 / async 的状态机**：能一次拿掉 87% 的回退（数轮量级的工作，ROADMAP #203 有拆解）；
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

