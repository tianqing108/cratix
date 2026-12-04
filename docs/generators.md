# 生成器 / async：实现计划与当前进度

这份文档记录**生成器支持**的落地计划。当前状态：**只打通了管道，状态机未实现**（默认关闭，
`CRFT_GENERATORS=1` 才让 `yield` 进 IR）。

## 0. 为什么需要状态机（而不是别的办法）

生成器表达式已经用"**合成 Python 源码 + 模块 init 里 `PyRun_String`**"实现（见 `codegen.emit_genexp`）。
这条捷径对**生成器函数**没有收益：那仍然是一段 Python 字节码，和现在的整函数回退一样快慢。
要真正变快，只能把函数体编译成 **C 状态机**（这也是 CPython 自己做的事）。

## 1. 关键设计：把局部变量搬进结构体

发射器到处用 `local_var(name)` 取"变量在 C 里的名字"。如果让生成器的 `local_var()` 返回
`((crft_gen_v_NAME *)self)->sN`，那么**已有的所有读写逻辑都不用改** —— 局部变量天然跨 `yield` 存活。

```c
typedef struct {
    PyObject_HEAD
    int state;              /* 恢复点：0 = 开头，N = 第 N 个 yield 之后 */
    PyObject *s0, *s1, ...; /* 每个局部变量一个槽位（含 for 循环的迭代器） */
} crft_gen_v_NAME;
```

`yield` 的发射（与 CPython 的字节码等价）：

```c
    self->state = 7;            /* 下一次恢复从这里继续 */
    PyObject *crft_yv = <值>;    /* 求值（None 表示 yield 后面没写值） */
    return crft_yv;             /* 直接返回给调用方 -> 被 next() 拿到 */
  crft_resume_7: ;              /* 恢复点：state == 7 时跳到这里 */
```

函数入口是一个 `switch (self->state)`：

```c
static PyObject *crft_gen_NAME_resume(crft_gen_v_NAME *self) {
    switch (self->state) {
    case 0: break;
    case 7: goto crft_resume_7;
    ...
    }
    /* 正常语句流 */
}
```

## 2. 分步计划（每步都能独立验证）

| 步 | 内容 | 验收 |
| --- | --- | --- |
| ✅ 1 | `yield` 进 IR（`ir` 节点 / `builder` 构造 / `subset` 开关 / codegen 诚实回退） | 默认构建**逐字节不变**（C 体积指纹一致） |
| 2 | 生成器类型的骨架：`tp_iternext` / `tp_iter` / GC / `state` 字段；`local_var` 重定向 | `def g(): yield 1` 能 `list()` 出来，`next()` 抛 `StopIteration` |
| ✅ 3a | **参数 / 局部变量 / `while` 里的 `yield`**：`local_var` / `int_iv` / `int_ib` / `new_helper` 都改走结构体槽位 | 与解释器逐项一致（第 42 轮） |
| ✅ 3b | `for` 循环里的 `yield`：**生成器里禁用循环快路径**（`range`/`enumerate`/`dict.items` 会复制循环体或用 C 的 `for`），统一走 `while (1)` + `PyIter_Next` | 9 组形状与解释器 0 mismatch（第 43 轮） |
| ✅ 4 | `if` / `while` / `break` / `continue` 跨越 `yield` | `tests/test_differential_fuzz_generators.py`：6 模块 × 3 生成器 × 4 输入 × 4 类检查全绿（第 54 轮） |
| ✅ 5a | `try`/`with` **不跨** `yield` 的部分：resume 的 `crft_error:` 接 `emit_try_handlers()` 分派 | `for` 体里的 `try/except ZeroDivisionError`、`while` 体里的 `with` 与解释器一致（第 44 轮） |
| ✅ 5b | `close()` / `throw()` / `send()` 协议方法：子集里没人能捕获挂起点异常，语义退化成"结束 + 清槽位"，与 CPython 一致 | 3 项测试：close 幂等 / throw 三种形式 / send 三种情况（第 45 轮） |
| ✅ 5c | **跨 `yield` 的 `try/finally` / `try/except` / `with`**：try/with 帧栈搬进结构体（memcpy 保存/恢复），`close()`/`throw()` 在挂起点注入异常 | 三种场景 × 三个形状与解释器一致（第 46 轮） |
| 6 | 打开默认开关（去掉 `CRFT_GENERATORS`），更新覆盖率与文档 | stdlib 192 个"生成器"回退能救回多少 → 记为覆盖率提升 |

## 3. 明确不做（保持回退，语义正确）

- `yield from`（9 个函数）：要 `send`/`throw` 的委托协议；
- `async def` / `await`（163 个函数）：需要事件循环语义，与生成器状态机不是一回事；
- 跨 `yield` 的 `try/finally`、`with`：需要 `throw`/`close` 的正确传播，先不做，避免把"能跑"变成"偶尔错"。

## 4. 现状（第 47 轮：**默认打开**）

| 能力 | 状态 |
| --- | --- |
| 参数 / 局部变量（含整数不装箱 tag）跨 `yield` | ✅ |
| `while` / `for` / `if` / `break` / `continue` / 嵌套循环 | ✅ |
| 跨 `yield` 的 `try/except`、`try/finally`、`with` | ✅ 帧栈搬进结构体 + 挂起点注入 |
| `close()` / `throw()` / `send()` | ✅ |
| `yield from`（委托 + close 时关掉被委托对象） | ✅ 第 48 轮 |
| `return x`（`StopIteration.value`，且先跑 `finally`） | ✅ 第 49 轮 |
| 嵌套 def | ⬜ 诚实回退 |
| `async def`（无 `await`，模块级，`CRFT_ASYNC=1`） | ✅ 第 50 轮（见 [async 计划](async.md)） |

**覆盖率**（全量扫描）：标准库 AOT **15065 / 回退 401**、pip **4281 / 238**，崩溃 0；
20 模块基线 **1454 / 22**。默认值可用 `CRFT_GENERATORS=0` 关掉。

## 5. 安全边界

- 默认（`CRFT_GENERATORS` 未设）：含 `yield` 的函数**整函数回退**，原因写 `生成器（yield）`；
- 打开开关：`yield` 会进 IR，codegen 明确回退，原因写 `生成器（yield，状态机尚未实现）`；
- 两种情况**都不会产出半个生成器** —— 这条有测试钉住。
