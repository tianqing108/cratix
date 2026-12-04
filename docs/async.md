# async：实现进度与计划

当前状态：**"没有 `await` 的 `async def`"（模块级 + 类方法）已经编译并默认打开**；
带 `await` 的仍按源码回退。`CRFT_ASYNC=0` 可关。

| 指标 | 数字 |
| --- | --- |
| 标准库 AOT | **15134**（其中 +46 来自本轮） |
| 崩溃 | 0 |
| asyncio 互操作 | ✅ `iscoroutine` / `isawaitable` / `run` / `await` / `gather` / `ensure_future` |

## 0. 关键认识：协程 == 一次性生成器

协程协议与生成器完全同构：

| 协议点 | 生成器 | 协程 |
| --- | --- | --- |
| 恢复 | `next(g)` | `coro.send(None)` |
| 结束 | `StopIteration` | `StopIteration(result)` ← **这就是 `return x`** |
| 清理 | `close()` | `close()` |
| 注入异常 | `throw()` | `throw()` |

所以 `async def`（没有 `await`）可以直接复用生成器状态机：`return x` 已经是 `StopIteration(x)`。

## 1. 已经做了什么（第 50 轮）

- `subset.async_enabled()`：`CRFT_ASYNC=1` 才打开；
- driver：模块级 `async def` 在"没有 `await`/`async for`/`async with`/`yield`"时走**函数编译**路线，
  其余仍按源码回退（语义正确）；
- `builder`：`async def` 与普通 `def` 产出**同一个 IR 形状**（是不是协程由 `gen.is_async` 决定）；
- codegen：`is_async` 时加 `Py_am_await` 槽位与 `__await__` 方法。

> **坑**：`await x` 查的是 `tp_as_async->am_await`，**不是** `tp_methods` 里的 `__await__` ——
> 只加方法会得到 `TypeError: object can't be awaited`（实测）。

实测：`asyncio.run(mod.main(5))`、`coro.send(None)` → `StopIteration.value`、以及在解释器协程里
`await mod.main(4)` 都正确。

## 2. 为什么覆盖率还没涨

全量扫描（642 个标准库模块）里 async 回退的构成：

| 类别 | 数量 |
| --- | --- |
| `async def` **带 `await`** | 105 |
| `async def` **没有 `await`** | 46 |

而这 46 个里**绝大多数是类方法**（例如 `_collections_abc._coro`），本轮只支持**模块级** `async def`
—— 所以覆盖率没变。下一步必须是"协程**方法**"（要走类方法那套绑定/描述符机制）。

## 3. 后续计划

| 步 | 内容 | 关键点 |
| --- | --- | --- |
| 1 ✅ | 模块级 `async def`（无 `await`） | 复用生成器状态机 + `Py_am_await` |
| 2 ✅ | 协程**方法**（无 `await`）：方法工厂就是普通 `METH_VARARGS` 方法（`self` = 第一个位置参数） | 第 51 轮，默认打开 |
| 3 ✅ | `await x`（整句位置）：用 `PyIter_Send` 驱动 `x.__await__()`，`sendval` 把值喂回子迭代器 | 第 52 轮，+89 |
| 4a ✅ | `async for`：`__aiter__()` + 循环里 `await __anext__()`（两层循环） | 第 53 轮 |
| 4b ✅ | `async with`：**绕开"分派里挂起"** —— 在 AST 上降级成"异常先记下来，退出在正常路径 await"（第 57 轮） |
形状限制：循环体里不能有 `return`/`break`/`continue`，多管理器暂不支持 |
| 4c ✅ | **async 生成器**（`async def` + `yield`）：`__aiter__`/`__anext__`/`athrow`/`aclose`（第 58 轮） |
`__anext__` 返回自己（迭代器 + `am_await`），靠 `anext` 标志区分结束异常 |
| 5 ✅ | 默认打开 `CRFT_ASYNC`（第 51 轮） | 先测量再翻，跟生成器一样的纪律 |
| 6 ✅ | **表达式里的 `await`**：AST 上把 `await` 提升成"整句 await"（第 55 轮） | 短路/条件表达式与 `while` 条件仍拒绝 |

## 4. 明确不做

- 事件循环内部（`base_events` 的 selector 循环）—— 那是真实的 `await` 密集代码，等第 3 步完成再评估；
- ~~`async` 生成器~~：第 58 轮已支持（`asend` 等价于 `anext`，因为 `yield` 只作语句用）。
