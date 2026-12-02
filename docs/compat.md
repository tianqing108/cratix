# cratix 真实包兼容矩阵 ✅

> 这份表是**实测**结果 ✅ —— 每个包都跑过「AOT 打包 → 运行产物 → 检查输出」✅。
> 自动化的部分是 `tests/e2e/` 下的 e2e ✅；跑法见 README「测试」一节 ✅。

## 第三方包 ✅

| 包 | 类型 | 覆盖点 | 结果 | 对应测试 |
| --- | --- | --- | --- | --- |
| `packaging` | 纯 Python | 版本解析 ✅ / 约束判断 ✅ | `in_spec=True` ✅ | `test_real_packages.py` ✅ |
| `pygments` | 纯 Python（大包 ✅） | 词法/格式化 ✅ / 深导入图 ✅ | `highlighted=True` ✅ | 同上 ✅ |
| `pypdf` | 纯 Python | 写 PDF ✅ / 读回 ✅ | `pdf_pages=1` ✅ | 同上 ✅ |
| `python-docx` | 纯 Python + **原生 lxml** ✅ | 写 docx ✅ / 读回 ✅ | `docx_text=hello cratix` ✅ | 同上 ✅ |
| `Pillow` | **原生扩展** ✅（`_imaging` + DLL ✅） | 建图 ✅ / 存 PNG ✅ / 读回 ✅ | `size=(4, 3)` / `pixel=(0, 255, 0)` ✅ | 同上 ✅ |
| `PyMySQL` | 纯 Python | 转义 ✅ / 字符集表 ✅ | `charset=utf8mb4` ✅ | 同上 ✅ |
| `openpyxl` | 纯 Python | 读写 xlsx ✅ / 用户 site ✅ | 既有 e2e ✅ | `test_user_site_package.py` ✅ |

## 标准库 ✅（本机 CPython 3.14 ✅，全量扫描 ✅）

| 指标 | 数值 |
| --- | --- |
| 扫描模块 | 642 ✅ |
| 编译成功 | **640** ✅（模块级回退 2 ✅） |
| 函数 AOT | **15027** ✅ |
| 函数回退 | **439** ✅（生成器 / async 为主 ✅） |
| AOT 比例 | **0.972** ✅ |
| 崩溃 | **0** ✅ |

## 第三方包体检 ✅（pip ✅，同一套编译器 ✅ 无特调 ✅）

| 指标 | 数值 |
| --- | --- |
| 模块 | 404 ✅ |
| 编译成功 | **396** ✅（模块级回退 8 ✅） |
| 函数 AOT | **4220** ✅ / 回退 299 ✅ |
| 崩溃 | **0** ✅ |

## 已知限制 ✅

- **生成器 / `async`** ✅：走源码回退 ✅（语义正确 ✅、无 AOT 加速 ✅）；
- **AOT 帧不进 traceback** ✅（#205 ✅）；异常每离开一个编译函数就补一条 `cratix AOT: 模块:函数` 备注 ✅（从内到外 ✅，调用链可见 ✅）；
- **Linux / macOS 引导器** ⬜：需要目标机器验证 ✅（M6 ✅）。

