# 上手教程：从 `cratix init` 到可发布的 exe

这篇按**真实操作顺序**走一遍 ✅，每一步都附本机实测输出 ✅（数字只作量级参考 ✅ —— 你的机器会不同 ✅）。
想先看"它到底解决什么"，读 [README](../README.md) ✅；想知道"哪些不做"，读 [已知限制](limitations.md) ✅。

---

## 0. 环境体检

```bash
cratix doctor
```

```
  ✅ Python 3.12+  3.14.7
  ✅ Python 头文件  C:\Program Files\Python314\Include
  ✅ MSVC 生成工具  ...\VC\Auxiliary\Build\vcvars64.bat
  ✅ stub 源码  ...\src\cratix\stub
  ✅ stub 可编译  stub.exe 408064 字节
  ✅ 临时目录可写  C:\Users\<you>\AppData\Local\Temp
  ✅ site-packages  2 个根
  ✅ 项目配置 / 入口源码 / 入口属性 / 项目目录可写

[cratix] 体检通过：可以构建。
```

任何一条 ❌ 都会说明**下一步该装什么** ✅（MSVC / 头文件 / 目录权限 ✅）。

---

## 1. 生成脚手架

```bash
cratix init demo
cd demo
```

```
cratix.toml
app\__init__.py
app\app.py
README.md
```

`cratix.toml` 默认是 **`backend = "pyc"`** ✅（先保证能跑 ✅），`[compiler]` 里写着怎么切 AOT ✅：

```toml
[compiler]
backend = "pyc"      # 改 aot 就把项目模块编成原生扩展
probe = "on"         # 差分探针：源码版 vs AOT 版命名空间比对
# strict_aot = true  # CI 里建议开：任何回退都算失败
```

入口源码 `app/app.py` 里就是普通的 `def main()` ✅ —— **不需要改任何代码** ✅。

---

## 2. 先构建一次（pyc 后端）

```bash
cratix build
```

```
构建完成 ✅
  模块分类：aot 0 / pyc 2
  载荷条目：601
  产物：build\public\demo_0.1.0.exe  14.8 MB
  产物：build\public\demo_0.1.0      14.8 MB      # onedir 形态
  sha256：07593f3a77c6682a
  总耗时：3.34 s
```

默认 **两种形态一起出** ✅（`[build] targets = ["onefile", "onedir"]` ✅）。

---

## 3. 切到 AOT

改一行：

```toml
backend = "aot"
```

```bash
cratix build
```

```
[cratix] AOT 编译：1 个模块成功 / 1 个回退 .pyc
构建完成 ✅
  模块分类：aot 1 / pyc 1
  总耗时：9.11 s
[cratix] 模块：AOT 1 / 回退 1
[cratix] 函数：AOT 2 / 回退 0 = 1.000
```

第一次会慢一点（要编 C ✅），之后有缓存 ✅。**`app` 包本身回退成 pyc** 是正常的 ✅：
`app/__init__.py` 里没函数、也没什么可编的 ✅ —— 看**函数**口径才是关键 ✅（`= 1.000` ✅）。

---

## 4. 验证产物真的能跑

```bash
cratix verify --entry
```

```
[cratix] 验证：build\public\demo_0.1.0.exe
[cratix] 运行模式：应用真实入口（--entry）
  stdout: hello, world
[cratix] 产物运行：PASS（退出码 0）
```

`--zero-disk` 会额外复检"运行期不落盘" ✅：

```bash
cratix verify --zero-disk --entry
# [cratix] 零落盘复检：PASS
```

---

## 5. 看覆盖率 / 看回退原因

```bash
cratix explain
```

```
app  ✅ 0 个函数全部 AOT
app.app  ✅ 2 个函数全部 AOT

合计：AOT 2 / 回退 0 = 1.000
```

真实项目里总会有回退 ✅。`explain` 会把**设计性回退**（生成器 / async ✅）和真缺口分开数 ✅：

```
合计：AOT 1 / 回退 1 = 0.500
     其中生成器/async 1（设计如此：语义正确、无加速），其它 0
```

`--json` 给 CI 用 ✅（`functions_aot` / `functions_fallback` / `generator_fallbacks` / `other_fallbacks` / `top_reasons` ✅）。

---

## 6. 看依赖闭包

```bash
cratix deps --json
```

```json
{
  "modules": [
    {"module": "app", "file": "app/__init__.py"},
    {"module": "app.app", "file": "app/app.py"}
  ],
  "module_count": 2,
  "file_count": 2,
  "unresolved": [],
  "include_modules": []
}
```

`unresolved` 非空时说明有导入没法静态解析 ✅（动态 `__import__` ✅ / 运行期拼名字 ✅），
用 `include_modules` 或 `[payload] include_files` 补 ✅。

---

## 7. 体积：谁最占地方

```bash
cratix payload
```

```
[cratix] 载荷：build\public\demo_0.1.0.exe
  条目 602  压缩后 14.4 MB  解压后 35.3 MB  压缩率 40.8%
  按类别：原生依赖 37 条 9.9 MB / 代码 562 条 4.5 MB / 清单 3 条 25.5 KB
  最大的条目：native/python314.dll 2.2 MB / native/tcl90.dll 1.8 MB / ...
```

想瘦身就看 `[payload]` 的三个裁剪表 ✅（`exclude_modules` / `exclude_stdlib` / `exclude_packages` ✅），
或把 `ext_scope = "closure"` 打开 ✅（只带闭包里真正用到的扩展 DLL ✅）。

---

## 8. 缓存与可复现

```bash
cratix cache
```

```
[cratix] 共享缓存（跨工程复用；`cratix build --clean` 不清这些）：
  · 标准库   43.6 MB
  · 压缩    37.6 MB
  · stub   4.2 MB
  合计 85.4 MB
```

构建是**字节可复现**的 ✅（同一路径、同一输入 ✅，含**空缓存**= 新机器 ✅）：

```bash
cratix build --clean && sha256sum build/public/demo_0.1.0.exe
cratix build --clean && sha256sum build/public/demo_0.1.0.exe   # 同一个 sha256
```

> 旧的共享缓存如果是在**修复之前**填充的，可能还带旧字节 ✅ —— `cratix cache clear --name stdlib` 重建即可 ✅。

---

## 9. 发布前建议

```toml
[compiler]
backend = "aot"
probe = "strict"        # 命名空间差分不一致就失败
strict_aot = true       # 任何回退都算失败
strict_aot_allow = ["生成器", "async"]   # 确实有生成器时按需放行
```

然后：

```bash
cratix build --clean
cratix verify --zero-disk --entry
```

CI 里直接 `python scripts/check.py` 就是这个项目自己的门禁 ✅（见 [README](../README.md) 的"质量门"一节 ✅）。

**产物形态也是配置的一部分** ✅（这些值都会**编进 exe** ✅，事后无法从产物反推 ✅）：

```toml
[build]
console = false          # GUI 子系统（不弹控制台窗口）；true 则带控制台
icon = "app.ico"          # 资源管理器里的图标（缺省用 cratix 自带图标）
uac = "admin"             # asInvoker（默认）/ admin / highest —— 写进应用清单
```

想知道"手上这份产物是按什么配置打的" ✅：`cratix info`（配置）✅ + `cratix build --json` 的 `settings` ✅。

---

## 常见问题

| 现象 | 处理 |
| --- | --- |
| `strict_aot = true` 构建失败，报"生成器" | 加 `strict_aot_allow = ["生成器", "async"]`，或把生成器改成返回列表 |
| 产物启动报 `ModuleNotFoundError` | `cratix deps` 看 `unresolved`；动态导入用 `include_modules` / `include_files` 补 |
| 中文 / 带空格路径 | 支持（`中文 目录/我的 项目` 有 e2e 钉住） |
| traceback 里看不到 AOT 函数帧 | 已知限制，消息尾部有 `cratix AOT: 模块:函数` 提示 —— 见 [已知限制](limitations.md) |
| 想确认"到底快了多少" | `python tests/bench/bench_aot.py --repeat 3`（本项目自带语料） |

