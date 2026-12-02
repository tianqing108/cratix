# 常见问题排查（症状 → 根因 → 处理）

这份清单里的每一条都来自**实测踩过的坑**（不是想象中的问题）。按症状查。

## 1. 打包成功，运行时报 `ModuleNotFoundError`

**根因**：依赖靠**静态 import** 收集；`importlib.import_module("x")`、插件式加载、`__import__` 这类**动态导入**看不见。

**处理**：把那些顶层包点名收进来。

```toml
[payload]
include_modules = ["yaml", "myapp.plugins"]
```

**怎么确认**：构建时若某个静态 import 的第三方包找不到，会打
`[cratix] 警告：这些静态 import 的第三方模块没找到（构建继续；运行到才会报错）`，按提示装包或点名。

## 2. 数据文件 / 配置 / 模板没进产物

**根因**：只有 `.py` 和原生二进制会被自动收；其它文件要在 `[payload] include_files` 里显式声明，
而且路径是**相对项目根**，`*.json` **只匹配当前目录**。

```toml
[payload]
include_files = ["templates/**/*.html", "config/*.json"]
```

**怎么确认**：模式一条都没匹配到时构建会警告：
`[cratix] 警告：这些 include_files 模式没有匹配到文件：...`。

## 3. `--strict-aot` 在 CI 里失败，但看不出该改哪儿

**现在**会直接列出回退的函数与原因（白名单放行的不列）：

```
[cratix] AOT 编译：1 个模块成功 / 1 个回退 .pyc
  ⬜ yourapp.core.gen：生成器（yield）
[cratix] 严格 AOT 失败：1 个函数回退
```

**处理**：要么改代码（别用生成器 / `async`），要么按原因白名单放行：

```bash
cratix build --strict-aot --strict-aot-allow 生成器
```

想看全量：`cratix explain --only fallback`（或 `--json` 给 CI 用）。

## 4. `严格 AOT 失败` 里出现一个空包名，提示「没有可 AOT 化的函数」

那是**空 `__init__.py`** 的噪声 —— 已经在 #466 里从失败列表过滤掉了。
如果你的版本还有这行，升级即可。

## 5. 构建直接中止：产物路径超过 Windows MAX_PATH

**根因**：`link.exe` 不支持 `\\?\` 长路径，超过 260 字符的产物造不出来。

**行为**：构建会**立刻**停（0.4 s 级，不会白跑一遍编译），并给出产物路径 + 两条建议。

**处理**：改短输出目录（`[build] out` 或 `--target` 的输出位置）。

## 6. GUI 程序一启动就闪一个黑框（或反过来没控制台看不到日志）

```toml
[build]
console = true    # 调试期打开
console = false   # 发布期关掉（GUI 子系统）
```

命令行覆盖：`cratix build --console` / `--no-console`。

## 6b. 想改 exe 的"文件版本 / 产品名称" ✅

改 `[project] name / version` ✅ —— 它们会写进产物的 **VS_VERSIONINFO** ✅（#468 ✅），资源管理器"属性 -> 详细信息"里能看到 ✅；改了版本会触发 stub 重编 ✅（版本进缓存指纹 ✅）。

## 6c. GUI 在高 DPI 屏上发糊 / 长路径运行时失败 ✅

产物默认嵌入**应用清单** ✅：DPI 感知（per-monitor v2 ✅）+ `longPathAware` ✅ + `asInvoker` ✅（#469 ✅）。如果你在自己的 exe 里又嵌了别的清单 ✅，后链接的那份会覆盖 ✅ —— 以你的为准 ✅。

## 6d. 产物需要管理员权限 ✅

```toml
[build]
uac = "admin"   # asInvoker（默认）/ admin / highest
```

它写进应用清单的 `requestedExecutionLevel` ✅，启动时由 Windows 弹 UAC ✅（#475）✅。

## 7. 换了图标但 exe 没变化

**根因**：图标和 stub 一起编（共享缓存按图标内容做键）。改了 `.ico` 会**触发 stub 重建**；
如果只是替换了同名文件但内容**完全相同**，不会重建 —— 那是正确行为。

**处理**：确认 `.ico` 真的有变化（字节级），或 `cratix build --clean`。

## 8. 改了代码但跑出来的还是旧行为

**先看缓存**：

```bash
cratix cache                 # 标准库 / 压缩 / stub 三处缓存体积
cratix build --clean         # 清掉 build/cratix 再构建（产物目录不动）
```

**注意**：AOT 编译按**源码内容**做键，内容没变就命中缓存 —— 时间戳变了不影响。
如果你怀疑缓存坏了，`cratix cache clear` 之后重建。

## 9. 运行时异常里看到 `cratix AOT: 模块:函数`，但没有 traceback 帧

**这是设计**：AOT 函数没有 Python 帧（见 [已知限制](limitations.md)）。
异常**每离开一个编译函数**就补一条备注，从内到外就是调用链：

```
ZeroDivisionError: division by zero
cratix AOT: yourapp.core:boom
cratix AOT: yourapp.core:outer
```

**注意**：即使调用方随后 `try/except` 吃掉，备注也在异常上了（那是「离开那一帧」时加的）。

## 10. 产物太大 / 冷启动慢

**看体积从哪来**：

```bash
cratix payload               # 哪个条目最占地方
```

**常见省法**：

- `--ext-scope closure`（`[payload] ext_scope = "closure"`）：只收闭包里用到的标准库扩展（Tcl/Tk、OpenSSL、SQLite 常常全省掉）；
- `--stdlib-scope closure`：只收静态 import 能走到的标准库模块（动态导入要配合 `include_modules`）；
- 构建末尾会提示「载荷里带了 X 但项目闭包里没用到，加 --ext-scope closure 可省」。

## 11. `cratix doctor` 有红项

```bash
cratix doctor
```

逐条判定能不能构建（Python 版本与头文件、MSVC 生成工具、stub 能否编译、临时目录可写、site-packages 根数），并列出三处共享缓存的体积。
每行都带着**它查到的实际路径/版本**（实测形如 `MSVC 生成工具 C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat`），通常是要装 VS Build Tools（勾「使用 C++ 的桌面开发」）或修 `CRATIX_SITE_PACKAGES`。

## 11b. 构建报「找不到 rc.exe」 ✅

`rc.exe` 是 Windows SDK 的 **Resource Compiler** ✅ —— 产物要嵌清单与版本资源就得用它 ✅。装 Visual Studio Build Tools 时勾上 **Windows 10/11 SDK** 即可；装好后 `cratix doctor` 会显示它的具体路径 ✅。

## 12. 想看 AOT 到底覆盖了多少

```bash
cratix explain                     # 逐模块：多少函数 AOT / 多少回退
cratix explain --only fallback     # 只列回退函数 + 原因
cratix explain --top 20 --json     # 回退原因 top20，机器可读
```

**口径**：生成器 / `async` 走源码回退（语义正确、无加速），它们占剩余回退的大头 —— 这是设计选择，不是 bug。

