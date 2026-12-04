# 环境变量参考

本页列出 crft **构建期**与**产物运行期**会读取的环境变量。
诊断类开关默认都**关闭**（零开销），只在排查问题时打开。

## 构建 / CLI

| 变量 | 取值 | 作用 |
| --- | --- | --- |
| `CRFT_CONFIG` | 路径 | 默认配置文件路径（等价于 `--config`） |
| `CRFT_JOBS` | `0`（自动）/ `1`（串行）/ `N` | 并发度；优先级 `--jobs` > `CRFT_JOBS` > `[build] jobs` |
| `CRFT_SITE_PACKAGES` | 路径（`;` 分隔） | 额外的 site-packages 根，用于第三方包收集 |
| `CRFT_PYTHON_HOME` | 路径 | 构建期解释器根（默认用当前 `sys.executable` 的安装目录） |
| `CRFT_FASTCALL` | `0` | **关掉** FASTCALL 调用约定（排查编译器问题时用） |
| `CRFT_VERIFY_TMP` | 路径 | `crft verify` 用的临时目录 |
| `CRFT_QT_CACHE` | 路径 | Qt 原生库的磁盘缓存根（B 形态产物用） |
| `CRFT_STDLIB_CACHE` | 路径 | 标准库编译产物的**跨工程共享缓存**根（默认 `%LOCALAPPDATA%\crft\stdlibcache`；键 = 解释器 + 优化级别 + 剪裁口径） |
| `CRFT_NO_SITE` | `1` | 跳过 CPython 的 `site` 导入（实验开关：省几毫秒启动，默认关闭；`CRFT_ALLOW_USER_SITE=1` 的场景不要开） |
| `CRFT_COMPRESS_CACHE` | 路径 | 载荷压缩结果（ZSTD/DEFLATE）的跨工程缓存根（默认 `%LOCALAPPDATA%\crft\compresscache`；键含内容哈希） |
| `CRFT_STUB_CACHE` | 路径 | stub 引导器编译产物的缓存根（默认 `%LOCALAPPDATA%\crft\stubcache`）。**变体键 = 控制台/图标 + 产品名 + 版本 + UAC 级别** —— 后三者要编进 exe 的版本资源与清单（#468/#469/#475），所以**同名同版本的工程之间**才复用同一份 stub；换工程/改版本会重编一次（约 7 s，之后命中缓存） |
| `CRFT_QT_DISK` | `0` | 关掉 Qt 走磁盘缓存（改为纯内存映射） |
| `CRFT_GENERATORS` | `0` | **关掉**生成器编译（默认**开**）。关掉后含 `yield` 的函数整函数回退，行为与第 40 轮之前一致 |
| `CRFT_ASYNC` | `0` | **关掉** async 编译（默认**开**）。关掉后 `async def` / `await` / `async with` / `async for` 全部按源码回退 |
| `CRFT_IR_VALIDATE` | `1` | **打开 IR 结构自检**：每个函数优化完之后跑一遍 `ir.validate()`，形状不对就让该函数回退（原因写进报告/`crft explain`）。默认关（零开销），门禁与排查时打开 |

## 产物运行期

| 变量 | 取值 | 作用 |
| --- | --- | --- |
| `CRFT_ENTRY` | `module:attr` | 覆盖载荷里的入口（验收/调试用） |
| `CRFT_CODE` | Python 片段 | 入口执行**前**跑一段脚本（定位崩溃点） |
| `CRFT_DEBUG` | `1` | stub 详细日志（每行带 `+N ms` 偏移） |
| `CRFT_LOG` | 路径 | 把 stub 日志写到文件 |
| `CRFT_STARTUP_TIMING` | `1` | 打印各阶段启动耗时（stub 段还需同时设 `CRFT_DEBUG=1`） |
| `CRFT_NO_FINDER` | `1` | 不装 AOT finder，模块全部回退 `.pyc` |
| `CRFT_ALLOW_USER_SITE` | `1` | 允许加载宿主机的用户 `site-packages`（默认隔离） |
| `CRFT_CHDIR_EXE_DIR` | `1` | 启动时把工作目录切到 exe 所在目录 |
| `CRFT_INTERP` | `disk` | B 形态：解释器由系统从磁盘缓存加载（默认 A 形态纯内存） |
| `CRFT_PYTHONHOME` | 路径 | 覆盖标准库根（默认 exe 所在目录） |
| `CRFT_CONSOLE` | `1` | 无控制台产物挂到父进程控制台（UTF-8 输出） |
| `CRFT_NO_ERRORBOX` | `1` | 启动失败时不弹窗，只落盘错误日志（自动化验收用） |

## 诊断开关（仅排查问题）

| 变量 | 取值 | 作用 |
| --- | --- | --- |
| `CRFT_VEH` | `0` | 不装向量化异常处理，进程按原始异常码退出 |
| `CRFT_TLSW` | `1` | 打开 TLS 改写诊断（清 TF 并放行） |
| `CRFT_NO_DUPHOOK` | `1` | 不拦截 `DuplicateHandle`（隔离 mmap 路径） |
| `CRFT_NOVFS` | `1` | 关掉 VFS 钩子（CRT 文件 IO 直通磁盘） |
| `CRFT_M0` | `1` | 跑内置扩展加载自检（`m0_ext`） |

## 内部变量（应用不该依赖）

| 变量 | 作用 |
| --- | --- |
| `CRFT_PAYLOAD` | stub 告诉引导层载荷 zip 的路径（onefile 是 exe 自身） |
| `CRFT_EXE_DIR` | exe 所在目录的绝对路径 |
| `CRFT_PYTHON_DLL` | stub 内部使用（解释器 DLL 路径） |

另有几个只是**编译期宏**、不能当环境变量用：`CRFT_REGION_BYTES`（映射区域字节）、
`CRFT_INFLIGHT_MAX`（在飞的加密/解压块上限）、`CRFT_TLS_MAX_MODULES`（TLS 槽模块数上限）。