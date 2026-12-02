# 环境变量参考

本页列出 cratix **构建期**与**产物运行期**会读取的环境变量。
诊断类开关默认都**关闭**（零开销），只在排查问题时打开。

## 构建 / CLI

| 变量 | 取值 | 作用 |
| --- | --- | --- |
| `CRATIX_CONFIG` | 路径 | 默认配置文件路径（等价于 `--config`） |
| `CRATIX_JOBS` | `0`（自动）/ `1`（串行）/ `N` | 并发度；优先级 `--jobs` > `CRATIX_JOBS` > `[build] jobs` |
| `CRATIX_SITE_PACKAGES` | 路径（`;` 分隔） | 额外的 site-packages 根，用于第三方包收集 |
| `CRATIX_PYTHON_HOME` | 路径 | 构建期解释器根（默认用当前 `sys.executable` 的安装目录） |
| `CRATIX_FASTCALL` | `0` | **关掉** FASTCALL 调用约定（排查编译器问题时用） |
| `CRATIX_VERIFY_TMP` | 路径 | `cratix verify` 用的临时目录 |
| `CRATIX_QT_CACHE` | 路径 | Qt 原生库的磁盘缓存根（B 形态产物用） |
| `CRATIX_STDLIB_CACHE` | 路径 | 标准库编译产物的**跨工程共享缓存**根（默认 `%LOCALAPPDATA%\cratix\stdlibcache`；键 = 解释器 + 优化级别 + 剪裁口径） |
| `CRATIX_NO_SITE` | `1` | 跳过 CPython 的 `site` 导入（实验开关：省几毫秒启动，默认关闭；`CRATIX_ALLOW_USER_SITE=1` 的场景不要开） |
| `CRATIX_COMPRESS_CACHE` | 路径 | 载荷压缩结果（ZSTD/DEFLATE）的跨工程缓存根（默认 `%LOCALAPPDATA%\cratix\compresscache`；键含内容哈希） |
| `CRATIX_STUB_CACHE` | 路径 | stub 引导器编译产物的缓存根（默认 `%LOCALAPPDATA%\cratix\stubcache`）。**变体键 = 控制台/图标 + 产品名 + 版本 + UAC 级别** —— 后三者要编进 exe 的版本资源与清单（#468/#469/#475），所以**同名同版本的工程之间**才复用同一份 stub；换工程/改版本会重编一次（约 7 s，之后命中缓存） |
| `CRATIX_QT_DISK` | `0` | 关掉 Qt 走磁盘缓存（改为纯内存映射） |

## 产物运行期

| 变量 | 取值 | 作用 |
| --- | --- | --- |
| `CRATIX_ENTRY` | `module:attr` | 覆盖载荷里的入口（验收/调试用） |
| `CRATIX_CODE` | Python 片段 | 入口执行**前**跑一段脚本（定位崩溃点） |
| `CRATIX_DEBUG` | `1` | stub 详细日志（每行带 `+N ms` 偏移） |
| `CRATIX_LOG` | 路径 | 把 stub 日志写到文件 |
| `CRATIX_STARTUP_TIMING` | `1` | 打印各阶段启动耗时（stub 段还需同时设 `CRATIX_DEBUG=1`） |
| `CRATIX_NO_FINDER` | `1` | 不装 AOT finder，模块全部回退 `.pyc` |
| `CRATIX_ALLOW_USER_SITE` | `1` | 允许加载宿主机的用户 `site-packages`（默认隔离） |
| `CRATIX_CHDIR_EXE_DIR` | `1` | 启动时把工作目录切到 exe 所在目录 |
| `CRATIX_INTERP` | `disk` | B 形态：解释器由系统从磁盘缓存加载（默认 A 形态纯内存） |
| `CRATIX_PYTHONHOME` | 路径 | 覆盖标准库根（默认 exe 所在目录） |
| `CRATIX_CONSOLE` | `1` | 无控制台产物挂到父进程控制台（UTF-8 输出） |
| `CRATIX_NO_ERRORBOX` | `1` | 启动失败时不弹窗，只落盘错误日志（自动化验收用） |

## 诊断开关（仅排查问题）

| 变量 | 取值 | 作用 |
| --- | --- | --- |
| `CRATIX_VEH` | `0` | 不装向量化异常处理，进程按原始异常码退出 |
| `CRATIX_TLSW` | `1` | 打开 TLS 改写诊断（清 TF 并放行） |
| `CRATIX_NO_DUPHOOK` | `1` | 不拦截 `DuplicateHandle`（隔离 mmap 路径） |
| `CRATIX_NOVFS` | `1` | 关掉 VFS 钩子（CRT 文件 IO 直通磁盘） |
| `CRATIX_M0` | `1` | 跑内置扩展加载自检（`m0_ext`） |

## 内部变量（应用不该依赖）

| 变量 | 作用 |
| --- | --- |
| `CRATIX_PAYLOAD` | stub 告诉引导层载荷 zip 的路径（onefile 是 exe 自身） |
| `CRATIX_EXE_DIR` | exe 所在目录的绝对路径 |
| `CRATIX_PYTHON_DLL` | stub 内部使用（解释器 DLL 路径） |

另有几个只是**编译期宏**、不能当环境变量用：`CRATIX_REGION_BYTES`（映射区域字节）、
`CRATIX_INFLIGHT_MAX`（在飞的加密/解压块上限）、`CRATIX_TLS_MAX_MODULES`（TLS 槽模块数上限）。