# hello —— 最小示例

演示 cratix 的最小可用形态：一个入口函数 + 一次 `print`。

## 构建

```powershell
$env:PYTHONPATH = "../..\src"
python -m cratix build --config cratix.toml               # 默认 pyc 后端
python -m cratix build --config cratix.toml --backend aot --strict-aot   # 自研编译器 + 严格模式
```

产物在 `build/public/hello_0.1.0.exe`（另有 onedir 目录形态）。

## 自检

```powershell
python -m cratix verify --config cratix.toml --zero-disk     # 零落盘
python -m cratix verify --config cratix.toml --no-console    # 无标准句柄启动
python -m cratix verify --config cratix.toml --entry         # 跑**应用真实入口**（默认只跑内置冒烟入口）
python -m cratix explain                                     # 每个函数是否 AOT、为什么回退
```

## 说明

- 连跑两次构建，产物 `sha256` 应当**完全一致**（字节可复现）；
- 严格模式（`--strict-aot`）下只要还有函数回退就构建失败 —— 这是 CI 里守住「没有静默回退」的方式；
  项目里若有已知可接受的回退（比如生成器），用 `--strict-aot-allow 生成器` 放行。
