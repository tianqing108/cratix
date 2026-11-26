# notes 示例

一个**命令行笔记**示例 —— 刻意用上 cratix 支持的多种特性，用来**端到端**检验工具链（不只是 hello world）。

## 用法

```powershell
cd examples/notes
python -m cratix build --config cratix.toml --backend aot --strict-aot
.\build\public\notes_0.2.0.exe --store demo.json add "写文档" --category work
.\build\public\notes_0.2.0.exe --store demo.json add "买牛奶"
.\build\public\notes_0.2.0.exe --store demo.json done 0
.\build\public\notes_0.2.0.exe --store demo.json list
.\build\public\notes_0.2.0.exe --store demo.json stats
```

## 用到的特性

- 类 + 属性槽位（`Note` / `Store` / `Options`）
- **继承内置异常**（`NoteError(Exception)`）+ `super().__init__`
- `@classmethod` 装饰方法
- f-string / 生成器表达式 / 列表推导
- `dict.get` / `str.join` / `sorted`
- JSON 读写 / 文件系统

## 它抓到的真实缺口（已修）

写这个示例的价值就在这里 —— 它一上来就踩中两个真实缺陷：

1. **同一个函数里两次「带关键字的方法调用」** → 生成的 C 里 `cratix_kn` 重复声明（C2374）—— 已修；
2. **打包后的 exe 收不到命令行参数**（stub 的 `main` 没接 argv）—— 已修（#127）。

## 已知限制

- 差分探针会忽略 `cratix_*` / `_cratix_*` 前缀的内部名字（见 `scripts/probe_package.py`）；
- 写文件用 `open()` 而不是 `Path.write_text(...)` —— 后者在冻结 exe 的「方法里嵌套调用」形态下曾崩过（#131），
  为稳妥起见这里保持 `open()`。

## 端到端实测（打包后的 exe）

```
已添加 ✅（共 1 条）
已添加 ✅（共 2 条）
已标记完成 ✅
[ ] 买牛奶 (life)
总 2 ✅ / 完成 1 ✅ / life=1 work=1
```

## 自检

```powershell
python -m cratix explain                    # 这个示例应当是 100% AOT（实测 16/16）
python -m cratix verify --config cratix.toml --entry
```
