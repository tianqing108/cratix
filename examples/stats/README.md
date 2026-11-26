# stats —— 更接近真实 CLI 的示例

读取若干 JSON 文件（数组或单个数字数组），算每个文件的合计/均值，支持人读与 `--json` 两种输出。

## 它覆盖了什么

枚举（`enum.Enum`）、类与实例属性、`try/except/finally`、`argparse`、`json`、`pathlib`、f-string 与 `%` 格式化 ——
也就是 cratix 这些年支持的主要语法面。

## 构建

```powershell
$env:PYTHONPATH = "../..\src"
python -m cratix build --config cratix.toml --backend aot --strict-aot
```

## 运行

```powershell
.\build\public\stats_0.1.0.exe samples\a.json samples\b.json
.\build\public\stats_0.1.0.exe samples\a.json --json
```

> **相对路径直接可用**：打包产物默认保留调用者的工作目录。
> 如果你需要「锚定到 exe 旁边」（GUI 读自身资源常见），设 `CRATIX_CHDIR_EXE_DIR=1`。

## 自检

```powershell
python -m cratix explain                       # 这个示例应当是 100% AOT（0 回退）
python -m cratix verify --config cratix.toml --entry
```
