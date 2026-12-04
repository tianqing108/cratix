# 变更记录

格式：每个版本记录「新增 / 变更 / 修复 / 已知限制」。

## 0.1.0（未发布）

首个可用版本：**自研 AOT 编译器 + 单文件/目录发行版打包**。

### 变更
- **完整门禁的三个真回归全部修完（第 60 轮）**：
  - `@contextmanager` + 生成器：带**模块级装饰器**的生成器/协程现在**回退成源码**（装饰器按源码位置就套好了）；
    "把装饰器安装搬到源码位置"记进后续项。
  - 控制流里的生成器（`if cond: def gen(): yield`）：一律登记回退 site（工厂在 `crft_methods`、
    mdef 却从 `crft_helper_ns` 查 -> `module def missing`）。
  - `tests.test_decorator_order`：子进程把 `reason` 用 `ensure_ascii=False` 打回父进程，
    中文经控制台编码变乱码 -> 改成默认（纯 ASCII JSON）。
  - 另外三个过时样例换成"仍然会回退"的形状：`test_strict_aot`（装饰过的生成器）、
    `test_strict_aot_message`（同上）、`test_compile_only` / `test_strict_allow` / `test_fallback`（前一轮已改）。
  - `test_fast_gate` 的串行上限从 180 s 提到 480 s（快档现在含生成器/协程/async 生成器的真实编译）。
  - 进度：并行跑 183 个模块，失败数 **3 -> 2 -> 1 -> 0**（每一步都定位到具体用例）。
- **修掉完整门禁的两个真回归 + 三个过时断言（第 59 轮延续）**：
  - **`@contextmanager` 场景**：生成器默认打开后，带模块级装饰器的生成器会先被编译（裸工厂进模块字典），
    而**装饰器是在模块体之后统一安装的** —— 模块体里 `with cm() as x:` 立刻用它时还是裸生成器
    -> `AttributeError: no __enter__`。修法（本轮）：**带模块级装饰器的生成器/协程回退成源码**
    （源码 exec 在源码位置就把装饰器套好了），并在 CHANGELOG 里记下"装饰器按源码位置安装"是后续项。
  - **控制流里的生成器**（`if cond: def gen(): yield`）：它们的工厂住在 `crft_methods` 而不是 `crft_helper_ns`，
    而 `mdef` 安装是从 helper ns 查名字 -> `NameError: crft: module def missing`（实测）。
    修法：控制流里的生成器/协程一律登记回退 site（语句位置 exec 源码），与 async def 同一条路。
  - **三个过时断言**改成仍然不支持的形状：`test_compile_only` 用"函数里嵌套 async def"、
    `test_strict_allow` 用"装饰过的生成器 + `async with` 里带 `return` 的方法"、
    `test_fallback` 期望 `nested_async` 回退（生成器现在能编了）。
  - **`test_fast_gate` 时间上限**：快档里 `tests.test_ir_optimize` 现在包含生成器/协程/async 生成器的
    真实 MSVC 编译（合计 ~200 s），串行上限从 180 s 提到 **480 s**，注释里写明为什么值得留着这些覆盖。
  - 验证：`test_module_def_visibility`、`test_control_flow_def_fallback`、`test_compile_only`、
    `test_strict_allow`、`test_fallback`（32 项）全部 PASS；快档门禁 **PASS（323.7 s / 316 项）**。
- **完整门禁暴露的两个问题（本轮发现，下一轮修）**：
  - **测试运行器的编码 bug**（已修）：`scripts/run_tests.py` 并行模式在报告失败时裸 `print("... X")`，
    而 Windows 控制台是 GBK —— 于是它**在报告失败的路上又抛一个 UnicodeEncodeError**，
    把"哪个模块失败"整个盖掉（完整门禁只显示 FAIL 第 1 步，看不到任何用例名）。
    改用已有的 `_safe_print`（#480 就是为这个写的）并输出 `[FAIL]`。修完立刻看到失败模块：
    `tests.test_fast_gate`、`tests.test_fallback`、`tests.e2e.test_compile_only`、
    `test_control_flow_def_fallback`、`test_module_def_visibility`、`test_strict_allow`。
  - **一个真回归**：`@contextmanager` 装饰的生成器函数 —— 运行期拿到的仍是裸 gen 对象
    （`AttributeError: cm object has no attribute __enter__`），说明生成器编译后**装饰器跳板没套上**。
    另外 `test_control_flow_def_fallback` 报 `NameError: crft: module def missing`。
    这两条都指向"生成器/协程 + 装饰器/回退 def 的安装路径"，下一轮优先修。
  - 另有两个**过时断言**：它们用"生成器"当"必定失败"的样例，而生成器第 47 轮起默认能编 ——
    需要换成仍然不支持的形状（例如嵌套 def 或短路 await）。
- **性能与文档数字更新**：bench（repeat 3）几何平均 **1.71x**、加权 **1.43x**，control 2.51x、
  loop_num 4.26x、matrix_ops 1.81x；`docs/status.md` 的能力矩阵与测试规模同步到今天的数据（619 项 / 15225 AOT）。
- **目标暂不标记完成**：完整门禁仍有失败项（含一个真回归），按纪律先修完再谈完成。
- **async 第八步：async 生成器（`async def` + `yield`）** —— async 的最后一块实质缺口：
  - 协议实现：`__aiter__` 返回自己；**`__anext__` 返回"可 await 的下一项"** —— 我们直接返回自己
    （它既是迭代器又有 `am_await` 槽位），靠新增的 `anext` 标志让 `_next` 在结束时抛 `StopAsyncIteration`
    而不是 `StopIteration`；`athrow` / `aclose` 直接复用生成器的 `throw` / `close`。
  - 类型槽位：async 生成器给 `Py_am_aiter` / `Py_am_anext`（**不给** `Py_am_await` —— 它不能被直接 await）；
    协程仍然只给 `Py_am_await`。两者共用同一套状态机，只差协议外壳。
  - 驱动层：`async def` 带 `yield` 时走 `is_asyncgen` 路线（此前直接回退），`async for` / 手动 `__anext__` 都能驱动它。
  - 实测：`async for v in counter(n)` 与解释器逐项一致（n = 0/1/4）；手动 `await agen.__anext__()`
    拿到 `[0, 1, 2]` 后正确抛 `StopAsyncIteration`。
  - 覆盖率不变（15225 / 4308、崩溃 0）：标准库里的 async 生成器基本是**方法**形态、或还带其它未支持构造 ——
    这次是**能力补齐 + 语义闭环**，不是数字提升。新增 2 项测试。
- **async 第七步：`async with` 支持（把"分派里挂起"这个架构障碍绕开）**：
  - 问题：`async with` 的退出要 `await mgr.__aexit__(...)`，而异常路径走的是**错误分派**
    （`crft_error:` 里那个 switch）—— 在分派块里挂起会 `goto` 进 switch 内部，`crft_ti` / 异常三元组
    都是未初始化的（与第 43/46 轮同源的坑）。
  - 解法：**不在分派里挂起**，改成"异常先只记下来，退出在正常路径上 await"，即在 AST 上降级：
    ```python
    async with mgr as x:   ->   _m = mgr
        <body>                    x = await _m.__aenter__()
                                  _exc = None
                                  try: <body>
                                  except BaseException as _e: _exc = _e
                                  if _exc is None:
                                      await _m.__aexit__(None, None, None)
                                  else:
                                      _sup = await _m.__aexit__(type(_exc), _exc, _exc.__traceback__)
                                      if not _sup: raise _exc
    ```
  - 形状限制（不满足就回退，语义优先）：循环体里不能有 `return` / `break` / `continue`
    —— 那些路径在等价改写里会跳过 `__aexit__`（CPython 是会调用的）；多管理器暂不支持。
  - 实测（三种路径都与解释器一致，连**日志顺序**都对上了）：
    正常 `enter:` -> `body:` -> `exit:`；体内抛异常 -> `__aexit__` 收到异常三元组后继续抛；
    `__aexit__` 返回真 -> 异常被抑制、后面代码照常执行。
  - **覆盖率**：标准库 AOT **15222 -> 15225**（+3）、回退 247 -> 243，pip 不变，崩溃 0。
  - 新增 2 项测试（三种路径与解释器一致 / enter-body-exit 顺序 + 抑制）。
- **async 第六步：`while <含 await 的条件>`**：
  - 条件是**每轮重新求值**的，所以不能像普通表达式那样提到循环外；改写成
    `while True:` + 每轮 `_crft_wcN = <条件>` + `if not _crft_wcN: break` + 原循环体。
  - 实测：`while await nxt(i) < n:` 编译并运行，n = 0/1/5 与解释器一致。
  - 新增 1 项测试。覆盖率 AOT 不变（15222 / 4308，崩溃 0）—— 标准库里"while 条件带 await"的写法
    基本都在 async 生成器或 `async with` 里，所以这次同样是**能力补齐**。
- **查清上一轮那个"说不清的数字"**：把 `_hoist_awaits` 换成"永远拒绝"再全量扫 642 个模块，
  逐个模块比对**回退函数名集合** —— 结果 **0 处新增回退**，说明 await 提升没有让任何函数从 AOT 掉下来。
  244 -> 247 的那 3 条是**回退记录条数**（模块级语句记录）而不是"函数退化"，AOT 数完全相同、崩溃 0、
  20 模块基线 1455/21 不变。这条结论已经写进 `docs/status.md` 的剩余回退一行。
- **目标完成度评估**（写进 `docs/status.md`）：unboxing ✅、生成器 ✅（有差分 fuzz 守护）、
  async 🟡（`async def` / `await` / `async for` 已闭环；`async with` 与 async 生成器按源码回退，原因明确）。
- **async 第五步：表达式里的 `await`（覆盖率能力补齐）**：
  - 与其在 codegen 里做"表达式内部挂起"，不如在 **AST 上做一次等价改写**（提升）：
    `1 + await f()` -> `_crft_aw0 = await f(); 1 + _crft_aw0` —— 于是只保留"整句 await"这一种形状。
  - 求值顺序保住：提升语句按从左到右插在原语句之前；**短路/条件表达式**里出现 `await`
    （`a and await f()`）以及 **`while` 条件里的 `await`** 一律**拒绝**（提升会改变求值时机）-> 诚实回退。
  - 实测：`await leaf(a) + await leaf(b)`、`1 + await leaf(n)`、`max(await leaf(n), 100)` 全部编译且与解释器一致；
    `n and await leaf(n)` 按预期回退。
  - 新增 2 项测试（表达式 await 一致 / 短路 await 回退）。
  - 说明：全量扫描 AOT 数不变（15222 / 4308），但回退计数从 244 变成 247 —— 这 3 条是**新增的提升相关记录**，
    AOT 数没有下降、崩溃仍为 0；基线（20 模块 1455/21）不变。下一轮会把这 3 条查清楚，不留"说不清的数字"。
- **生成器 / 协程的差分 fuzz（第 54 轮）**：新增 `tests/test_differential_fuzz_generators.py`。
  - 为什么做：生成器状态机已经编掉了 160+ 个标准库函数，而"随机形状 + 随机输入"是唯一低成本覆盖
    "`yield` 在奇怪位置 / `finally` 跨挂起 / `close()` 打断 / 带值 `return`"的办法。
  - 做法：按小文法随机生成生成器模块（`while` / `while+if` / `while+try+finally` / `for` / 嵌套循环，
    一半带 `return i * 100`），编译成 `.pyd` 后与解释器逐项对比四件事：
    ① `list(g(n))` 完整产出；② 聚合函数（验循环内产出）；③ `StopIteration.value`；④ 在随机位置 `close()`
    之后"已产出部分 + `finally` 是否执行"。
  - 规模：6 个随机模块 × 3 个生成器 × 4 组输入 × 4 类检查，**全部一致**（这一轮第一次跑就绿，
    说明前面 8 轮生成器工作的语义是站得住的）。
  - 说明：这个 fuzz 跑 ~37 s，**没有**放进快档名单（快档是"改一行就想知道有没有砸"），
    由完整门禁 `scripts/check.py` 覆盖。
- **`async with` 本轮不做，理由写进 `docs/async.md`**：`__aexit__(exc)` 的异常路径要走**错误分派**，
  而在分派块里挂起（`return` 出去再 `goto` 回来）会跳进 `switch` 内部、`crft_ti` 之类变量未初始化 ——
  与第 43/46 轮踩过的坑同源。要么把分派改成"可恢复状态机"，要么放弃异常抑制语义，两者都不该草率做。
- **async 第四步：`async for` 支持**：
  - 语义拆解：`aiter = x.__aiter__()`，循环里 `await aiter.__anext__()`，`StopAsyncIteration` 结束循环。
    于是**两层循环**：外层取下一项 + 跑循环体，内层是 `await` 的驱动循环。
  - 把 `await` 的驱动抽成 `emit_await_c(src, result_slot, break_on_stop=...)`：
    `break_on_stop=True` 时把 `StopAsyncIteration` 当成"正常结束"（置 NULL + break），而不是错误。
  - 第一版把所有分支塞进一层循环 —— `PYGEN_RETURN` 时直接 `break` 出整个循环，于是循环体一次都不跑
    （实测：`async for` 求和恒为 0）。改成两层循环后正确。
  - 顺带修了 `subset` / driver 里三处"把 `async for` 当不支持"的旧判断。
  - **覆盖率不变**（15222/4308）：标准库里用 `async for` 的函数基本都还含有其它未支持构造
    （`async with`、嵌套 async def、`yield`），所以这次是**能力补齐**而不是数字提升。
  - 新增 1 项测试（与解释器逐一对比 n = 0/1/5）。
  - 说明：本轮中途一次 `read` 只取了前 2000 行就去重写 `codegen.py`，把文件截断了；
    用 `git checkout --` 恢复到最后一次暂存点后重新插入代码，最终 `codegen.py` 内容完整（42.9 万字节）并通过全部门禁。
- **async 第三步：`await` 支持（覆盖率再 +89）**：
  - 支持的形状（整句 await）：`await f()`、`x = await f()`、`return await f()`；
    嵌在表达式里的（`1 + await f()`）仍诚实回退（那需要"表达式内部挂起 + 部分结果进结构体"）。
  - 实现：`await x` == 驱动 `x.__await__()` 的迭代器。关键是用 **`PyIter_Send`** 而不是 `PyIter_Next`：
    前者能区分 `PYGEN_NEXT` / `PYGEN_RETURN` / `PYGEN_ERROR`，于是既拿得到 `StopIteration.value`
    （= await 的值），又能把驱动方 `send(v)` 送进来的值**喂回子迭代器**（新增结构体字段 `sendval`）。
  - 形状校验写成 `_await_shape_supported()`：递归走语句，只放行上面三种"整句"位置；
    复合语句的头部（`while` 的条件、`for` 的迭代对象、`with` 的上下文）里出现 `await` 一律不支持。
    第一版把"含 await 的复合语句"整体判成坏 —— 于是 `while` 里的合法 await 也被拒（实测），已修。
  - **实测收益**：标准库 AOT **15134 -> 15222**（+88）、pip **4307 -> 4308**（+1），崩溃 0。
  - 实测语义：`asyncio.run(mid(4)) == 10`、`return await leaf(x)`、协程方法里的 await 全部与解释器一致。
  - 新增 2 项测试（await 循环 / return await），并把旧的"带 await 必回退"断言改成"表达式内 await 才回退"。
- **async 第二步：协程方法 + 默认打开（覆盖率 +46）**：
  - 类体里**没有 `await`/`yield` 的 `async def`** 现在也编成协程对象：方法工厂就是普通的
    `METH_VARARGS` 方法 —— `self` 本来就是 AST 里的普通参数，所以参数绑定逻辑一行都没改。
  - `CRFT_ASYNC` **默认从关改成开**，`CRFT_ASYNC=0` 是逃生门。
  - **实测收益**：标准库 AOT **15088 -> 15134**（+46，正好等于"无 await 的 async 函数"数量），
    pip 不变（4307），崩溃 0；20 模块基线不变（1455/21）。
  - **asyncio 互操作全部通过**：`asyncio.iscoroutine(coro) is True`、`inspect.isawaitable` True、
    `asyncio.run` / `await` / `gather` / `ensure_future` 都正常（这也是"协程协议真的对"的最强证据）。
  - 顺带把生成器类型的名字从 `x<gen>` 改成 `x<coro>`（协程更好认）。
  - 新增 2 项测试（协程方法运行 / asyncio 互操作）。
- **async 第一步：没有 `await` 的 `async def` 能编成协程对象**（`CRFT_ASYNC=1`，默认关）：
  - 关键认识：**协程 == 一次性生成器** —— `send(None)` 对应 `next()`，`return x` 就是 `StopIteration(x)`，
    `close()`/`throw()` 也一模一样。所以直接复用生成器状态机，不写第二套。
  - 打通的地方：`subset.async_enabled()` 开关、driver 把"无 await 的模块级 async def"送进函数编译、
    `builder` 让 `async def` 与 `def` 产同一个 IR 形状、codegen 加 `__await__` 与 `Py_am_await`。
  - **坑**：`await x` 查的是 `tp_as_async->am_await`，**不是** `tp_methods` 里的 `__await__` ——
    只加方法会 `TypeError: object can't be awaited`（实测），必须给槽位。
  - 实测：`asyncio.run(main(5)) == 20`、`coro.send(None)` 抛 `StopIteration(value=6)`、
    `await main(4)`（在解释器协程里）= 12；带 `await` 的 async def 仍按源码回退。
  - **覆盖率暂时没涨**：全量扫描显示 async 回退构成是"带 await 105 / 不带 await 46"，而这 46 个
    **绝大多数是类方法** —— 本轮只支持模块级，所以数字不动。下一步做"协程方法"。
  - 新增 3 项测试（asyncio.run + send / 在宿主协程里 await / 带 await 的回退）与 `docs/async.md` 计划。
- **生成器第九步：`return x` 支持（覆盖率再 +24）**：
  - 语义：生成器里的 `return x` 等价于 `raise StopIteration(x)`，`x` 出现在 `StopIteration.value` 上。
  - 实现：`return x` 先把值存进结构体 `gen->retval`，再抛一个**内部哨兵异常**（`crft._GeneratorReturn`）
    走正常异常分派 —— 于是 `finally` / `with.__exit__` 照常执行；出口处把哨兵翻译成"正常结束"，
    再由 `_next` 翻成 `StopIteration(value)`。`close()` 会清掉 `retval`（close 不算 normal return）。
  - 实测：`[0,1,2]` + `StopIteration.value == 300`、`return "done"` 之前 `finally` 已执行、`return`（无值）→ `None`。
  - **覆盖率**：标准库 AOT **15078 -> 15088**（+10）、pip **4293 -> 4307**（+14），崩溃 0。
  - 生成器只剩「嵌套 def」一个限制（诚实回退）。
  - 新增 2 项测试（return 的值 / return 之前跑 finally）。
- **生成器第八步：`yield from` 支持（覆盖率再 +25）**：
  - 结构沿用 `for` 循环那套：迭代器放**结构体槽位**（跨 `yield` 存活），挂起点落在 `while (1)` 体内，
    恢复后控制流回到循环头接着 `PyIter_Next` —— 与 CPython 的 `SEND`/`FOR_ITER` 语义一致。
  - 把"挂起"抽成 `emit_suspend(payload)`：关闭检查 + 保存 try 帧栈 + 记恢复点 + 返回值 + 恢复标签，
    `yield` 与 `yield from` 共用。
  - 新增结构体字段 `deleg`：`yield from` 期间记住被委托的迭代器，`close()` 时**先把它关掉**
    —— 于是被委托生成器里的 `finally` 真的会跑（实测 `LOG == ["inner-finally"]`）。
  - 踩到一个顺序问题：`_is_generator` 只看了 `ast.Yield`，纯 `yield from` 的函数没被认成生成器
    -> 走进 `emit_expr` 报"表达式：yieldfrom"。修法：`(ast.Yield, ast.YieldFrom)` 都算。
  - **实测收益**（全量扫描）：标准库 AOT **15065 -> 15078**（+13）、pip **4281 -> 4293**（+12），崩溃 0；
    合计再 +25 个函数。
  - 新增 2 项测试（与解释器一致 / close 会关掉被委托对象）。
- **生成器默认打开（第 47 轮）：覆盖率 +112 个函数**：
  - `CRFT_GENERATORS` 默认从"关"改成"**开**"，`CRFT_GENERATORS=0` 是逃生门（行为回到旧版，测试钉住）。
  - **实测收益**（全量扫描 642 stdlib + 404 pip 模块）：
    - 标准库：AOT **15014 -> 15065**（+51），回退 452 -> 401；
    - pip：AOT **4220 -> 4281**（+61），回退 299 -> 238；
    - **崩溃 0**（1424 个函数被真正编成 C 状态机，没有新增崩溃）。
  - 20 模块基线：AOT **1450 -> 1454**、回退 **26 -> 22**（新增的四个都是生成器：
    `enum._iter_bits_lsb`、`typing._get_typeddict_qualifiers`、`email/utils._iter_escaped_chars`、`pprint._wrap_bytes_repr`）。
  - 顺带把三个"生成器不支持的旧假设"的测试改成新现实：
    - `test_cli_explain` 的回退示例换成**嵌套 async def**（仍然不支持 ✅）；
    - `test_compiler.test_unsupported_are_rejected` 改用 `nested_async`，并给 corpus 加了这个用例；
    - `test_ir_optimize.GeneratorGateTest` 改成"默认编译 + `CRFT_GENERATORS=0` 回退"。
  - 指纹已按新现实重算：IR **323** 个函数、C 体积 **3 595 252** 字节（`corpus_unsupported.gen` 从回退变成编译）。
  - 差分 5 套（fuzz / statements / numbers / 容器 / 泄漏）全绿；快档门禁 PASS。
- **生成器第七步：跨 `yield` 的 `try` / `with` / `finally` 全部打通**：
  - 把 **try/with 帧栈搬进结构体**：挂起前 `gen->try_n / try_idx / try_types / try_nh / with_mgr = ...`（memcpy），
    恢复时在 resume 入口搬回来 —— 于是 `yield` 落在 `try`/`with` 里也能正确恢复异常处理上下文。
  - `close()`：在**挂起点注入 `GeneratorExit`**（`goto crft_error` -> 正常异常分派），所以 `finally` 与 `__exit__` 真的会跑；
    幂等、`finally` 里又 `yield` 时按 CPython 抛 `RuntimeError: generator ignored GeneratorExit`。
  - `throw()`：同样走注入（先 `PyErr_SetObject` 再 resume），**`except` 能接住注入的异常**。
    第一版忘了删掉"先把 state 置成 -1"，导致异常绕过 handler 直接抛出去（实测），已修。
  - 两个**恢复点跳进块里**的坑（与第 43 轮 `for` 快路径同源）：恢复标签会跳过 `int crft_ti = crft_try_n++;`
    -> 索引未初始化 -> 访问违例。修法：生成器模式下，try/with 的正常退出路径改用**紧跟标签之后声明**的
    `crft_tk = crft_try_n - 1`（值等价），于是跳进块里也能拿到正确索引。
  - 实测（三种场景 × 三个形状，全部与解释器一致）：跑完 / 提前 `close()` / `throw(ValueError)`；
    覆盖 `try/finally`、`try/except`、`with`（含 `close()` 时 `__exit__` 被执行）。
  - 生成器现在只剩三个限制：`yield from`、`return`、嵌套 def —— 都是诚实回退。
- **生成器第六步：`close()` / `throw()` / `send()` 三条协议方法**：
  - 我们支持的子集里**没有任何代码能捕获"挂起点抛进来的异常"**（跨 `yield` 的 `try`/`with` 一律回退），
    所以这三个方法在语义上都退化成"结束生成器 + 清理槽位" —— 与 CPython **完全一致**，不是近似。
  - `close()`：`state = -1` + `Py_CLEAR` 所有槽位（等价于 GeneratorExit 没人捕获后的清理），返回 `None`，幂等；
    之后再 `next()` 是 `StopIteration`。
  - `throw()`：支持 `throw(t)` / `throw(t, v)` / `throw(t, v, tb)` **三种形式 + 类与实例**；
    实现要点：用 `PyErr_SetObject`（它自己会规范化），实例形式按 CPython 的规矩传 `type(obj), obj`；
    第一版用 `PyErr_NormalizeException` 手工摆三元组，结果"返回 NULL 但没设异常"（实测），已换成公开 API 的写法。
  - `send()`：起始生成器 `send(非 None)` 抛 `TypeError`（与 CPython 文案一致）；其余情况**值丢弃**继续 ——
    因为我们的 `yield` 只能作语句，没人接收返回值，这与 CPython 行为相同。
  - 实测：close 幂等 + 之后 StopIteration、throw 三种形式都抛到调用方且生成器结束、send 三种情况全对，
    并与解释器做了同样操作序列的对照。
  - 新增 3 项测试（close / throw 三种形式 / send）。
- **生成器第五步：`try` / `with`（不跨 `yield`）现在能编译**：
  - 根因：`generate_function` 在 `crft_error:` 之后接 `emit_try_handlers()` 做 handler 分派；
    生成器的 resume 里我自己写了个 `crft_error: return NULL` —— 于是 `try` 里的异常**直接穿过 `except`**
    （实测：`list(g_try(3))` 抛 `ZeroDivisionError`，而解释器给 `[-1, 10, 5]`）。
  - 修法：resume 的 `crft_error:` 之后也接同一套分派（`emit_try_handlers()` 自带 `crft_no_match:` 收尾），
    栈空时才落到"生成器结束"。
  - 形状校验也变精确了：不再"整个函数里只要有 try 就回退"，而是**逐个 `try`/`with` 节点**看它子树里有没有
    `yield` —— 有就诚实回退（`yield 在 try/with 里`），没有就编译。顺带把"嵌套 def/class"与 `return` 的检查
    也改成走**自己的节点遍历**（不误伤内层函数）。
  - 实测：`for` 循环体里的 `try/except ZeroDivisionError`（每种输入与解释器一致，含 `n=0`）、
    `while` 循环体里的 `with Ctx():`、跨 `yield` 的 try 仍然诚实回退。
  - 新增 3 项测试（try 一致 / with 一致 / yield-in-try 回退）。
- **生成器第四步：`for ... yield` 修好了（第 43 轮）**：
  - 根因：`range` / `enumerate` / `dict.items` 的**循环快路径**会复制循环体、或生成 C 的 `for (long long ...)`；
    而生成器的恢复是 `goto` 到循环体里的标签 —— 跳进 C 的 `for` 会**绕过循环变量初始化**（实测崩溃）。
  - 修法：**生成器里禁用这三条快路径**，统一走 `while (1)` + `PyIter_Next` 的通用迭代器路径：
    resume 落在体内后，控制流自然回到循环头，`PyIter_Next` 接着取下一项（与 CPython 的 `FOR_ITER` 语义一致）。
  - 实测（与解释器 0 mismatch）：`for i in range(n)` + `if` + 每次迭代两次 `yield`、`for x in list/tuple`、
    `while True` + `break`、**嵌套两层 `while`** 里的 `yield`。
  - 新增 1 项测试（9 组形状逐一与解释器比对）；同时把两项过时断言改成"能编译"与"try 仍然诚实回退"。
  - **默认构建仍逐字节不变**（C 体积指纹 / IR 指纹未变）。
- **生成器第三步：参数与局部变量（结构体槽位化）**：
  - 关键改动：`local_var()` / `int_iv()` / `int_ib()` / `new_helper()` 在生成器模式下都返回**结构体槽位**
    （`gen->gN`）—— 于是已有的语句/表达式发射器**一行都没改**，局部变量、整数 tag、循环迭代器都天然跨 `yield` 存活。
    结构体按"用到的槽位"动态生成（`PyObject *` / `long long` / `int` 三种类型），`tp_dealloc` 里统一 `Py_XDECREF`。
  - 顺序上的两个坑（都踩了）：
    1. **生成器标记必须在 `emit_binding()` 之前**定下来 —— 否则参数绑定走 FASTCALL 序言、直接对着 `args` 下标，
       生成 `v_n = PyTuple_GET_ITEM(...)` 而 `v_n` 已经不存在（现在只在生成器模式下关掉 fastcall）；
    2. `crft_kw` / `crft_kwv` 由**绑定块自己声明**，工厂里再声明一次会 `C2374`（重复定义）。
    另外 resume 函数需要**标准声明块**（`crft_vargs` / try 栈 / with 栈），否则循环落地代码引用未声明变量；
    还要补 `crft_error:` 标签（异常生成器视为结束，与 CPython 一致）。
  - 实测：`def gen(n): yield n`（引用参数）✅、`while` 循环里 `yield`（局部变量 + 整数 tag 跨恢复）✅，
    与解释器逐项一致。
  - **已知限制（诚实回退）**：`for` 循环里的 `yield` 会崩 —— resume 标签落在循环体内，但"取下一项"
    那一步被跳过了。已把它加进禁止清单（回退后值与解释器一致），下一步单独设计。
  - 默认构建仍逐字节不变；新增 2 项测试（while 形状一致 / for 形状回退但结果正确）。
- **生成器第二步：真的能跑了（`def g(): yield 1; yield 2` 端到端）**：
  - 新增 `generate_generator_function`：**结构体 + resume 状态机 + 迭代器协议 + 工厂** 一次成型。
    - 结构体：`{ PyObject_HEAD; int state; }`（本轮只支持无局部变量的形状，所以状态里只需 `state`）；
    - `yield` 发射成 `gen->state = N; return <值>;` + `crft_rs_N:` 恢复标签，入口是 `switch (gen->state)`；
    - `tp_iternext` / `tp_iter`（返回自己）/ `tp_dealloc` / 惰性创建的 `PyType_Spec`；
    - 工厂 `crft_fn_<name>` 只做参数检查 + 分配实例，**函数体一行都不执行**（真生成器语义）。
  - 关键坑：工厂必须走 `METH_VARARGS`（`gen.fastcall = False`）—— 否则模块表按 FASTCALL 注册，
    工厂里对 `args` 做 `PyTuple_GET_SIZE` 会踩 `PyTuple_Check` 断言（实测，已修）；
    另外 `yield x` 在 Python 语法里是"表达式语句包一层 yield"，要在 `emit_stmt` 里单独接住。
  - 实测（`CRFT_GENERATORS=1`）：`list(g()) == [1, 2, None]`、`next()` 序列正确、耗尽后 `StopIteration`、
    `iter(g()) is g()`、部分消费后再 `list()` 也对 —— **与解释器逐项一致**；
    5000 次创建+消费后 `gc.get_objects()` 数量稳定（无泄漏）。
  - **默认构建仍然逐字节不变**：C 体积指纹 34 语料 3 585 199 字节、IR 指纹 322 函数，都与上一轮一致。
  - 新增 2 项测试（与解释器一致 / 不泄漏）。
  - 说明：本轮覆盖率扫描报 **15014/452、4220/299、崩溃 0**（比第 39 轮的 15013/453 各多 1 个）；
    用 `git stash` 把我的这一轮改动摘掉后**仍然是 15014/4220**，说明这 1 个不是本轮引入的，
    也没有崩溃 —— 基线（20 模块 1450/26）不变，先如实记录。
- **生成器支持：第一步——管道打通（默认关闭，行为逐字节不变）**：
  - `ir.py` 注册 `yield` 节点（kids 0~1 个：值可有可无）；`builder` 把 `ast.Yield` 建成 IR 节点；
  - `frontend/subset.py` 引入开关 **`CRFT_GENERATORS`**（默认关）：关着的时候 `yield` 仍然在子集检查里被拒，
    行为与以前**完全一致**；打开时才让 `yield` 进 IR；
  - `codegen` 对 `yield` 给**诚实回退**（`生成器（yield，状态机尚未实现）`），绝不产出半个生成器；
  - **验证默认构建逐字节不变**：C 体积指纹 34 语料 **3 585 199 字节**，与改动前完全一致；
    覆盖率 15013/453、4219/300、崩溃 0 也不变。
  - 新增 2 项测试（默认回退原因 / 开关打开后也是诚实回退）与设计文档 `docs/generators.md`：
    核心思路是**把局部变量搬进生成器结构体**（`local_var()` 返回 `self->sN`），这样已有的读写逻辑一行都不用改，
    再配 `switch (state)` + `yield` 处的 resume 标签；文档里还有 6 步落地计划与"明确不做"的清单。
  - 顺带验证了一个否命题：**放宽 lambda 默认值限制收益为 0**（26 个真实模块里没有一个 lambda 是"默认值只引用模块级名字"），
    所以没有动那部分代码。
- **列表元素的整数推测：`xs[j]` 取 C 值（第 39 轮，A/B 1.16×）**：
  - 这是「真 unboxing」里**唯一验证为正**的运行时推测（属性推测是 0.94× 的负结果）。差异在于：
    `PyObject_GetItem` 对列表是"类型分派 + 下标换算 + 引用计数"一整套，比一次 `PyList_GET_ITEM` 贵得多；
    而属性槽位读本来就已经是纯字段读了。
  - 双守卫：`PyList_CheckExact(obj) && PyLong_CheckExact(key)` → 边界检查 → `PyList_GET_ITEM` → `PyLong_CheckExact(元素)`；
    任何一步不符就 `ok = 0`，走装箱路径（值永远正确）。
  - **只对纯接收者/下标推测**（`ast.Name` / 字面量）：退回装箱时会**再读一次**这两个表达式，
    只有纯表达式重读两遍才无害 —— 这条限制在 `intflow` 与 codegen 两侧都写了，并有测试钉住。
  - 实测：A/B（只切换是否认可 `Subscript`）**1.16×**；与 Python 源码比 1.97×；
    **bench `corpus_real.matrix_ops` 从 1.22× 升到 1.54×** —— 正是这个用例的目标形状（`value = line[col]`）。
  - 整体基准：GEO **1.56× -> 1.60×**、耗时加权 1.34 -> 1.37。覆盖率与基线不变（15013/453、4219/300、1450/26）。
  - 新增 2 项测试 + `list_elem_sum` / `list_elem_mixed` 语料（混入 float 时必须退回装箱）。
- **值级整数事实：三元表达式 / `int(x)` 恒等 / `~x`（第 38 轮，A/B 2.33×）**：
  - `intflow._is_int_expr` 扩三种形状：`a if c else b`（两分支都是整数）、`int(x)`（实参已是整数时是恒等）、`~x`；
  - codegen 的 C 值路径：三元用 `emit_condition` 判条件（零分配）+ 两分支各算 C 值；`int(x)` 直接复用实参的 (tag, 值)；
    `~x` 用 int64 按位取反（`~LLONG_MIN == LLONG_MAX` ✅ 与 Python 一致）。
  - A/B（同一份源码只切换"是否认可这三种形状"）：三元累加 **2.33×**；与 Python 源码比三元 3.77×、`int(x)` 恒等 **26.7×**、
    `~x` **25.4×**。语义 0 mismatch。
  - 守住边界：**一个分支是 float 的整体不算整数**（有测试钉住：`acc` 不许进 C 值）；`int(s)`（实参非整数）也拒绝。
  - 覆盖率 **15013/453、4219/300、崩溃 0** 不变；基线 AOT 1450/26。
  - 新增 3 项测试 + `value_level_int` 语料。
- **位运算进整数流（`& | ^ << >>`）—— 新一轮目标「真 unboxing」的第一刀，A/B 实测 16.5×**：
  - `intflow._INT_BINOPS` 扩到位运算：这五个运算符对整数**一定返回整数**（与 `//`、`%` 同一类推理）。
  - codegen 的 C 值路径：
    - `& | ^`：int64 上直接算（两个 int64 的结果不会溢出，与 Python 的无限精度二进制一致）；
    - `<<`：可能溢出 —— 用**无符号**移位再反推校验（有符号左移溢出在 C 里是 UB），校验不过就退回装箱；
    - `>>`：Python 与 MSVC 都是算术右移（地板语义）；移位数 `< 0` 或 `>= 64` 一律退回装箱
      （负移位数该抛 `ValueError`，大移位该出任意精度 —— 都交给装箱路径）；
    - 复合赋值（`x <<= 1`）**仍然走物化路径**：新增 `_INT_AUG_OPS` 白名单，只认 codegen 真有 C 值路径的五个运算符，
      避免第 23 轮那种"打 tag 反而每轮多一次装箱"的回退。
  - A/B（同一份源码，只切换运算符集）：位运算循环 200k 轮 **16.5×**（0.97 ms vs 16.0 ms）；
    与 Python 源码比 **27.6×**。语义 0 mismatch（含 `1 << 100` 溢出、负数、`-7 >> 1` 地板语义）。
  - 回归：4 套差分 + 语料差分全过；覆盖率 **15013/453、4219/300、崩溃 0** 不变；基线 AOT 1450/26；
    C 体积几乎不变（`re/_parser` +0.8 KB、`fractions` −0.6 KB）。
  - 新增 3 项测试 + `bit_ops_loop` / `shift_overflow` 语料。
- **收尾：IR 优化目标达成（第 37 轮）**。
  - 最终状态（全部当场复核）：单测 **573 项**全绿、快档门禁 **271 项** PASS、完整门禁八步 PASS（940.9 s）、
    覆盖率扫描 **640/642 编译成功 / AOT 15013 / 崩溃 0**、pip **396/404 / AOT 4219 / 崩溃 0**、
    20 模块基线 **AOT 1450 / 回退 26 / problems: none**、IR 指纹 **317 函数**一致、C 体积指纹 **34 语料 3 493 950 字节**一致。
  - 三十七轮累计：**落地 15 项优化**（其中 8 项 ≥2×，最高 `count_while` 26.8×、元组切片 4.78×、
    复合赋值 C 值路径 2.84×、`//`/`%` 2.3×、列表切片 2.17×），**证否 11 项方向**（含四次同族确认），
    **34 种代码形状的特判盘点**，**三层门禁**（单测 / IR 指纹 / C 体积指纹）+ 覆盖率扫描 + 基线快照，
    外加两份文档：[IR 优化](docs/ir-optimization.md)（收益台账 + 负结果表）与 [交接](docs/ir-handoff.md)（切入点 + 十条坑）。
  - 结论：**在当前架构（语义树 IR + 逐表达式发射 + 装箱值）下，IR 已到最佳状态**。
    再往前走的三条路（真 unboxing / 生成器支持 / 交付拆分）都是**架构级或流程级**的新任务，
    切入点与验证清单已写在交接文档里。
- **新增交接文档 `docs/ir-handoff.md`**（三十六轮工作的收尾件）：
  - **现状表**：IR 模型 / 优化遍 / 静态事实 / codegen 快路径 / 质量门五行，每行给文件与测试作证。
  - **三个方向的切入点**（不是泛泛而谈）：
    A. 真 unboxing —— 三步走（值级类型格 → 让 `emit_expr` 走 `emit_int_value` → 属性级），每步的验证清单；
    B. 覆盖率 —— 先只支持"没有 try/finally 跨越 yield"的生成器，明确不要一上来碰 `throw`/`close`/`yield from`；
    C. 交付 —— 33 个文件按 **五组** 拆 commit 的具体清单（每组都能独立过门禁）。
  - **十条真踩过的坑**：加特判前先 grep、别给装箱算术加检查、负结果带时效、`PyList/Tuple_GetSlice` 不折算负索引、
    临时量复用按行首识别、`codegen` 缺 `import ir`、`ir.dump` 的 `$` 标签必须全覆盖、事实层必须咨询性、
    改 codegen 后跑体积门、基准必须 5 轮。
  - **每轮开工清单 + 六步验证顺序**（我三十六轮实际用的那一套）。
  - README 与 `docs/ir-optimization.md` 都加了入口链接。
- **完整质量门第二次跑通（第 34 轮改动后的复核）**：182 个测试模块 / 失败 0，八步全 PASS，总耗时 **940.9 s**。
  覆盖率仍为 **15013/453、4219/300、崩溃 0**；两个示例工程严格 AOT 率 1.000；产物冒烟与真实入口运行 PASS。
- **新增"别再犯"的回归测试**（`NoSpeculationRegressionTest`，2 项）：
  - `def add(a, b): return a + b` —— 生成的 C 里不许出现 `PyLong_CheckExact`（装箱加法特判实测 0.93×）；
  - `total = total + p.value` —— 不许出现 `PyLong_AsLongLong`（槽位属性取 C 值实测 0.94×）。
  这一族尝试在 34 轮里出现了四次，全部负收益；把它钉成测试，防止以后有人（或某个模型）重犯。
- **又一次同类负结果：槽位属性的整数推测（第 34 轮）**：
  - 想法：让 `total = total + p.value` 里的 `p.value` 也能取 C 值（`Py_TYPE` 守卫 + `PyLong_CheckExact`），
    这样 `total` 整条链路都不装箱 —— 预期能救 `attribute_reads`（1.08×）这类基准。
  - 实测（隔离 A/B，同一份源码只切换这一条路径）：**0.94×（更慢）**。
    原因很清楚：原本是「槽位读 + 一次泛型 `PyNumber_Add`」，现在是「Py_TYPE 检查 + 类型检查 + 取 C 值 +
    C 加法 + 清对象槽」，**加的守卫比省下的泛型调用还贵**；而且 `total` 带上 tag 之后每次读都多一个分支。
  - 语义侧是干净的（0 mismatch：int / 巨型 int / float / str / None 五类实参），所以只要实测为正就能落地 ——
    但它是负的，于是**整块撤回**，只把测量写进负结果表。
  - 这条与 #91（给 `PyNumber_Add` 包精确 int 特判 0.93×）是同一个家族的第四次确认：
    **CPython 的装箱算术+槽位读已经很快，给它们"加一层检查"只会更慢；真正的收益只能来自"让值不再装箱"，
    那需要类型化 IR（重构级）。**
- **收益台账进文档（`docs/ir-optimization.md` 新增 §5.5 / §5.6）**：
  - 上半张表是**已落地**的 15 项，按实测加速排序：整数参数入口守卫 **26.8×**（合成循环）、元组切片 **4.78×**、
    `ord` 累加 4.9×、复合赋值 C 值路径 **2.84×**、`//`/`%` 2.3×、列表切片 **2.17×**、条件上下文零分配 2.38×、
    整体 **GEO 1.55× / 耗时加权 1.35×** …… 每条都注明测量方式（探针名或 bench 用例）。
  - 下半张表是**被证否**的 7 项（0.67× ~ 1.019×），含"给已有的 `list.append` 再加一层"那次。
  - 收尾一句话：**能省掉我们自己创建的分配或装箱的改动都有两位数到一位数收益；重新实现 CPython 已有 C 快路径的改动都在 1.0× 附近。**
- **新增基准用例集护栏**（`tests/test_bench_guard.py`）：台账里写的"GEO 1.55× / 14 个用例"只有在用例集不变时才可比，
  所以把它钉成显式列表 —— 加/删用例会当场失败，逼你同步台账与文档里的数字。
  （顺手修了个小坑：`CASES` 的元素是 `(模块, 函数, 参数, 轮数)` 四元组，用例名要拼 `模块.函数`。）
- **字面量格式串的 `%` 换成 `PyUnicode_Format`（A/B 1.03×）**：
  - 以前 `"x=%d" % a` 走 `PyNumber_Remainder` —— 要过一遍槽位分派才到 `unicode_mod`。
    格式串是**字面量**时编译期就能判定"一定是精确 str"，于是直接发 `PyUnicode_Format`，**运行时零分支**。
  - 边界守住：格式串是变量时（`fmt % a`）仍走 `PyNumber_Remainder`（类型未知），整型取模完全不受影响
    —— 三条测试分别钉住这三种情况。
- **两条遍历方向的负结果（都记入负结果表）**：
  - `for x in list` 改成下标循环：**1.019×** —— `list_iterator` 本身就是 C 循环，没有 Python 层调用可省；
  - 把 `enumerate(xs)` 内联成手写索引循环：手写版 **0.67×（更慢）** —— CPython 的 `enumerate` 加元组 freelist
    已经比"取下标 + 装箱索引"更快。
  - 结论：**遍历协议这一侧没有可挖空间**；收益只来自「省掉自己创建的分配」（切片对象 → 2.17×/4.78×）
    与「省掉装箱」（整数不装箱）。
  - 覆盖率与基线不变（15013/453、4219/300、1450/26）。
- **元组常量切片 `t[a:b]` 走 `PyTuple_GetSlice`（A/B 实测 4.78×）**：
  - 与第 30 轮的列表切片同一个套路：省掉切片对象分配 + 订阅协议。
  - **同一个语义坑再确认一次**：`PyTuple_GetSlice` 也**不折算负索引**（把 `-2` 钳成 0），
    所以负边界同样在发射处自己算。语义验证覆盖：正/负边界、开区间、空区间、空元组，
    以及**返回类型必须是 tuple**（不能变成 list）、list / str 输入仍走通用路径。
  - C 体积 `getopt` +3.7 KB、`re/_parser` +2.5 KB；覆盖率与基线不变（15013/453、4219/300、1450/26）。
- **又确认了一遍"方法快路径早就齐全"**：查 `codegen.py` 发现 `find/index/count/rfind/rindex`、
  `split/rsplit/splitlines/replace/join`、`list.sort/reverse` 全都有精确类型守卫的快路径 ——
  原本计划里的「`str.find` → `PyUnicode_Find`」已经是现成的。
  形状盘点工具的标记表已补上这些 API（以前只有 `PyUnicode_Tailmatch`），
  这样下次盘点不会再把这些显示成"缺口"。
- **常量切片 `xs[a:b]` 走 `PyList_GetSlice`（A/B 实测 2.17×）**：
  - 以前 `xs[1:4]` 要**先建一个切片对象**、再走 `PyObject_GetItem` 的订阅协议（列表路径还要先试 dict）。
    现在精确 list + 常量边界时直接 `PyList_GetSlice` —— 省掉切片对象分配与两层分派。
  - **踩到一个 C API 语义坑**：`PyList_GetSlice` **不折算负索引**（它把 `-3` 直接钳成 0），
    所以 `xs[-3:-1]` 一开始返回了 `[]`。现在负边界在发射处自己算（`+= PyList_GET_SIZE` 再钳 0），
    与 Python 的 step=1 语义逐条对齐：正/负边界、开区间、空区间、`xs[-100:100]` 全部 0 mismatch。
  - 带 `step` 的切片（`xs[::2]`）、子类、元组仍然走通用路径 ✅（有测试钉住）。
  - 回归：覆盖率 **15013/453、4219/300、崩溃 0** 不变；基线 AOT 1450/26；C 体积 `getopt` +3.6 KB、
    `re/_parser` +2.4 KB（负数折算那几行）。
  - 顺带记下一条**A/B 负结果**：`s.split(sep)` 用"缓存未绑定描述符"（省掉绑定方法分配）实测 **0.989×** ——
    不赚。结论写成原则：**只有当 C API 能整个跳过 Python 层调用（`Tailmatch` / `PyList_*` / `Substring`）
    或能避免装箱时才值得特判；重新实现一遍方法查找是没有收益的。**
- **列表下标写入补上快路径（`xs[i] = v`，A/B 实测 1.079×）**：
  - 形状盘点（本轮新增的 `scripts/shape_inventory.py`）显示：下标**读**早就有 `PyList_CheckExact` + `PyList_GET_ITEM`，
    而**写**一直走通用的 `PyObject_SetItem`（类型分发 + 两次边界检查）。
  - 现在补上：精确 list + 精确 int 下标时直接 `PyList_SET_ITEM`（负索引按 Python 语义折算、越界自己抛
    `IndexError: list assignment index out of range`）；子类/切片/非 int 下标仍然走 `PyObject_SetItem`。
    引用计数用显式写法：旧值 `Py_DECREF`、新值先 `Py_INCREF` 再交给宏（宏只写槽位不动计数）。
  - 语义验证 0 mismatch：正常写、负索引、负越界、正越界、切片写入、`list` 子类、元组目标。
  - 覆盖率**不变**（15013/453、4219/300、崩溃 0）；基线 AOT 1450/26；C 体积 `csv` +7 KB、`re/_parser` +2 KB。
  - 4 套编译级差分 + 容器 fuzz + 内置方法 fuzz 全过；基准 GEO 1.56 / 加权 1.39（语料里下标写入的循环不多）。
- **新增形状盘点工具 `scripts/shape_inventory.py`**（34 种形状 -> 生成的 C 用了哪些快路径）：
  第 28 轮那次"给已有的 `list.append` 又加一层特判"就是因为没有这张表；现在动手前先跑它。
- **完整质量门跑通（本轮验证）**：`python scripts/check.py` —— 182 个测试模块 / 失败 0 / 899 s，
  八个步骤全 PASS（示例工程严格 AOT、覆盖率扫描、产物冒烟、真实入口运行），总耗时 983.6 s。
- **一次"无效实验"与它带来的回归测试**（诚实记录）：
  - 本意是给 `list.append(x)` 加 `PyList_CheckExact` + `PyList_Append` 的守卫特判，A/B 实测只有 **1.008×**。
    一查 `codegen.py`：**这条快路径第 8 轮左右就已经存在**（`attr == "append"` 分支），
    我的 A/B 脚本替换的其实是它 `else` 分支里的通用调用 —— 等于"给已有快路径再套一层"，
    所以量出来几乎为 0。**教训：加特判前先 grep 一遍 codegen。**
  - 顺带确认了 `dict.get(k, 默认)` 也有 `PyDict_GetItemWithError` 快路径，
    而 `str.lower()` 这类没有公开 C API 的方法只能走通用路径（不会亏，也没法更快）。
  - 产出：新增 2 项**回归测试**，把这两条既有的方法快路径钉住（`dict.get` 与 `list.append`），
    防止将来有人"清理代码"时把它们删掉；文档新增「已经有的方法调用守卫」清单一张，避免重复加。
- **新增 C 体积指纹门（`scripts/c_size_fingerprint.py` + `tests/golden/c_sizes.json`）**：
  - IR 指纹只看**优化后的 IR 形状**，看不见 codegen 的变化；而「同样的 IR，吐出来的 C 突然变胖」是一种
    反复出现过的回归（第 23 轮参数实验让 `pprint` +23 KB、`random` +22 KB，还挤掉了一个函数撞上限）。
    这层现在把它变成可读的 diff：34 个语料文件的 **C 字节数 + 函数数**，合计 3 422 955 字节。
  - 3 项测试：① 与 golden 一致；② 门有牙（人为改大体积 / 删掉语料都必须报出来）；
    ③ 语料新增即失败（逼你重新固化，避免新文件永远没人盯）。进快档名单（编译 34 个语料约 1 s，有摘要缓存）。
  - `docs/testing.md` 把它写进「什么时候跑哪个」：改 codegen 之后跑一次，有意改动 `--write`。
- **IR 快照层补三个缺失的编码：复数 / frozenset / `...`**（修掉一个真 bug）：
  - `ir.dump()` 只给 `tuple` / `dict` / `bytes` / NaN·±inf 打了 `$` 标签，
    于是**任何含复数常量（`1j`、`2 + 3j`）的函数**都会让 `json.dumps(dump(...))` 抛 `TypeError` ——
    IR 指纹门与快照类工具链在这种模块上直接挂（`frozenset` 与 `...` 同理）。
  - 现在补 `$complex` / `$frozenset` / `$ellipsis` 三种标签，`load()` 对应还原；实测 13 类常量（含 bytes / NaN / ±inf /
    嵌套 tuple-dict / bytes 与 tuple 作键）往返全部一致。
  - 新增 3 项测试：① 语料 **531 个函数**的 `dump -> load -> dump` 逐函数往返必须一致；
    ② 13 类非常规常量往返；③ **含 `1j` 的函数必须能生成 JSON 快照**（就是这次修的 bug 的回归测试）。
  - 文档：`docs/ir-optimization.md` 的契约一节把"快照层无损且可 JSON 化"写成明面要求，并记下这次的翻车方式。
- **整数参数（入口守卫）落地 —— 第 23 轮撤回的那条，修完前置条件后重试成功**：
  - 做法：`intflow` 放行普通位置/仅关键字参数，codegen 在参数绑定后发**入口守卫**
    （`if (v != NULL && PyLong_CheckExact(v)) { 取 long long; tag = 1; }`，巨型 int / 非整数则 tag 保持 0），
    读路径复用现有 tag 机制 —— 猜错就退回装箱，语义不变。
  - 第 23 轮失败的两条根因各修一处：① **锚点规则**（函数里必须先有一个非参数的整数局部，
    否则 `def add(a, b): return a + b` 会让 float/str 调用方也背上 tag 分支）；
    ② 被复合赋值的参数现在有 C 值路径（第 24 轮），不再每轮多一次装箱；只排除运算符不在支持集里的（`<<=` 等）。
  - **同时修掉一个真实的代码质量问题**：整数赋值/复合赋值的装箱回退原来被缩进成 `else { ... }` 块，
    而临时量复用是按行首形态识别"已置 NULL"的槽位 —— 一缩进就失效（`straight` 从 6 个槽位涨到 13 个）。
    改成 `if (ok) { ... goto done; } <装箱路径原样> done: ;` 后回到 10（快路径版本的下限），
    纯装箱函数仍是 6。
  - 实测：**GEO 1.53 -> 1.57**、耗时加权 1.37 -> 1.39；`control`（`while n > 0: n -= 1`）**1.71 -> 2.36**、
    `loop_num` 4.24、`self_calls` 1.21、`add` 1.58（锚点规则保住了它）；合成基准 `loop_sum` 2.61×、`count_while` 25.2×。
  - 回归：覆盖率 **15013/453、4219/300、崩溃 0** 不变；基线 AOT 1450/26；C 体积 `csv` +4 KB、`random` +5 KB；
    4 套编译级差分全过；语义 0 mismatch（int/float/str/None/`10**30`/bool 六类实参）。
  - 新增 2 项测试（参数守卫确实发出来 / 纯参数算术**不许**发）+ 1 项（快路径下的临时量复用）+ 2 个语料。
- **复合赋值补上 C 值路径（`+=` / `-=` / `*=` / `//=` / `%=`）**：
  - 以前 `x += 1` 只能"物化（`PyLong_FromLongLong`）+ `PyNumber_InPlace*` + 清 tag" —— 每轮白一次装箱，
    而且算完 tag 被清掉，后面的读又退回装箱。
  - 现在 tag 都在时直接算 C 值：把 `x op rhs` 合成一个整数表达式交给 `emit_int_value` ——
    **溢出检查、负数地板除法、除零回退全部复用它**，不重复实现一遍；算完保持 tag、清掉对象槽。
    其它运算符（`<<=` / `**=` / `|=` …）仍然走原来的物化路径，语义不变。
  - A/B 实测（同一份源码，只切换这条路径）：`while i < n: total += i; total -= 1; i += 1` **2.84×**；
    与 Python 源码比 2.64×。语义验证 0 mismatch：五种运算符 + 溢出回退（`x *= 1000003` 12 轮）+ 除零 + 未绑定。
  - 回归：4 套编译级差分全过；覆盖率 **15013/453、4219/300、崩溃 0** 不变；基线 AOT 1450/26；
    C 体积只有 `csv` +4 KB（其它模块一字不差）；基准套件 GEO **1.53**（与改动前同水平，语料里复合赋值循环不多）。
  - 这条同时解除了第 23 轮"参数 unboxing"的**前置阻塞**（当时被复合赋值参数拖累），下一轮可以重试。
  - 新增 2 项测试 + `aug_int_loop` / `aug_overflow` 语料（进 `op_statements` 差分）。
- **参数 unboxing 实验（实现 -> 实测 -> 撤回）**：
  - 做法：`intflow` 放行参数（`allow_params`），codegen 在参数绑定之后发**入口守卫**
    （`if (v != NULL && PyLong_CheckExact(v)) { 取 long long; tag = 1; }`，溢出/非整数则 tag 保持 0），
    读路径复用现有的 tag 机制 —— 语义上等价于「猜错了就退回装箱」。
  - **合成循环非常赚**：`loop_sum(a, b, n)`（30 万轮）**2.60×**、`count_while(n)` **26.79×**（循环条件变成 C 比较）。
    语义验证 0 mismatch：int / float / str / None / `10**30` / bool 六类实参，含异常路径。
  - **但基准套件整体退步**（两次跑一致）：GEO **1.55 -> 1.51**，`add` 1.60 -> 1.29、`self_calls` 1.17 -> 1.03、
    `control` 1.83 -> 1.70；C 体积也涨（`pprint` +23 KB、`random` +22 KB），还有一个函数因此撞上 #185 的 120 KB 上限（AOT −1）。
  - 定位到两条根因并各加了约束：① **纯参数互相证明**（`def add(a, b): return a + b` 会把参数也判成整数，
    而基准里它同时被 float/str 调用）-> 要求函数里先有**非参数的整数锚点**；② **被复合赋值的参数**
    （`while n > 0: n -= 1`）走的是"物化 + `PyNumber_InPlace*`"，打 tag 反而每轮多一次装箱 -> 排除这类参数。
  - 加完约束后基准回到原样（`add` 1.61、`loop_num` 4.16），**收益也基本消失** —— 于是**整块撤回**，
    只把测量与两条根因写进 `docs/ir-optimization.md` 的负结果表，并留下明确的复try 前提：
    「先给 `+=` / `-=` / `*=` 做 C 值路径（现在它们只有物化路径），参数 unboxing 才有意义」。
- **A/B 方法固化成脚本 `scripts/probe_int_ab.py`**（本轮唯一新增文件）：拿同一份生成的 C、只替换热点那一行、
  各编一次再测时。它把第 22 轮的两个结论变成**可复现**的：`PyNumber_Add` 特判 0.93×（#91 成立）、
  `PyObject_RichCompareBool` 特判 1.03~1.37×（#161 的比较负结果不成立，但 3% 换每处 ~8 行 C 暂时不划算）。
- **重测两条"装箱特判"的负结果（第 22 轮没有改编译器行为，只交付测量与结论）**：
  - 方法：拿**同一份生成的 C**，只替换热点那一条语句（`PyNumber_Add` / `PyObject_RichCompareBool`），
    各编一次再测时 —— 差异完全归因于那一行，不受其它优化干扰。
  - **`PyNumber_Add` 的精确 int 特判仍然是负收益**：`total = total + b`（b 是装箱 int 的参数）
    在 30 万轮下 generic 12.6 ms / guarded 13.6 ms = **0.93×**，三种取值都一致。与 #91 结论吻合。
  - **`PyObject_RichCompareBool` 的精确 int 特判是正收益**：`if b > best:` 30 万轮
    **1.02~1.04×**（三组取值）。这与 #161 当年"比较也判负"的记录不一致 —— 说明那条负结果至少部分是
    当时实现细节造成的。
  - **决定先不落地比较特判**：3% 换每处比较 ~8 行 C，会把 #185 的 120 KB 单函数上限推近；
    结论与理由写进 `docs/ir-optimization.md` 的负结果表与「A/B 方法」小节，等体积不再是约束时优先捡它。
  - 顺带重扫了回退原因分布（stdlib 453 个回退）：**生成器 192 + async 方法 142 + yield 33 + async 函数 21
    + YieldFrom 9 = 88%**；`方法体过大` 7、`函数体过大` 5 —— 抬高 #185 上限最多救回 12 个函数（0.08%），不值。
- **`%` 与 `//` 进整数流 —— 推翻 #161 的旧负结果**（实测 2.26× / 3.06×）：
  - `intflow` 的整数运算符集从 `+ - *` 扩到 `+ - * // %`。整数除法/取模对整数**一定返回整数**，
    所以可以进整数流；`/` 不行（结果是 float，仍然拒绝）。
  - C 的值路径走新助手 `crft_floor_div` / `crft_floor_mod`：**C 是截断除法、Python 是地板除法**，
    负数必须先修正。除数为 0 或 `LLONG_MIN // -1` 时 `ok = 0`，退回装箱路径 —— `ZeroDivisionError`
    与任意精度的语义完全不变。
  - 实测（同一份源码，只切换运算符集，400k 轮）：`total += i % 10` **2.26×**、`total += i // 3` **3.06×**；
    与 Python 源码对比是 2.78× / 3.69×。编译级差分 0 mismatch（负数地板、除零、`//=` / `%=`、`aug_mod`）。
  - **为什么旧结论反了**：#161 测的是「给 `PyNumber_*` 包精确 int 特判」，那条路仍然无效；
    这次是**真不装箱**（tag + `long long`），加上条件上下文零分配与 `len`/`ord` 等整数来源，前提已经不同。
    结论写进文档时改成「负结果**带时效**，基础设施变了要重测」。
  - 全量回归：642 个标准库模块 + pip 覆盖率**一字不差**（15013/453、4219/300、0 崩溃）；
    20 模块基线的 C 体积也完全不变（说明收益只落在真有 `%`/`//` 累加器的代码上）。
  - 新增 3 项测试（intflow 收 `//`/`%`、拒 `/`、C 用 floor 助手）+ `div_mod_mix` / `div_by_zero_guard` 语料。
- **把二十轮的 IR 工作整理成一份权威文档 `docs/ir-optimization.md`**：
  - 内容：IR **契约**（三层的 `validate()` 与两个受测不变量）、**管线**（builder 折叠 -> 绑定事实 -> 常量传播 ->
    类型事实 -> codegen 消费）、**事实与消费者表**（每条附实测数字）、**各路径覆盖率**（218 函数）、
    **负结果表**（8 条）、**还剩什么**（按实测性价比重排）、**怎么跑验证**。
  - 数字全部来自本仓库可复现的探针（`build/_probe_pathstats.py` 等）与门禁脚本，不是估的。
  - 顺手修掉文档里**过期的覆盖率数字**：README / `docs/aot-coverage.md` / `docs/status.md` 的
    函数 AOT `15011 / 4218 / 93.3%` -> `15013 / 4219 / 93.4%`（与 `check_coverage.py` 当前输出一致）。
  - 新增 1 项**防漂移**测试：`docs/ir-optimization.md` 里写的「IR 单测 N 项」必须等于实际用例数
    （沿用 README 那条「N 项测试」的思路，避免文档数字再次跑偏）。
- **IR 契约收紧 + 两条不变量定案（本轮无行为变化）**：
  - `ir.validate()` 加**第三层**：取值域（`name.ctx` / `binding` / `ty` / `int_safe`、`boolop.op`、
    `binop`·`unaryop`·`augassign` 的 `op`、`compare.ops` 必须是字符串列表）+ **单节点/节点列表字段形态**
    （`assign.targets`、`classdef.bases`、`delete.targets` 里只能放节点；`call.keywords` 每条必须是二元组且含节点；
    `augassign.target` 必须是节点）。这一层正好覆盖历史上真踩过的形状（`annassign` 的目标是 tuple 却被当节点用 → AttributeError）。
  - **管线幂等性**成为受测不变量：`optimize_body` 在同一份 IR 上跑第二遍必须**字节相同**。
    实测语料 + 15 个标准库模块共 **525 个函数全部幂等** —— 说明各遍都已到不动点，不存在"再跑一遍还能多折一点"的漏网。
  - 全量验证：`CRFT_IR_VALIDATE=1` 扫 642 个标准库模块 + pip，AOT **15013 / 回退 453**、**4219 / 300**、崩溃 0 ——
    与关闭时一字不差（新增两层检查没有误报）。
  - `docs/architecture.md` 的「IR 现状与下一步」按十八轮实测重写：把已完成项列全，把剩下三条路按性价比重排
    （CSE 需要所有权模型、真 unboxing 是重构级、属性 inline cache 优先级最低），并写明"每轮都跑的验证底线"。
  - 新增 4 项测试（非节点目标 / 非法取值域 / `call.keywords` 形态 / 管线幂等）。
- **类型事实的第二个消费者：链式属性读 + 类属性类型事实**：
  - `driver` 预扫每个**槽位类**里 `self.attr = Cls(...)` 的赋值（同一属性在类内所有赋值点必须给同一个已知类，
    否则不给事实），得到 `类名 -> 属性 -> 类名` 的表；`receiver_type()` 现在能回答 `self.child` 是什么类型，
    于是 `self.child.v` 走**槽位快路径**（读时仍有 `Py_TYPE` 守卫 —— 猜错只退回通用路径，不会错值）。
  - 顺带把 `receiver_type()` 改成**优先读 IR 类型事实**（`ty == "cls:X"`，别名与分支赋值都在内），
    没有事实时退回发射期的 `local_types`。
  - 实测（22 个真实模块 + `examples/notes`）：能推出类型的类属性 **6** 个、因此可特化的链式读 **9** 处；
    另外 `receiver_type` 改用事实在 12 个文件上是 **+0**（槽位守卫 144、直调 42 不变）—— 又一次说明
    「别名/复制」这类形状在真实代码里很少和属性读同时出现。
  - 新增 2 项测试（链式读确实带守卫 / 两个类冲突时不给事实）+ 链式读语料（进 `op_statements` 差分）。
  - 值语义验证：`tests.test_differential_fuzz_classes` / `closures` / `decorators` 全过（含 1 项既有 expected failure）。
- **类型事实开始被发射路径消费：str 原地追加**（同时修掉一个语义偏差）：
  - `s = s + t` 与 `s += t` 现在按 `ty == "str"` 走 `PyUnicode_Append`（省掉整串复制）。
    旧的 `_str_safe` 规则要求「首次赋值是字面量、之后只能是 `x = x + ...`」，`+=` 直接判死 ——
    在 28 个标准库模块里命中 **0** 处；改用类型事实后是 **5** 处。
  - 为了让它生效，类型事实新增 `x += y`（仅 `+`）这一种被支持的写入形状：`+` 的约束交给不动点，
    **str 例外** —— 非 str 的 `+=` 会抛 TypeError，成功路径上类型不变；int 则必须右值也是 int
    （`int + float` 会变成 float）。其它复合运算符仍然一律不给事实。
  - **修掉一个真语义偏差**：旧代码在 `s = s + t` 且 `s` 未绑定时**悄悄把右值当结果**，
    而 CPython 抛 `UnboundLocalError`（`if flag: s = "a"` 之后 `s = s + t` 就能复现）。
    现在 assign / augassign 两条路都先查 NULL 再报错。
  - 实测：`for i in range(n): s += "abcdefghij"`（2 万次）**1.16×** —— 收益不大，因为 CPython
    自己也有 `BINARY_OP_INPLACE_ADD_UNICODE` 那条同样的计数技巧；`PyUnicode_Append` 也不是几何扩容。
  - 新增 2 项测试 + `str_append_build` 语料（进 `op_statements` 编译级差分）。
- **类型化 IR 的第一步：类型事实落到 IR 上（只产事实、不改发射路径）**：
  - 新增 `optimize.annotate_types()`：给每个局部算一个**在所有赋值点上都成立**的最小类型 ——
    `int` / `str` / `none` / `cls:名字`（已知类构造），写进 `name` 节点的 `ty` 字段。
  - 判定用「乐观起步 + 逐轮验真」：第一轮容忍还没解析的引用，之后每轮用上一轮的事实重算，
    任一赋值点给不出同一类型就撤掉该事实（轮数上限 = 名字数 + 2，必然收敛）。
  - **只认「单个名字的简单赋值」**：`+=` / 注解赋值 / 解包 / `for` 目标 / `with ... as` / 海象 / import /
    `except ... as` / `del` / 形参 / cell / closure 一律不给事实（正是 #434 那类写入路径）。
  - **咨询性**：`optimize_body` 里用 try/except 包住 —— 事实层出任何问题都当「没有事实」，绝不让函数回退。
  - 可见性：`crft explain --ir` 多一列 `类型=`；IR 指纹门多一列 `t`（类型分布）—— 事实变化进 diff。
  - 覆盖面：语料里 29/305 个函数有事实（cls 12 / int 16 / str 1）；构建期开销实测 +0.10 s / 6.8%（8 个模块前端）。
  - **开发中踩到一个坑**：第一版不认识 `annassign` 的节点形状，抛异常后静默把 `functools` / `dataclasses` /
    `typing` 等 340 个函数变成回退（AOT 1450 -> 1110）—— 靠 20 模块基线快照才发现。
    修法两层：① 写入形状改成「凡 store 位置一律禁用 + 豁免被理解的那条赋值的**目标节点**」（不再逐形状点名）；
    ② 整个事实遍套 try/except。新增回归测试覆盖 7 种非常规写入形状。
  - 新增 7 项测试（int/str 累加器 / 已知类与别名 / 冲突无事实 / 动态形状无事实 / dump-load 往返 / explain 可见 / 七种写入形状）。
- **IR 有了结构护栏和第一个优化遍**：`ir.py` 补上 `span`（每个节点指回源码位置）、
  通用 `walk()`（**覆盖 `data` 里的子树** —— 解包目标 / `with` / dict 解包 / 推导式三元组；
  以前只看 `kids` 会漏掉一半节点）、`validate()`（kind / 字段 / kids 元数 / 语句表自检）与
  `dump()/load()`（IR 快照，给优化遍做单测与 diff）。
  新增 `compiler/optimize.py`：在**函数体**上做语义无损的语句级简化 —— 常量条件折叠
  （`if <常量>` / `while <假常量>`，后者保留 `else`）、`return`/`raise`/`break`/`continue` 之后的
  **不可达剪除**、恒真 `assert` 丢弃；**模块体不动**（driver 按语句下标对齐 fallback 与类插入点）。
  构建期常量折叠同时补全：一元 `-x` / `not x` / `~x`、常量比较（含链式）、`and`/`or` 短路、
  常量条件的三元表达式、纯字面量 f-string、位运算（`| ^ & << >>`），并给折叠加了**规模上限**
  （`2 ** 100000`、`1 << 10**9` 不折 —— 构建期不得爆炸）。
  **字符串拼接仍然不折**（`'ab' + 'c'` 的对象身份是 #448 已记录的取舍，`tests/test_string_formatting.py` 反向钉住）。
  实测：20 个标准库模块的 **AOT 函数集合与回退集合完全不变**（1450 / 26），生成的 C 体积全部下降
  （`fractions` −14.3 KB、`typing` −6.7 KB、`textwrap` −4.4 KB、`dataclasses` −3.3 KB、`enum` −2.7 KB）。
  新增 `tests/test_ir_optimize.py`（30 项：IR 工具 / 该折与不该折 / 剪枝边界 / golden 差分）。
- **项目更名为 `crft`（原 `cratix`）**：包名、CLI、`CRFT_*` 环境变量、`crft.toml`、缓存目录与内部符号统一改名。
  `cratix_loader` → `crft_loader`、`_cratix_*` → `_crft_*`、`cratix_bootstrap` → `crft_bootstrap`。
  旧缓存目录（`%LOCALAPPDATA%\cratix\...`）不再读取；旧 `cratix.toml` 不再自动识别，请改名为 `crft.toml`。

### 变更
- **把「优化路径覆盖率」量出来，并记下三条负结果**（本轮没有改行为）：
  - 15 个标准库模块 / 218 个函数：`METH_FASTCALL` 46.8%、`maybe_unbound` 11.9%、
    `local_types`（槽位快路径）5.0%、整数不装箱 3.7%、`str_safe` **0%**；
    整数流被挡原因 top：`赋值不是纯整数表达式` 2738、`只在逃逸位置使用` 358、`属性赋值目标` 249。
  - **负结果 1**：`str_safe` 补 `s += x` —— 1320 个函数里只从 0 变 2 个（`getopt`），不做。
  - **负结果 2**：`local_types` 复制传播（`q = p`）+ 未知赋值不清空 —— 10 个真实文件里槽位守卫 131→131、
    直调 39→39，一个都没多（合成微基准能到 1.35×，真实代码触发不了）；代码**已撤回**，只留注释说明。
  - **负结果 3**：整数流放宽赋值形状（`for`/解包/海象/属性/下标）会要求每条写入路径维护 tag 不变式 ——
    正是 #434 那类崩溃的成因，不做。
  - 这些写进 `docs/architecture.md` 的「已验证的负结果」表，避免以后重复投入。
- **新增 IR 指纹门 + 补上「常量折叠」的语料空白**：
  - `scripts/ir_fingerprint.py` 把 `tests/corpus/*.py` 里每个函数**优化后的 IR 形状**
    （节点数 / 节点种类 / 名字绑定 / 整数读 / 是否跑过常量传播）写进 `tests/golden/ir_fingerprint.json`
    （305 个函数、约 2100 行），默认比对、不一致就失败并打印**可读 diff**；`--write` 重新生成。
  - 为什么需要：折叠 / 语句简化 / 常量传播 / 站点过滤这些改动**不改语义**却会悄悄改变生成的 IR 与 C，
    以前只能靠盯输出或等基准数字变化。现在这类变化在评审里以 diff 出现。
  - **发现并补上一个语料空白**：整个语料里只有一处 `total + 2 + 3`（还不是可折叠形状），也就是
    **常量折叠从未被任何测试真正覆盖过**。新增 `fold_arith`（`2+3*4`、`1<<10-1`、`%`、`//`、`~`、
    常量比较 + `if True/False` + `while False`）进 `corpus_statements` 与差分用例。
  - 指纹门的「有牙」实证：关掉常量折叠 -> `fold_arith` 节点 37→61、binop 3→15；关掉常量传播 -> 4 个函数变化。
  - 新增 4 项测试（指纹一致 / 覆盖函数数不缩水 / 整数事实可见 / 门确实会报差异），并进快档名单。
- **修掉一个把整数优化「全模块关掉」的过度保守（覆盖率 7 倍）**：
  `inner_sites` / `lambda_captures` / `genexp_captures` 都是**模块级**表，而 codegen 里
  「有内嵌 def / lambda / 推导式就不做整数优化」的守卫是**按函数**成立的 ——
  以前整表传进去，于是**模块里任意一处内嵌函数，全模块的整数优化全被关掉**。
  现在按「这个函数体里的站点」过滤（`driver._own_sites`）后再传；lambda 保持整表（拿不到它的 AST 节点）。
  实测（15 个标准库模块 / 218 个函数）：整数优化函数数 **1 -> 3**（只修站点）**-> 8**（再叠加本轮新整数来源）。
  新增回归测试：模块里 A 有内嵌 def，**B 仍然保留**整数优化，A 自己仍然关掉。
- **整数来源扩展到 `ord()` / `abs()` / `min()` / `max()`**：
  - `ord(<名字>)`：运行时 `crft_ord_ll` 只认**内置精确 str 且长度 1**，其它情形返回 0 -> 走真内置（报错语义一致）；
  - `abs()` / `min(a, b)` / `max(a, b)`：实参必须是**整数事实**（整数局部或 int64 字面量），结果才保证是整数；
    `abs` 挡 `LLONG_MIN`（C 里取负是 UB），`min/max` 直接发三元式。
  - 实测：`for ch in text: t = t + ord(ch)`（40 万字符）**4.93×**（aot 4.6 ms vs 源码 22.6 ms）。
  - 新增 5 项测试（ord 是整数来源 / abs·minmax 要求整数实参 / C 发助手 / abs 挡 LLONG_MIN / 遮蔽 ord 不特化）。
- **条件上下文里的整数比较直接比 C 值**（`while i < n` 这类循环条件不再每轮造两个 PyLong）：
  - 两个操作数都是「整数事实」（int-safe 局部 或 int64 字面量）时，发
    `if (tag_a && tag_b) { r = (iv_a < iv_b); } else { 通用 RichCompareBool }` ——
    快路径**零分配**，慢路径才建对象（异常语义不变：未绑定仍抛 UnboundLocalError）。
  - 顺带补上「整数局部当条件」（`if x:`）：先看 tag 直接比 C 值，否则退回 `crft_truth`。
  - 实测（400k 次循环，同为本地界）：本地界的 `while i < n` **29.8×**（aot 1.1 ms vs 源码 33.0 ms）；
    同样循环但界是**形参**（不进整数流）只有 3.30× —— 正好隔离出这一条的价值（比较本身约 9×）。
  - 覆盖：抽查 15 个标准库模块 / 218 个函数，命中 10 处；基准语料里没有这种形状，
    所以套件分（GEO 1.48~1.55）在噪声内**看不出变化** —— 这条收益只在「本地界的整数循环」上兑现。
  - 新增 3 项测试（C 值比较确实发了 / 形参界仍是通用比较 / 整数局部当条件先看 tag）+ `int_while_bound` 语料。
- **类型化 IR 第一刀：整数事实落到 IR 上 + `len(局部名字)` 进整数流**：
  - `intflow` 判定「可以不装箱」的局部，现在会在它的每个**读**节点上标 `int_safe=True`
    （名字节点的字段表多了这个字段，`ir.validate()` / `ir.dump()` 都认）。
    **只标 True、不标 False** —— 读取方「有标注就用、没标注就按老规则」，缺标注不会改变行为。
  - `len(<局部名字>)` 现在是整数表达式：`total = total + len(items)` 这种累加器可以**全程不装箱**。
    运行时新助手 `crft_len_ll` 只认**内置精确类型**（str / list / tuple / dict / set / frozenset / bytes），
    子类或自定义对象返回 0 -> 走真内置 `len` 的装箱回退（重写 `__len__` 的子类实测返回它自己的值）。
    只收「名字」实参是**语义要求**：C 值路径判不可用时会重算一遍装箱版本，实参有副作用就会被算两次。
  - `crft explain --ir` 多一列 `整数读=N`（该函数里带 `int_safe` 标注的读节点数）。
  - 实测：`loop_len`（20000 次 `total += len(chunks)`）**1.54×**（之前这类累加器根本进不了整数流）；
    编译级差分 0 mismatch（精确类型 / 空容器 / list 子类重写 `__len__` / 遮蔽 `len` / 无 `__len__` 的 TypeError 一致性）。
  - 新增 6 项测试（len(名字) 收 / len(属性)·len(调用) 不收 / IR 标注 / 结构仍合法 / C 用助手 / 遮蔽不特化 + --ir 计数）。
- **`crft explain --ir`：把优化后的 IR 摊开给人看**（IR 从「内部结构」变成「可观测对象」）：
  对每个 AOT 函数打印/输出节点数、节点种类分布、**名字绑定分布**（local / cell / global / builtin / comp）
  以及优化遍是否命中（propagated / validated）。数据来自 `FunctionGen.body`（**优化之后**的 IR）与 `ir_stats`。
  `--json` 下多一个 `ir[]` 字段，**不带 `--ir` 时该字段不出现**（不给 CI 的 JSON 契约加噪声）。
  **类方法也在内**（方法不在 `mc.functions`，要去 `mc.classes[*]["methods"]` 取，否则只会列出模块级函数）。
  开发中抓到自己一个**变量遮蔽**：内层用 `label` 当绑定种类，外层 `label` 是函数名 —— 结果 16 个函数全叫 `local`/`comp`，
  而「行结构」断言照样通过。除了改对，还补了一项**名字必须是函数名**的回归断言（结构断言抓不到这类错）。
  新增 4 项测试，README 命令表与 `explain --json` 字段说明同步。
- **IR 优化遍收成一个入口 + 结构自检闸**：
  - `optimize.optimize_body(body, gen)` 统一跑「名字绑定标注 -> 局部常量传播」，
    统计写进 `gen.ir_stats`（annotated / propagated / validated），以后接诊断就有数据源了；
  - **`CRFT_IR_VALIDATE=1`**：每个函数优化完就地跑 `ir.validate()`（kind / 字段 / kids 元数 /
    语句表形态）。形状不对就让**该函数回退**并把「IR 校验失败：…」写进报告与 `crft explain` ——
    以前这类错误要等 codegen 里以 IndexError 或静默错位的形式炸出来。默认关（零开销）。
  - **实测（全量扫一遍，开关打开）**：642 个标准库模块 + pip，AOT **15013 / 回退 453**、pip **4219 / 300**、
    崩溃 0 —— 与开关关闭时**一字不差**，说明优化遍在 1.9 万个函数上没有产出一个坏 IR。
  - 新增 3 项测试：统计入账 / 开关打开时确实校验 / **注入坏 IR 时确实回退**（闸不是摆设）。
- **临时量开始复用 + 操作数用完即放**（C 体积再降一大截）：
  - **复用**：`new_tmp()` 现在优先回收「被显式置 NULL」的槽位。安全性靠 **epoch** ——
    任何 `{` / `}` 都让「槽位为空」的证明作废（另一支可能没走到释放点），所以只在同一个 C 块内复用；
    回收站是 LIFO，天然贴近「刚用完就复用」。
  - **用完即放**：二元 / 一元运算的操作数在结果拿到手后立刻 DECREF 并交出槽位
    （以前它们要活到函数出口，既抬高峰值引用，也占着槽位不能复用）。
  - 实测 C 体积（20 个 stdlib 模块对比基线）：`re/_parser` −97 KB、`random` −72 KB、`pprint` −56 KB、
    `fractions` −56 KB、`csv` −40 KB、`getopt` −22 KB；临时量声明数 −10~20%。
  - **回退过一条**：调用实参也即时 DECREF（vectorcall 是借用语义）会让 C 反而变大（每个实参 +2 行，
    复用省下的不够抵消）—— 已撤回并写进代码注释，免得以后重复试。
  - 验证：`test_no_leak`（6 形态 × 20000 轮）、`test_repeat_calls`、8 套编译级差分（语句 / 异常 /
    异常清理 / 类 / 闭包 / 迭代 / 字符串 / 内建方法）、覆盖率扫描（0 崩溃）全绿；
    新增 `temp_reuse_mix` 语料（直线 + 循环 + 双分支混排）进 `op_statements` 差分。
- **不再发「静态就能判定用不上」的脚手架**（C 体积大降）：
  - 没有 `else` 的 `if` 不再发空块（每个 if 省 2 行）；
  - 循环体里**没压过帧**（没有 try / with / finally）时，`break` / `continue` 不再发退栈段
    （原来每个 break 发 8 行 `while (crft_try_n > depth)`，运行期也是一次白判）；
  - 整个函数**一次都没压过帧**时，函数级 `crft_unwind` 退栈段直接不发（约 12 行/函数）。
  判定全部是编译期可回答的（帧计数在 `begin_loop` 处快照，break/continue 处比对）。
  实测 C 体积（20 个 stdlib 模块对比基线）：`re/_parser` −65 KB、`random` −47 KB、`fractions` −46 KB、
  `pprint` −36 KB、`csv` −24 KB；`tests/corpus/corpus_basic.py` 也从 1806 行降到更小。
  编译级差分：`break`/`continue` 在「无帧循环 / try 内 / with 内 / while / return 在 with 里」
  5 类形态 × 多个 n 全部与源码一致；异常/异常清理/语句/迭代四套编译级差分 + 覆盖率扫描跑通。
- **局部常量传播**（IR 的第一个数据流变换）：新增 `optimize.propagate_constants()`，在函数体内按语句顺序
  维护「普通局部 -> 常量」，把赋值之后、下一次赋值之前的**读**直接换成常量，并**重新折叠** ——
  于是 `x = 10` + `if x > 5:` 会一路塌成只剩命中分支，`s = 'prefix'` + `s + y` 里的 `s` 变成常量。
  **安全边界**（都写在 docstring 里）：只传播 `binding == local` 且不在 cell / closure / `del` 集合里的名字、
  只替换 load、**不进嵌套作用域**（函数 / 类 / lambda / 推导式）、语句子树里出现任何赋值就整条失效；
  身份由「同一常量池条目」保证（`x = 1000; y = x` 之后 `y is x` 仍为真，实测）。
  预扫与 `annotate_bindings` 合并（同一次遍历顺手收集证据），只有真出现「局部 = 常量」的函数才跑 ——
  **前端成本约 4%**（编译期；真实构建里 cl.exe 占大头，折算约 0.1%），实测 C 体积再降 0.4~1.5 KB/模块。
  差分：20 组（身份 / 分支赋值 / 复合赋值 / 循环携带 / `del` / 折叠分支 / 嵌套作用域）与源码逐值一致；
  新增 7 项 IR 测试 + 语句与随机程序两套编译级差分跑通。
- **条件上下文补全：链式比较与成员判断也不再物化 bool**（`if a < b < c:` / `if k in d:` / `if k not in d:`）：
  单比较保持**最短形态**（`RichCompareBool` 直接当条件，`is` 走指针比较，`in` 走 `PySequence_Contains`）；
  链式比较才用共享的 `failed` 标志（逐对短路，中间值只求值一次）；值上下文（`return a < b < c`）照旧产出 bool 对象。
  实测：链式 / `is` 链 / 成员判断（list / tuple / str / dict / set / range 六种容器）/ 链中抛 `TypeError` /
  `while 0 < n < limit` 共 100+ 组与源码逐值一致（含异常类型）。
  顺带记录一条**回退掉的尝试**：把单比较也并入 `failed` 那套统一形态，C 反而变大（`fractions` +5.5 KB、`random` +4.7 KB）——
  `failed` 是给链式短路用的，单比较套上它只有开销；已恢复最短形态，最终 C 比上一版更小。
- **条件上下文不再物化 True/False 对象**（`if` / `while` / `assert` / 三元表达式 / 推导式过滤）：
  新增 `FunctionGen.emit_condition()` —— 常量条件直接给 0/1（`while True:` 因此真的变成 `while (1)`，
  连常量池引用都省了）、单比较走 `PyObject_RichCompareBool` 的 int（`is` / `is not` 走指针比较）、
  `not x` 直接取反、`and` / `or` 短路成嵌套 `if` 且**各操作数仍按条件求值**；其它形态退回
  `emit_expr + crft_truth`。**值上下文不变**（`return a < b` 仍产出 bool 对象，`True is True` 语义不受影响）。
  实测：条件矩阵（int / float / str / None / 容器 / `is` / `not` / `and` / `or` 的短路副作用 / 三元 /
  `assert` 通过与失败 / 推导式过滤 / `while` 累加）与源码逐值一致。
  **差分矩阵在落地前抓到我写错的一条**：`or` 全假时条件返回 1（走到底的分支照搬了 `and` 的语义）；
  已修，并把条件上下文补进 `tests/corpus/corpus_operators.py`（`cond_and` / `cond_or` / `cond_not`）——
  那是 `test_29_operators_differential` 的差分语料，`or` 两个都假从此有覆盖。
- **`name` 节点带 `binding` 了**（IR 的第一份静态事实）：新增 `optimize.annotate_bindings()`，
  在 `FunctionGen` 构造时给每个 `name` 打 `local` / `cell` / `global` / `builtin` / `comp`
  （推导式按 Python 语义单独成层：**最外层 iterable 在外层作用域求值**，其余在推导式作用域）。
  codegen 的内建快路径（`len` / `range` / `enumerate` / 零参 `super()`）现在读这个标注，
  原来的字符串判断只作回退 —— 两套判断叠加，标注只会更保守，不会改语义。
  实测（`python scripts/check_coverage.py`，与 `git worktree` 出来的 HEAD 逐项对比）：
  **标准库 640/642、函数 AOT 15011 / 回退 455；pip 396/404、函数 AOT 4218 / 回退 301；崩溃 0 —— 与改动前一字不差**。
  新增 4 项测试（标注齐全 / local-global / 推导式作用域 / 闭包 cell）。

### 修复
- **模块级同名绑定也进"内建遮蔽"判定**（第一份模块符号表）：driver 现在把 `module_bindings()` 交给
  每个 `FunctionGen`（模块级函数 / 类方法 / lambda / 嵌套 def / 模块体），于是
  `len = my_len` + `def f(xs): return len(xs)` 不再被翻成 `PyObject_Length`（编译后实测返回自己的结果）。
  同一份符号表还修掉 `def m(self, super): return super()` —— 零参 `super()` 的改写现在也认遮蔽。
  新增 3 项测试（模块级遮蔽 / `while` 常量条件 / `super` 遮蔽）。
- **`while <真值常量>` 不再每轮求值 + 判真**：`while True:` 现在直接生成 `while (1)`，
  每轮省一次常量池引用 + 一次 `crft_truth`；常量**假**条件仍保留判定（模块体不经过优化遍，`while 0:` 得按原样走）。
- **内建快路径现在认绑定，不再只认名字**（三处**静默错值**，编译成 .pyd 后实测）：
  - `def f(len, xs): return len(xs)` —— 参数遮蔽 `len` 却仍被直译成 `PyObject_Length`，返回 `2` 而不是 `fp(xs)`；
  - `def f(range, n): for i in range(n)` —— 局部遮蔽 `range` 仍走区间快路径，**那个 `range` 根本没被调用**；
  - `for i in range(*t)` —— 快路径不排除星号解包，生成 `range(t)`，运行期报 `tuple cannot be interpreted as an integer`。
  现在快路径统一走 `FunctionGen.name_is_shadowed()`（参数/局部/cell/闭包/推导式/`del` 过）判断，
  `range`/`enumerate` 同时拒绝 `*args`；`len`/`range`/`enumerate` 在**不遮蔽**时仍走快路径（有正向对照测试）。
  （模块级同名绑定当时还查不到 —— 本轮已补上，见下一条。）
  新增 `tests/test_ir_optimize.py::BuiltinShadowingTest`（5 项，正向 + 反向）。
- **`s[2:]` 这类"缺省上界"的常量切片终于走快路径**：IR 里 `upper` 是 `None`（表示"到结尾"），
  而 `_const_slice` 先判 `stop is None` 再赋哨兵 → 永远提前返回，后面的 clamp 是**死代码**。
  现在缺省上界直接换成哨兵（发射处 clamp 到实际长度），`s[2:]` / `s[:2]` / `s[-3:]` 都走
  `PyUnicode_Substring`；`s[:]` 仍保持"返回同一对象"的 CPython 行为（`PyUnicode_Substring` 的快路径）。
  实测：10 种切片形态 × 7 个字符串（含 Unicode / emoji）与 CPython 逐值一致，`s[::2]` 仍走通用路径。
- **并发 `doctor` 的 stub 编译互踩**：`%TEMP%\crft_doctor_stub` 是跨进程共享的增量缓存，
  4 路并行门禁下多个 `doctor` 会同时往同一目录写 `cl` 的 `.obj/.exe`，表现为
  `stub 可编译 -> 命令失败（退出码 1）`。现在用阻塞式文件锁（`O_CREAT|O_EXCL`，带陈旧锁清理）串行化，
  缓存仍然复用；冷缓存下并发跑两个 `doctor` 已验证都退出 0。
- **`rc.exe` 找不到时给可执行的错误**（#471）：构建总是要编 `.rc`（清单 + 版本资源），而 `rc.exe` 不在 vcvars 的默认搜索路径里 ——
  以前只会在 cmd 里冒一句「rc 不是内部或外部命令」。现在编 stub 前**先定位** `rc.exe`，缺了就报
  「找不到 rc.exe（Windows SDK 的 Resource Compiler）…装 Build Tools 时勾上 Windows SDK」；`crft doctor` 也加了这一条。
  新增 `tests/test_rc_preflight.py`（能找到 + 缺了时消息可执行）。
- **钉住产物的 PE 子系统**（#470）：`console = true` -> 3（控制台）、`false` -> 2（GUI），并验 GUI 产物能启动。
  这条以前只在门禁的 hello（控制台）里被间接覆盖；而 `/SUBSYSTEM` 必须走 `/link`、manifest 又碰了同一段链接命令，
  所以两种子系统都直接读 PE 头断言。新增 `tests/e2e/test_console_subsystem.py`。
- **严格 AOT 失败时直接列出"哪个函数回退了、为什么"**（#466）：以前只说个数，然后打一行**空 `__init__.py`** 的噪声
  `包名 -> 没有可 AOT 化的函数`，用户还得再跑一次 `crft explain`。现在直接把回退函数名 + 原因打出来（最多 10 条，白名单放行跳过），
  空的 `__init__.py` 不再进失败列表。新增 `tests/e2e/test_strict_aot_message.py`。
- **内层带注解的函数也能被 `singledispatch.register` 收**（#463）：与模块级那条路共用 `_crft_make_annotate` ✅，
  在闭包工厂路径上设 `__annotate__` ✅（只设**可调用**对象 ✅，拿不准就不设 ✅，避免 `TypeError` ✅）；
  同时把**返回值注解**也放进 `__annotations__` ✅（`annotationlib.get_annotations()` 里键是 `"return"` ✅）。
  `tests/test_annotations_readable.py` 扩到 4 组（模块级 ✅ / 内层 ✅ 各两类 ✅）。
- **重名 def 与装饰器的回退条件收窄**（#462）：上轮按"有重名 def **且** 有模块级装饰器"整模块回退 ✅，
  条件过宽 ✅。实测坐实真正的坏法 ✅：**被装饰的那个名字本身重名**时 ✅，它的 `def` 语句会在模块体里**重新安装裸函数** ✅、
  把装饰器版本覆盖掉 ✅（`conv` 变回 `builtin_function_or_method` ✅）。现在只在**重名名字与被装饰名字相交**时回退 ✅。
- **重名 def + 模块级装饰器时改为整模块回退**（#461）：重名 def 走"源码位置 exec" ✅，而带装饰器的 def（`@conv.register`）
  在 exec 时就要用已装饰的 `conv` ✅ —— 模块级装饰器安装块是**统一**放在模块体之前的 ✅，于是报 `Invalid first argument to register()` ✅。
  先保证语义正确 ✅（整模块按源码执行 ✅），按源码位置插入装饰器安装留作下一轮 ✅。新增 `tests/test_decorator_order.py` ✅。
- **`functools.singledispatch.register(func)` 现在可用**（#460）：根因是 3.14 起 `annotationlib.get_annotations()`
  **优先读 PEP 649 的 `__annotate__`** ✅，只设 `__annotations__` 不够 ✅。现在**模块级被装饰的函数**在应用装饰器**之前**
  就把两者都设好（`__annotations__` 存求值后的真值 ✅、`__annotate__` 由 `_crft_make_annotate` 生成 ✅）。
  新增 `tests/test_annotations_readable.py` ✅（`register(func)` ✅ / `__annotations__` ✅ / `annotationlib.get_annotations` ✅）。
  内层带注解的函数与「一个 `register` 挂多个注解函数」的顺序问题**仍未做** ✅（#461 ✅，`docs/limitations.md` 有写 ✅）。
- **内层函数的 `inspect.signature` 现在带默认值**（#459）：以前 `__signature__` 只拼参数**名字** ✅ ——
  `inspect.signature(helper)` 看不到 `extra=base` ✅。默认值本来就在 def 语句处求值后住在该函数专属的 cells 字典里 ✅，
  现在把"参数名 -> cells 键"传进工厂 ✅，直接取回来当 `Parameter.default` ✅。新增 `tests/test_closure_signature.py` ✅。
- **产物路径超过 MAX_PATH 时立刻停**（#457）：以前只警告 ✅ -> 继续让 MSVC 在长路径工作目录里编 stub ✅，
  报出一句不相干的 `The current directory is invalid.` ✅（要等 20 多秒 ✅）。现在 **0.4 s** 就中止 ✅，
  并打印产物路径 + 两条可执行建议（挪短路径 ✅ / 缩短 name、version ✅）。新增 `tests/test_long_path_guard.py`（进快档 ✅）。
- **整数优化变量未绑定时读到 `0`**（#454）：整数优化把值住在 C 变量里 ✅，`ib` 为假时读的是对象槽 ✅ ——
  槽是 NULL 时会读到 `iv` 的初值 ✅（或直接崩 ✅）而不是抛 `UnboundLocalError` ✅。现在这条读路径**先查槽** ✅；
  装箱局部的 `+=` 也补了同样的检查 ✅（`count += 1` 而 `count` 从没赋过值 ✅ -> 以前访问违例 ✅）。
  新增 `tests/test_int_optimized_unbound.py`（条件赋值后 `+=` ✅ 真/假两支 ✅、空循环变量 ✅、确定绑定快路径 ✅、自赋值 ✅）。
- **读「从未赋值」的局部变量**（#451，随机 fuzz 抓到）：以前只有「这个变量**被 `del` 过**」才查 NULL ✅ ->
  `value = value` / `return value` / `value += 1` 这类**读未绑定局部**的写法会拿 NULL 往下走 ✅：
  轻则**静默给出错值** ✅（fuzz 里 `f2`/`f4` 直接返回值而不是抛异常 ✅）、重则**访问违例** ✅（`value += 1`）。
  现在**读局部前一律查 NULL** ✅，抛与 CPython 一致的 `UnboundLocalError` ✅（复合赋值那条路径也补上了 ✅）。
  代价：每次局部读多一个可预测分支 ✅，几何平均 1.51× → **1.47×** ✅（下一步按数据流只给「可能未绑定」的名字加 ✅）。
- **类体里多个 `del` 生成重复声明**（#442）：`crft_dk` 声明在循环外 ✅ -> `del a` 与 `del b, c` 同时出现就 `error C2374: 重定义` ✅
  （连标准库 `dataclasses` 都因此编不过 ✅）。现在每个 `del` 名字各自一个块 ✅。
  新增 `tests/test_class_body_del.py` ✅、`tests/test_metaclass_semantics.py`（自定义元类四个钩子 ✅，与源码逐字段一致 ✅）。
- **超出 int64 的整数常量让 C 编译失败**（#436）：`2 ** 200` 以前生成 `PyLong_FromLongLong(16069...376)` ✅ -> `error C2177: 常量太大` ✅；
  现在超出 int64 走 `PyLong_FromString`（任意精度）✅。
- **lambda 的默认值不是常量时被丢掉**（#437）：默认值在定义处求值 ✅，而我们生成的是模块级函数 ✅ -> 看不见局部变量 ✅
  -> 调用报 `missing required argument` ✅。语义优先：这类 lambda 不 AOT ✅（外层函数回退 ✅）。
  新增 `tests/test_shape_matrix.py`：37 种语句形态一起跑 ✅，既比结果也兜崩溃 ✅。
- **`**=` 生成成两个参数的调用**（#433）：`PyNumber_InPlacePower` 是**三参**（base, exp, mod），以前按两参生成 ✅ -> C2198 编译失败 ✅；
  三处复合赋值调用点都补上了 `Py_None` ✅。
- **链式赋值 `a = b = v` 直接崩**（#435）：`emit_assign` 会**接管** value 的所有权并置 NULL，循环赋第二个目标时拿到 NULL ✅ -> 访问违例 ✅；
  现在每个目标各拿自己一份引用（独立临时变量）✅；链式赋值的目标也不再走整数优化（写入路径没维护 tag 不变式）✅。
  新增 `tests/test_assignment_semantics.py` 覆盖链式 / 复合 / 属性与下标复合 / 注解 / 海象 / del / 循环计数器 ✅。
- **P0 已定位并修好：`count += 1` 直接读整数优化变量的对象槽**（#431 / #432）：只住 C 值的变量对象槽是 NULL，
  `PyNumber_InPlaceAdd(v_count, ...)` 于是拿 NULL 去算 -> 访问违例。现在先**物化**成对象再算、算完写回对象槽并清 tag；
  上一轮的"while 体内不启用整数优化"的临时规避随之撤销（优化回来了，崩溃不回来）。
  新增 `tests/test_while_loop_semantics.py` 锁定 7 种形态（普通 / else / break 跳过 else / continue / 对象判定 / 嵌套）。
- **解包文案带上实际个数**（#428）：`too many values to unpack (expected 2, got 3)` ✅（以前只说 expected ✅）；
  类体内的解包赋值同样区分"过多/过少" ✅。新增 `tests/test_error_semantics.py` 钉住 19 条常见错误路径的**类型 + 文案** ✅。
- **多余的位置参数不再被静默忽略**（#427）：`def f(a, b)` 被 `f(1, 2, 3)` 调用时，AOT 以前直接算出 3 ✅（源码报
  `TypeError: f() takes 2 positional arguments but 3 were given` ✅）。现在四种参数错误都与 CPython 同类型同文案：多余位置参数 ✅、
  未知关键字（`got an unexpected keyword argument 'c'` ✅）、位置-only 参数按关键字传 ✅、同一参数既按位置又按关键字传 ✅（`got multiple values for argument 'a'`）✅。
- **换空缓存（= 换机器）也字节一致了**（#424）：标准库被复制到每进程唯一的临时目录里编译，`co_filename` 带着
  `<key>.tmp.<pid>.<time_ns>`，于是"两份空缓存构建出的整包 sha256 不同"。现在编译完统一把 `.pyc` 里的路径换成
  `<stdlib>/<相对路径>`（含嵌套 code），并把 code 里的字符串驻留规范化；e2e 用**两份空缓存各跑两次**钉住（四次 sha256 全等）。
- **修好"第一次构建与之后几次字节不同"**（#423）：`marshal` 对重复出现的字符串写引用（`TYPE_STRINGREF`）✅，
  而"两个等值字符串是不是同一个对象"取决于上一次构建留下的驻留状态 ✅ -> `meta.marshal` 编成 10536 / 10554 两种字节 ✅，整包 sha256 跟着变 ✅。
  现在 `marshal.dumps(_canonical_manifest(manifest))` 先递归 `sys.intern` 所有字符串 ✅，同输入同字节 ✅（新增 e2e 钉住 ✅）。
- **带注解的内层 def 也走闭包工厂**（#415）：以前会给裸 C 函数设 `__annotations__` -> `AttributeError`；现在有注解就包装成普通函数对象。
- **`<外层函数>.<locals>.<类>` 的 `__qualname__`**：内联类工厂以前把类名暴露成 `_crft_cls_factory_0.<locals>.Point`，`@dataclass` 的 `__repr__` 直接把这个内部名打给用户；现在建类时显式设回源码的 qualname。
- **缺参数的错误文案与 CPython 对齐**：从 `crft: missing required argument: a` 变成 `f() missing 1 required positional argument: 'a'`。
- **闭包函数带 `__signature__`**（#414）：`inspect.signature(add)` 在 AOT 里以前是 `(*args, **kwargs)`，现在按源码形参给出 `(a, b)`
  （默认值还没带上）；`functools.singledispatch` 的 `register(func)` 仍走回退（它要 PEP 649 的 `__annotate__`）。
- **内层 `def` 的形参注解保真**（#413）：嵌套 def 生成的函数对象现在带 `__annotations__`（在定义处用定义作用域的局部求值，与源码一致）。
  这让 `typing.get_type_hints` 这类代码能看到真实注解；`functools.singledispatch.register(func)` 还要求**签名**，仍走回退（已记）。
- **内层 def 支持"表达式装饰器"**（#412）：以前只支持单个标识符，`@functools.wraps(fn)` / `@describe.register` 这类调用/属性表达式会整函数回退；
  现在把当前作用域的局部 + cell 构成字典当 locals 求值装饰器表达式 —— 装饰器 gap 组的**回退清零**。
- **闭包函数带 `__name__` / `__doc__`**：工厂给包装函数设公开名与文档；有装饰器但**没有捕获**的内层 def 也走工厂（`_crft_make_closure0`），
  这样 `functools.wraps` 抄到的是真名字/真文档（`op_wraps_metadata` 从 gap 转正）。
- **装饰后的函数带上 docstring**（#411）：装饰器跳板是 `PyRun_String` 建的、`__doc__` 为 None，`functools.wraps` 会把 None 抄给包装函数；
  现在按 `func_meta` 显式写 `__doc__` —— `add.__doc__` 从 None 变回源码里的「两数相加。」。
- **闭包函数有了"真函数对象"的外形**（#410）：带捕获的内层 `def` 以前用 `functools.partial`（不接受属性，`functools.wraps` 会 `AttributeError`），
  现在用运行期闭包工厂包成普通函数对象 —— `functools.wraps` 能正常写 `__name__`/`__doc__`。
- **装饰后的函数用公开名字**：模块级装饰器走的是 `_crft_dtb_<name>` 跳板，以前 `functools.wraps` 会把这个内部名抄进 `__name__`；现在显式设回 `__name__`/`__qualname__`。
- **内层 `def` 上的装饰器不再被丢掉**（#409）：嵌套 def 生成后按逆序应用装饰器（局部 / cell / 全局三种取值路径）；
  "简单标识符"装饰器（含 `@first @second` 叠加）现在真 AOT 且与源码一致；**调用/属性形式的表达式**（`@functools.wraps(fn)`、`@describe.register`）
  显式 `Unsupported` 回退（语义正确、只是没加速），不再"悄悄丢掉装饰器"。
- **嵌套 `try` 的 case 错位修好了**（#407，填 #405 的坑）：`try_id` 是 `len(try_blocks)`，以前**先生成 handler 体、后**把自己登记，
  handler 里的嵌套 try 会先登记 -> 外层拿到 id+1 -> `switch` 的 case 内容错位（外层 handler 的语句跑进嵌套 case，局部变量读到 NULL）。
  现在**先占位发号、再回填 handler 体**，case 顺序与源码一致；#406 的回退撤销，那 157 个函数重新 AOT。
- **`except` 里嵌套 `try`/`with` 暂时回退源码**（#405）：现在的实现把 handler 体先攒成行列表、再在分派块里发射，
  嵌套 try 会让"嵌套 handler 体"排到"嵌套 try 之前的语句"前面 -> 那些语句赋的局部变量读到 NULL（语义错误）。
  先整体回退（语义 100% 正确），等发射顺序修好再放开；`tests/test_exception_context_gap.py` 两个用例因此转正。
- `tests/test_differential_fuzz_exceptions_cleanup.py` 的 `fallback` 断言收紧为"只能是 `op_raise_from_none`"（就是上面那个形状）。
- **`__slots__` 生效后暴露的一个真 bug（未修，记 ROADMAP #405）**：`except` 里、**嵌套 try 之前**赋的局部变量，
  在内层 handler 里读到 `<NULL>`（源码是正常值）—— 生成的 C 里"读 `v_before`"排在"写 `v_before`"之前，
  嵌套 handler 体被提前发射。这也是 #404 遗留的"两层嵌套 `__context__` 还不对"的**同一个根因**。
- **handler 把异常状态交给解释器了**（#404）：命中 `except` 时用 `PyErr_SetExcInfo` 设**完整三元组**、出 handler 时恢复。
  于是 `except` 里 `sys.exc_info()` 的 kind/value 与源码一致，`except` 里抛新异常会**自动**补 `__context__`，
  `raise X from None` 的 `__suppress_context__` 也正确（traceback 仍无帧 —— 已知限制 #205）。
- **`__slots__` 生效了**（#399）：字面量 `__slots__ = (...)` 的类不再挂托管字典（同时省掉 `__dict__` 访问器与 visit/clear 里的字典调用），
  于是 `obj.undeclared = 1` 与 CPython 一样报 `AttributeError`，`hasattr(obj, "__dict__")` 为 False；非字面量形态保持旧行为（宁可宽松不误伤）。
- **C 编译偶发 `OSError` 重试一次**（#402）：并行构建时 Windows 偶尔在写 `.obj`/`.pyd` 瞬间拿到
  `[Errno 22] Invalid argument`，直接判"C 编译失败"会让 `--strict-aot` 把整次构建判红；现在只重试一次，其它异常照旧回退。
- **函数内 `import` 与嵌套 `class` 名字算"已绑定"**（#400）：类工厂判定"晚绑定"时旧口径只认 `Name` 的 Store，
  `def f(): import abc; class Shape(abc.ABC): ...; class Square(Shape): ...` 会生成 cells 查找 -> `KeyError`；现在 `import`/`import from` 与**嵌套 def/class 的名字**都算已绑定。
- **`__eq__` 无 `__hash__` 的类不可哈希**：`PyType_FromSpec` + 建类后挂方法不会走 `type.__new__` 的规则，现在显式补 `__hash__ = None`（`__eq__` 被 `del` 的情况也照顾到）。
- **`explain --json` 补上报告同名别名**：同时输出 `functions_aot` / `functions_fallback`（与 `report.json` 一致），旧的 `aot` / `fallback` 保留兼容；`docs/architecture.md` 记明推荐用哪套。
- **类体里绑定过的名字不再做结构体槽位**（`@dataclass` 默认值字段的两种视图）：类创建时类体绑定（`length: int = -1`）会覆盖 `PyMemberDef` 描述符，于是 Python 层读写走实例字典、AOT 快路径读结构体槽位 —— 同一个对象两个值。现在这类字段一律走实例字典（与 CPython 一致）。
- **槽位读不到就回退属性协议**（`@dataclass` + `__post_init__` 报 `AttributeError: crft: unset slot`）：实例槽为空时以前直接报错，现在先走 `PyObject_GetAttr`（类属性/实例字典兜底），与 Python 语义一致。
- **字面量里的星号解包**（`[0, *first, 9]` / `(*first, 9)` / `[*"ab"]` / `{*a}`）：以前把被解包对象**整个当元素**塞进去（`[0, [1, 2], 9]`）；现在列表/元组用 `PyList_Extend` + `PyList_AsTuple`、集合用 `set.update`（`PySet_Update` 不是 C API）。
- **类在函数里 + 方法返回闭包**（差分 fuzz 逮到）：类体里自己绑定的名字（如方法里的 `def get()`）以前被当成"外层闭包捕获"，工厂源码把 `return get` 改写成 `_crft_cells['get']` -> 运行期 `KeyError: 'get'`。
- **嵌套 def 的默认值**（同一个 fuzz 连带逮到）：① 非字面量默认值（`for i in ...: def make(i=i)`）被当成内层参数自引用 -> `PyNumber_Multiply(NULL, 2)` **访问违例**；② 字面量默认值因为隐藏首参 `_crft_cells` 导致 `defaults` 整表错位 -> `TypeError: missing required argument`。现在 ① 外层函数整函数回退（正确性优先）② 默认值右对齐。
- **`raise X from Y` 没设置 `__cause__`**（差分模糊测试逮到）：以前只把 X 抛出去，异常链断掉（`e.__cause__` 恒为 None、`__suppress_context__` 也没设）；现在按 CPython 语义设置 cause（类自动实例化、`from None` 只压上下文）。
- **模块级控制流 def 里的嵌套 def**：`if cond: def f(): def g(): ...` 以前漏登记（「嵌套定义（未登记）」整条回退）；现在先把这些 def 收进 owner 队列。

- **`__package__` 缺失**：模块字典以前没有它，回退函数里的相对导入（`from . import helper`）报
  「相对导入没有包上下文」；现在模块初始化时按模块名写入父包（顶层模块为空串）。
- **辅助命名空间泄漏**：`crft_helper_ns` 是我们自己 new 的字典，模块释放时以前只置 NULL（泄漏 + 收尾期循环）；
  现在 `Py_CLEAR` 正常释放。生成器/生成器表达式/类工厂的辅助函数都住在这里。
- **AOT 类实例状态三连修**（`dataclasses` / `copy` / `__dict__` e2e 抓出来的）：
  1. 带值注解（`y: int = 0`）以前不进 `__annotations__` -> `dataclasses` 少了字段；
  2. `PyType_FromSpec` 自动塞进类字典的 `__init__` slot wrapper 让 `dataclasses` 以为已定义 -> 不生成 `__init__`；
  3. 实例没有 `__dict__` 属性 -> `copy`/`pickle` 的 `obj.__dict__.update(state)` 直接 AttributeError。
  另外把「调用 `__init__`」从 `tp_new` 移进 `tp_init`（`cls.__new__(cls)` 不再误调构造器），
  并在 MRO 的 `tp_dict` 里找 `__init__`（不碰 object 的 slot wrapper，避免无限递归）。
- **AOT 类协议补齐**（protocols e2e 抓出来的）：
  1. `typing.NamedTuple` 看不到注解 -> `_fields` 为空；现在建类前把注解放进**元类命名空间**；
  2. 抽象基类能直接实例化（方法建类后才挂，`ABCMeta` 看不到 `@abstractmethod`）；
     挂完方法后调 `_abc._abc_init` 重算 `__abstractmethods__`；
  3. 我们自己的 `tp_new` 补上抽象类检查（`Py_TPFLAGS_IS_ABSTRACT` -> TypeError）；
  4. AOT 实例不支持 `weakref`：类型加 `Py_TPFLAGS_MANAGED_WEAKREF`。
- **AOT 类钩子补齐**（hooks e2e 抓出来的）：
  1. `__set_name__` 从不调用（属性/方法都是建类后才挂）-> 建完类按类字典补调 `__set_name__(owner, name)`；
  2. `__init_subclass__` / `__class_getitem__` 没按 CPython 隐式包 classmethod -> `class C(Base, tag=...)`
     报「unbound method ... needs an argument」；现在包成 classmethod（原生描述符要先取裸 `PyCFunction`）；
  3. 零参 `super()` 在 `cls` 首参的方法里没被改写成 `super(本类, cls)`（依赖参数顺序判断，不可靠）-> 改成看名字。
- **类属性被静默写成 `None`**：`class C: X = (1, 2)` / `__match_args__ = ("x", "y")` / `codec = _codecs.lookup(...)`
  以前一律 `const_expr(ir.get("value"))` -> 非 const 节点取不到 value -> 属性变 `None`（产物语义错）。
  现在：常量容器（元组/列表/集合）生成常量表达式；其他表达式建类时按源码求值；
  引用类作用域名字 / 枚举类 / 类体有 import 的仍整类源码回退（语义正确，AOT 比例 0.965 -> 0.952）。

### 改进
- **`meta.marshal` 快路径**：载荷除 `meta.json` 再写一份 `meta.marshal`，引导用内建 `marshal` 读取（旧产物自动回退 JSON）；省掉 `import json` 的 43 ms，引导内部 47 ms -> **3.7 ms**，hello 进程启动 ~222 ms -> **~172 ms**。
- **引导层去掉 `zipfile`**：手写极简 zip 读取（中央目录 + `zlib`，支持 stored/deflate/自解压前缀），`import zipfile` 的 56 ms 归零；hello 进程启动 **276 ms -> ~222 ms**（引导内部 107 ms -> ~47 ms）。
- **常量切片与精确 list 索引直译**：`s[:2]` -> `PyUnicode_Substring`（负索引/越界按 Python 语义 clamp）、`lst[i]` -> `PyList_GET_ITEM`（负索引 + IndexError）；基准 `build_records` 1.19x -> **1.41x**，GEO **1.50x**。
- **零参直调共享空元组**：`crft_empty_args()`（借用引用，AOT 绑定不保存 args）；省掉每次 `PyTuple_New(0)`。
- **单参直调复用元组**：每个调用点一个静态元组（AOT 目标绑定立即 INCREF，不会把元组存下来），省掉每次 `PyTuple_New`；基准 `self_calls` 1.11x -> **1.29x**，GEO **1.47–1.52x**。
- **`for k, v in d.items()` 直译**：精确 dict 走 `PyDict_Next`（省掉 items 视图 + 每轮元组），尺寸变化抛 `RuntimeError`；基准新用例 **2.34x**，GEO 1.43x -> **1.47x**。
- **增量构建跳过前端**：指纹一致时连 AST/IR 都不再跑（meta 记录缓存在 `<stem>.summary.json`）；真实模块前端平均 ~90 ms，40 模块工程增量约省 3–4 s。
- **`--full` 全量质量门**：四个第三方包探针（pip/pytest/openpyxl/pluggy）+ 克隆自检 + 性能基准全部 PASS（墙钟 2066.6 s、GEO 1.39x）；`_STR0_METHODS` 扩到 16 个（补 title/capitalize/casefold/swapcase）。
- **`replace/find/index/count` + `list.sort/reverse` 直译**：`PyUnicode_Replace`/`PyUnicode_Find`/`PyUnicode_Count`、`PyList_Sort`/`PyList_Reverse`；基准 `build_records` 1.20x -> **1.25x**、`matrix_ops` 1.15x -> **1.20x**，GEO **1.44x**。
- **`split()/rsplit()/splitlines()`/`startswith()`/`endswith()` 直译**：`PyUnicode_Split`/`PyUnicode_Splitlines`/`PyUnicode_Tailmatch`；基准 `wordfreq` 1.18x -> **1.21x**，GEO **1.43x**。
- **`for i, x in enumerate(seq[, start])` 直译**：省掉 enumerate 对象与每轮 `(i, x)` 元组；基准 `build_records` 1.13x -> **1.18x**，GEO **1.42x**。
- **跨类直调**：`machine.twice()` 这类「接收者类型可推断」的方法调用带 `Py_TYPE` 守卫直调 C 函数（子类/实例属性覆盖退回通用路径）；基准 `attribute_reads` 1.07x -> **1.12x**、`self_calls` 1.04x -> **1.13x**，GEO **1.41x**。
- **无参 str 方法直译**（`lower/upper/strip/isalnum/...`）：缓存 `str` 方法描述符直调，省掉绑定方法分配；基准 `tokenize` 1.12x -> **1.33x**、`wordfreq` 1.11x -> **1.20x**，GEO 1.35 -> **1.40**。
- **`sorted(iterable)` 直译**：`PySequence_List` + `PyList_Sort`（返回新列表、不改入参）；基准 `mixed` 1.06x -> **1.52x**、`containers` 1.14x -> **1.29x**，GEO 1.31 -> **1.35**。
- **真实包兼容矩阵**：新增 `docs/compat.md`（packaging/pygments/pypdf/python-docx/Pillow/PyMySQL/openpyxl ✅ + 标准库/pip 数字 ✅），README 已链接。
- **覆盖率报告带回退示例**：每个回退原因列出前 3 个「模块.函数」，`docs/aot-coverage.md` 可直接定位清理目标。

- **类定义关键字参数**：`class C(B, metaclass=M)` / `class C(B, tag=1)` 以前整类回退（subset 直接拒绝）；
  现在关键字值在建类时求值：`metaclass=` 当元类用（带 winner 合法性检查），其余原样传给元类/`__init_subclass__`。
  AOT 函数 14347 -> **14494**，AOT 比例 0.965 -> **0.967**（`abc.ABC` / `numbers.Number` / `typing` 的一批类进入 AOT）。
- **跨层闭包捕获**：`f` 里 `g` 里 `h` 读 `f` 的变量 —— cell 字典加**父链**（`\001parent` 键 + `crft_cells_get` 沿链查），
  内层函数也拿到自己的 `cell_names`。以前这类更深的嵌套一律回退（`嵌套定义`），现在正常 AOT。
  AOT 函数 14494 -> **14505**，`嵌套定义` 回退清零，比例 **0.968**。
- **类体下标/属性赋值**（`dispatch[int] = save_long`）：subset 放宽 + driver 记 `expr_stmts` + 建类时按源码执行
  （`dispatch`/方法名都从类体命名空间解析）；实测 `pickle` 的两个类因此进入 AOT，AOT 函数 +226。
- **AOT 类支持 pickle/copy**：我们的实例状态在 C 结构槽位里，`object.__getstate__` 认不出 ->
  `pickle.dumps` 报 `cannot pickle 'app.main.Point' object`。现在给 AOT 类挂原生 `__getstate__`/`__setstate__`
  （返回 `(托管字典, 槽位字典)`，与 CPython 一致），**不伪造 `__slots__` 属性**（保持 `hasattr` 语义一致）。
- **槽位类 dunder 单独回退**：`WeakSet.__iter__` 这类生成器 dunder 以前拖累**整个类**回退；
  我们的 FromSpec 类型是 heap type，`SetAttr` 挂 Python 函数会触发 `update_slot`，槽位照样生效。
  现在只回退这个方法，类里其余方法照常 AOT。实测 AOT 函数 14508 -> **14671**、比例 **0.969**。

### 新增
- **`docs/status.md` 能力矩阵补齐**（#491）：资源嵌入（图标/版本/清单/UAC）、测试规模（434 项 / 179 模块 / 并行约 17 分钟）、
  性能（1.48×，加权 1.35×）三行 —— 这几轮加的东西原先在快照里一条都没有。
- **门禁把并行路数导出给子进程**（#490）：`check.py` 只传 `--jobs` 而没设 `CRFT_TEST_JOBS`，
  导致 `test_fast_gate` 以为自己是串行、在并行下撞 180 s 上限（`--full` 因此红过一次）。现在写回环境变量。
- **修并行下的偶发红**（#489）：`tests/test_fast_gate.py` 自己会跑一遍快档，而并行 4 路时它在和 3 个兄弟抢 CPU ——
  实测 199 s（串行 25 s）撞 180 s 上限。现在并行时上限放宽到 900 s（防挂死），串行仍是 180 s。
- **README 的"N 项测试"由测试守住**（#488）：`test_doc_numbers.py` 用 `TestLoader().discover()` 数实际用例，
  和 README 写的数比 —— 加一个用例没改文档就红。加这条时它立刻抓到 README 还写着 433（实际 434）。
- **`tests/test_doc_numbers.py`：文档里的数字必须自洽**（#487）：README 曾同时写 `97.1%` 与 `97.2%`（同一批数字），
  这类漂移单测抓不到、渲染也看不出来。测试比对 README 内部的三处说法，以及 README 与 `docs/aot-coverage.md` 的函数 AOT 数。
- **`crft info` 文本模式也显示 UAC 与图标**（#486）：`UAC     ：普通权限（asInvoker）` / `图标    ：（默认图标）`；
  `tests/test_info_summary.py` 钉住这两行。上一轮只补了 `--json`，文本模式仍是漏的。
- **`crft info` 反映会编进 exe 的开关**（#485）：`--json` 多 `uac` 与 `icon`；`docs/tutorial.md` 的发布前建议
  补上 `[build] console/icon/uac` 三项（此前 `uac` 只在故障排查里出现过）。契约测试同步加键。
- **`--json` / `report.json` 多一个 `settings` 块**（#484）：`name` / `version` / `console` / `icon` / `uac` / 
  `backend` / `targets_requested` —— 这些值都会**编进 exe**，事后无法从产物反推，CI 需要能看到。
- **`tests/e2e/test_scaffold_journey.py`：教程承诺的完整旅程**（#483）：`init` -> `build` -> **直接跑产物**（`hello, world`）
  -> `verify --entry` -> `verify --zero-disk --entry` -> `build --clean` 重跑 **sha256 不变**。
  这几步分开都有人测，连起来没人测过 —— 而真实用户走的就是连起来的这条路。
- **`tests/test_manifest_xml.py`：应用清单的文本契约（#481）**：三种 UAC 级别 + 未知值回落 `asInvoker` +
  DPI/长路径必须存在；纯 Python 单测（不编 C），已加入快档名单。
- **测试默认并行（按模块）**（#480）：`scripts/run_tests.py --jobs N`，每个测试模块一个子进程；
  完整门禁从 **约 2500 s 降到约 880 s**（2.9×，176 个模块 4 路 **0 失败**）。`CRFT_TEST_JOBS=1` 可强制串行。
  失败模块的输出按控制台编码**安全打印**（GBK 编不了的字符替换掉，不再"报失败时自己再崩一次"）。
- **`tests/test_no_leak.py`：内存不随调用次数增长**（#479）：6 个形态 × 20000 轮，
  用 `PagefileUsage` 量 AOT 与源码的**增长差**（自校准，不靠绝对阈值）。这条维度以前完全没测过。
- **`tests/test_repeat_calls.py`：每个形态调 150 次**（#478）：#477 那个访问违例**只在第二次**暴露，
  而原来的差分测试每函数只调一次，正好躲过去。这份测试把"至少调两次"变成固定动作，覆盖注解闭包、`singledispatch`、
  带默认值的闭包、类实例化、被捕获的异常、容器原地修改。
- **`[build] uac`：产物清单的提权级别可配**（#475）：`asInvoker`（默认）/ `admin`（`requireAdministrator`）/ `highest`（`highestAvailable`）。
  级别写进应用清单 ✅ 并进 stub 缓存指纹（改了会重编 ✅）；`tests/e2e/test_manifest.py` 新增 admin 用例（断言 `requireAdministrator` 进产物、不再是 `asInvoker`）。
- **`docs/status.md`（第 20 份文档）现状快照**（#474）：给"第一次接手 / 隔了几个月回来"的人 ——
  一句话定位、能力矩阵（每条附可跑的证据命令）、已知边界的**取舍理由**、按价值排序的下一步、三档验证命令。
- **`pyproject.toml` 元数据补全 + 打包契约测试**（#473）：补 `readme` / `keywords` / `classifiers`；
  新增 `tests/test_pyproject_metadata.py` 钉住"安装后要能找到 stub 的 C 源码与运行时引导脚本"——
  这类问题**只在安装形态下出现**，在仓库里跑测试永远看不见。
- **`docs/report-json.md`（第 19 份文档）+ `--json` 契约测试**（#472）：把 8 个命令的 `--json` 顶层字段与 `report.json` 的字段写成表 ——
  并新增 `tests/test_json_contract.py`：文档承诺的键少一个就红（避免 CI 侧脚本静默拿到 None）。
- **产物嵌入应用清单（manifest）**（#469）：DPI 感知（per-monitor v2）+ `longPathAware` + 声明式 `asInvoker` + supportedOS ——
  没有清单的 GUI 程序在高 DPI 屏上由系统位图拉伸（糊），也没有长路径感知（运行时 >260 照样失败）。
  清单与图标/版本资源一起编进同一个 `.res`；新增 `tests/e2e/test_manifest.py`（清单文本进产物 + 带清单的产物能正常启动）。
- **产物 exe 带版本资源（VS_VERSIONINFO）**（#468）：`[project] name/version` 现在写进 exe 的版本资源 ——
  资源管理器"属性 -> 详细信息"里能看到产品名/文件版本/产品版本，升级器与卸载器也能按版本号判断。
  实现走 `.rc`：图标与 `VERSIONINFO` **合成同一个 .res** 再链进 stub（只有一个时也照常工作）；名字/版本进 stub 缓存指纹，改了必重编。
  新增 `tests/e2e/test_version_resource.py`（PowerShell 读 PE 版本资源验四字段）。
- **`docs/troubleshooting.md`（第 18 份文档）**（#467）：12 条**实测踩过**的问题，按「症状 -> 根因 -> 处理」写 ——
  动态导入报 ModuleNotFoundError、数据文件没进产物、严格 AOT 失败怎么读、MAX_PATH 中止、控制台开关、图标不重建、
  缓存命中导致「改了没变」、`crft AOT: 模块:函数` 备注怎么读、产物太大怎么省、doctor 红项、覆盖率怎么看。
- **`docs/testing.md`（第 17 份文档）**（#458）：把"有哪些测试 ✅ / 什么时候跑哪个 ✅ / 各自守住什么"写清楚 ——
  两档门禁（快档 30 s ✅ / 完整 1600 s ✅ / 全量 1800 s ✅）、八个门禁步骤、单元测试的五类、差分测试模板 ✅、
  以及"卡住时先看哪儿"（`build/check-fail-<步骤>.log` ✅、最慢用例表 ✅、`crft explain --only fallback` ✅）。
- **快档门禁 `python scripts/check_fast.py`**（#456）：**27 s / 120 项用例 PASS** ✅ —— 只跑"不编 C"的用例
  （前端 ✅ / CLI ✅ / 载荷与配置 ✅ / 文档自检 ✅）✅，给"改一行就想知道有没有砸"的场景 ✅；提交前仍跑完整门禁 ✅。
  `tests/test_fast_gate.py` 会真的跑一遍并卡"180 s 内 PASS" ✅，防止快档悄悄变慢或变红 ✅。
- **随机「容器 / 字符串」fuzz**（`tests/test_random_container_fuzz.py`）：3 颗种子 × 6 个函数 = **18 个随机程序** ✅，
  随机组合 `list.append`/`extend`/`insert`/`sort`/`reverse`/切片 ✅、`dict` 的 set/update/setdefault/pop/get ✅、
  字符串的拼接/join/replace/upper/strip/切片 ✅ —— 比 AOT 与源码的返回值 ✅（只用有界 `for`，保证终止 ✅）。
- **随机 fuzz 扩到多种子**（`tests/test_random_program_fuzz.py`）：4 颗种子 × 8 个函数 = **32 个随机程序** ✅，一次构建 ✅；
  生成器**不再让随机语句碰循环计数器** ✅（否则 `i *= -18` 会让 `while` 永远转 ✅ —— 本轮真踩到：sweep 卡住 30 分钟 ✅）。
- **整数优化与「可能未绑定」的冲突：试过、回滚了**（#453）✅ —— 整数优化把值住在 C 变量里 ✅，
  未绑定的读会拿到 `0` 而不是抛 `UnboundLocalError` ✅；想把这类名字排除出整数优化 ✅（`int_safe -= maybe_unbound` ✅），
  结果**新引入访问违例** ✅（`tests/test_unbound_locals.py` ✅ 在门里红 ✅）✅ —— 说明优化集与其它路径的不变式没对齐 ✅，
  已整体回滚 ✅，正确解法是让**整数读路径自己查「tag 与槽都空」** ✅（下轮做 ✅）。
- **未绑定局部的判定收窄**（#452）：#451 的 NULL 检查改成**数据流判定** —— 只有「可能未绑定」的名字才查 ✅，
  形参和「所有路径都先赋值」的局部走快路径 ✅；几何平均从 1.47× 回到 **1.49×** ✅（上一版 1.51× ✅）。
  新增 `tests/test_unbound_locals.py`：盯「判定不能判过头」✅ —— 条件赋值 ✅、空循环变量 ✅、`try` 后读 ✅、
  `while` 体赋值 ✅、`del` 后读 ✅、自赋值 ✅、复合赋值 ✅、`with` 目标 ✅，同时确认形参/确定赋值走快路径 ✅。
- **随机小程序 fuzz**（`tests/test_random_program_fuzz.py`）：固定种子生成 20 个小函数 ✅（只在整数域上 ✅），
  逐个比 AOT 与源码的返回值 ✅ —— 它就是上面 #451 的发现者 ✅。
- **数字与算术的差分**（`tests/test_numeric_semantics.py`，15 组）：四则/`//`/`%`/`divmod`/`**` ✅、负数六种符号组合 ✅、
  浮点与 `inf`/`nan` ✅、int/float 混算 ✅、位运算（含负数 ✅）、`bool` 算术 ✅、链式比较 ✅、除零三种 ✅、`pow` 三参 ✅、`Decimal`/`Fraction` ✅、大整数 ✅、银行家舍入 ✅。
- **字符串与格式化的差分测试**（`tests/test_string_formatting.py`）：f-string（精度/对齐/`!r`/嵌套宽度 ✅）、`%` 格式化 ✅、
  `str.format` ✅、常用方法 ✅、切片（负索引/步长/越界 ✅）、Unicode + emoji ✅、bytes ✅、循环拼接 ✅、比较与哈希 ✅、多行转义 ✅、字符串乘法 ✅。
- **记录一处已知差异**：`('ab' + 'c') is 'abc'` 在 CPython 里因常量折叠为 `True`，crft 为 `False`；
  字符串身份不是语言保证，`==`/字典键/`hash` 全部一致 —— 已写进 `docs/limitations.md`，并在测试里钉住两侧行为。
- **异常控制流的差分测试**（`tests/test_exception_control_flow.py`）：`except (A, B)` ✅、裸 `except` ✅、`raise` 重抛 ✅、
  `finally` 里 `return`/`break`/`continue` ✅、`try/else/finally` ✅、嵌套 handler + `finally` ✅、`with` 的 `__exit__` 吞异常 ✅、异常属性 ✅。
- **AOT 与回退函数混跑**（`tests/test_mixed_aot_fallback.py`）：AOT 调生成器 ✅、回退改 `global` 后 AOT 读 ✅、
  AOT 造闭包 / 回退用闭包 ✅、AOT 里生成器 `send`/`close` ✅、AOT <-> 回退互相递归 ✅、AOT 里 `asyncio.run` ✅。
- **协议方法的差分测试**（`tests/test_protocol_methods.py`）：`__iter__`/`__next__` ✅、`__contains__`/`__len__`/`__getitem__`（含负索引 ✅）✅、
  `__lt__` 排序 ✅、`__eq__`/`__hash__`（字典键与集合去重 ✅）✅、`__bool__` ✅、`__call__`（含作 `key=` ✅）✅、`reversed` 旧式协议 ✅。
- **类与 `with` 的差分测试**（`tests/test_class_with_semantics.py`）：多继承 MRO 与 `super()` 链 ✅、`__slots__` ✅、
  描述符 `__set_name__`/`__get__` ✅、`with` 多管理器与 `as` ✅、`with` 内异常 ✅、`raise ... from` 的 `__cause__` ✅、property + setter ✅、类体里的 `for` ✅。
- **自定义元类的差分测试**（`tests/test_metaclass_semantics.py`）：`__prepare__` / `__new__` / `__init__` / `__call__` 四个钩子 ✅、
  子类继承 ✅、`isinstance`/`issubclass` 与 `Meta` 的关系 ✅ —— 与源码完全一致（`LOG` 里的钩子调用顺序也一致 ✅）。
- **`crft cache --json` 带机器标识**（#439）：每项多了 `key`（`stdlib` / `compress` / `stub`），与 `cache clear --name` 取值一致 ✅；
  新增 `tests/e2e/test_cache_command.py`：三处缓存指到临时目录 ✅ -> 构建 ✅ -> `cache --json` 看体积 ✅ -> `cache clear --name stdlib` ✅ -> 只剩 stdlib 被清 ✅ -> 再构建并跑产物 ✅。
- **重名顶层函数不再整模块回退**（#438）：以前一个模块里出现同名 `def`（`importlib.resources._common` 用 `_` 当临时名）就整模块按源码执行 ✅；
  现在每个同名 def 都做成"**在源码位置 exec**"的回退函数 ✅ —— 语句顺序天然正确（`x = f()` 在两次 def 之间时拿到前一个 ✅），整模块照常 AOT ✅。
- **作用域规则差分**（`tests/test_scope_semantics.py`）：类体推导式能看类名但内部看不到类作用域（`NameError`）✅、
  循环变量晚绑定 ✅、`nonlocal` 写回 ✅、嵌套 `global` ✅、可变默认值共享 ✅、默认值只求值一次 ✅、推导式里海象泄漏 ✅ —— 8 组全与源码一致。
- **导入语义差分 e2e**（`tests/e2e/test_import_semantics.py`）：同一份多模块项目先源码跑、再 AOT 产物跑，逐行比 stdout ✅；
  覆盖包的 `__all__` 再导出 ✅、循环导入（函数内延迟导入打破） ✅、函数内相对导入 ✅、`importlib.import_module` ✅、`exec("from ... import ...")` ✅、子模块 `__name__` ✅。
- **`explain` 拆出"设计性回退"**（#421）：生成器 / async / `yield from` 与真缺口分开计数 ✅，
  文本输出多一行「其中生成器/async N（设计如此），其它 M」，JSON 多出 `generator_fallbacks` / `other_fallbacks` 两个字段 ✅；
  `docs/aot-coverage.md` 补了构成表 ✅（标准库 **397 / 436 是设计性回退** ✅，非生成器函数覆盖率 **99.7%** ✅）。
- **中文 / 带空格路径的构建**（`tests/e2e/test_unicode_paths.py`）：在 `中文 目录/我的 项目` 下从零写最小项目 ✅、`crft build` ✅、跑产物（stdout 含中文 ✅）、
  再跑 `verify --entry --json` 与 `explain --json` —— 全部 PASS ✅（MSVC 命令行引号 / 缓存目录 / 引导器路径都经受了非 ASCII 考验 ✅）。
- **内建类型方法面 fuzz**（`tests/test_differential_fuzz_builtin_methods.py`）：list 的 `sort(key=/reverse=)` 与增删查、dict 合并运算符与 `fromkeys`、
  `str.removeprefix/removesuffix/zfill/ljust/rjust/center`、`splitlines(keepends)`/`translate`/`partition`、bytes/bytearray、set 六个集合方法、
  tuple 方法、`int.bit_length/to_bytes/from_bytes`、`float.is_integer/as_integer_ratio`、`divmod`/`round`/`pow`、链式比较、slice 对象、frozenset/Counter —— 12 组全与源码一致、0 回退。
- **现代语法差分 fuzz**（`tests/test_differential_fuzz_modern_syntax.py`）：海象运算符（含推导式里）、f-string 嵌套/对齐/转换、位置-only 参数、
  `except*` + `ExceptionGroup`、`@dataclass(slots=True, frozen=True, kw_only=True)`、`match` 类模式 + guard、PEP 604 联合类型与内建泛型注解、缺参数错误文案 —— 8 组全与源码一致。
- **装饰器差分 fuzz**（`tests/test_differential_fuzz_decorators.py`）：带参装饰器（三层）、类装饰器、`staticmethod`/`classmethod`/`property` 组合、`lru_cache` + 递归 —— 4 组全与源码一致。
- **fuzz 逮到一类真 bug（未修，钉成 expectedFailure）**：**内层 `def` 上的装饰器被丢掉**（嵌套 def 走 `functools.partial` 路径）—— `@functools.wraps` 出来是 partial（没有 `__name__`）、装饰器叠加直接失效、`singledispatch` 注册不生效、`partial` 当装饰器时语义不一致。
- **dunder 协议差分 fuzz**（`tests/test_differential_fuzz_dunder.py`）：`__call__` / `__bool__` / `__hash__`+`__eq__`+`__lt__`（集合去重、字典键、排序）/ `__format__` / `__bytes__` / `__index__` / `__reversed__` / `dict.__missing__` / `__enter__`+`__exit__`（含抑制异常）/ `__set_name__` / `__init_subclass__` / 反射运算 `__radd__` / 原地 `__iadd__` / `NotImplemented` / `operator` 模块 —— 12 组与源码一致。
- **fuzz 逮到的 bug 并已修**：AOT 类定义了 `__eq__` 却没定义 `__hash__` 时**仍然可哈希**（CPython 会把 `__hash__` 自动设成 None）—— 建类后手工补 `__hash__ = None` 这条规则。
- **产物上的 CLI 表面测试**（`tests/e2e/test_package_cli.py`）：在真产物（dataclass + 跨模块异常处理 + onefile）上跑 `verify --entry --json`（ok + 入口输出）、`deps --json`（4 个模块 + unresolved 为空）、`explain --json`（aot=3 / fallback=0 / ratio=1.0 / reasons 空）。
- **多模块包的 AOT 端到端**（`tests/e2e/test_package_imports.py`）：4 个模块的包（`__init__` re-export + `__all__` + 包属性、相对导入 `from . import util`、`import pkg.core as alias`、`from pkg import *`、函数内导入）真的经 `crft build` 编成 AOT、打成 onefile、跑真实入口，输出逐行比对；并断言报告里 `functions_aot > 0` 且 `functions_fallback == 0`。
- **C 级机制测试再补一条事实**：`PyErr_SetHandledException` 之后 `sys.exc_info()` 仍然可用（返回 `(ValueError, ValueError, None)`），排除了"同步 handled 天生会破坏 exc_info"这个怀疑 —— 上一轮 AOT 里的 `SystemError` 只能出在我们自己的 codegen 路径上。
- **钉住"`except` 里看不到异常状态"**（`tests/test_handler_exception_state_gap.py`，`expectedFailure`）：AOT handler 里 `sys.exc_info()` 三个都是 None（源码是 `(ValueError, ValueError, tb)`）—— `logging.exception` / `traceback.print_exc` 这类写法会拿不到东西；与 `raise X from None` 的 `__context__` 同一个根因。
- 本轮按 #391 的计划做了**最小复现 + 逐条试验**：只加"handler 进入时同步 handled"（不加恢复）→ 上下文仍是 None，且 `sys.exc_info()` 变成 `SystemError: null argument to internal routine`；已回滚，结论记 ROADMAP #392。
- **异常上下文机制的 C 级事实基准**（`tests/test_exception_context_mechanism.py`）：用最小 C 扩展验证"进 handler 时 `PyErr_SetHandledException` + `PyErr_SetObject` 会自动补 `__context__`"、"`__suppress_context__` 必须在 `SetObject` 之后写"，为后续在 codegen 里实现提供可执行依据。
- 本轮**再次尝试**在 codegen 里照此实现（handler 进入时同步 handled、`from None` 后写 suppress），运行期仍报 `SystemError: null argument to internal routine`，**整体回滚**（细节记 ROADMAP #391）。
- **迭代/容器协议差分 fuzz**（`tests/test_differential_fuzz_iteration.py`）：自定义 `__iter__`/`__next__`、`__contains__`/`__len__`/`__getitem__`（含旧式只有 `__getitem__` 的迭代）、dict 视图与迭代中修改、dict 方法、set 运算与原地修改、`reversed`/`enumerate(start=)`、`any/all/sum/min/max` 的生成器形式、`zip(strict=True)`、成员判断矩阵、`Counter`/`defaultdict`/`deque`/`itertools`/`heapq`/`bisect`/`functools.reduce`、嵌套推导式 —— 19 组全部与源码一致。
- **解包错误消息与 CPython 对齐**：`not enough values to unpack (expected 2, got 1)` / `too many values to unpack (expected 2)`（以前是 `crft: unpack count mismatch`）；顺带修掉一个真崩溃：星号解包的错误分支在 `Py_DECREF(seq)` **之后**才取 `PyList_GET_SIZE(seq)` -> 访问违例。
- **钉住 `@dataclass` + `__post_init__` 的视图不一致**（`tests/test_dataclass_write_consistency_gap.py`，`expectedFailure`）：AOT 编译的 `__post_init__` 把值写进**实例槽位**，Python 层读走属性协议拿到旧值 —— Round 162 只修了「读」这一半。
- **标准库类配方的差分 fuzz**（`tests/test_differential_fuzz_stdlib_classes.py`）：`@dataclass`（默认值 / `replace` / 排序 / frozen / 继承）、`enum` / `IntFlag` / `StrEnum`+`auto()`、`functools.total_ordering`、`property` 读写、`NamedTuple`、`asdict`/`fields`、`cached_property`、`lru_cache` 方法 —— 16 组里 15 组 AOT 且与源码完全一致。
- **fuzz 逮到真 bug（未修，已记 ROADMAP #386）**：`@dataclass` 的 `__post_init__` 里读写同名字段报 `AttributeError: crft: unset slot` —— 例如 `@dataclass Range(start, stop, length=-1)` 在 `__post_init__` 里 `self.length = ...`。
- **`tests/bench/bench_aot.py --json`**：CI 直接拿结构化基准（`cases` / `total_speedup` / `geo_mean`），人类可读表格不再混进 JSON（以前分隔线会漏出来）。
- **`docs/bench-aot.md` 重新实测**（2026-12-01）：几何平均 **1.48–1.51×**、加权总体 **1.40–1.41×**（上一版 1.49–1.54× / 1.37×），并补上 `matrix_ops` / `build_records` / `tokenize` 三个用例。
- **两套新差分 fuzz**：`tests/test_differential_fuzz_strings_format.py`（str.format/%/谓词矩阵/translate/unicode/bytes，全部一致）、`tests/test_differential_fuzz_calls.py`（位置+默认+*args+仅关键字+**kwargs 组合、* ** 解包、sorted/min/max/zip 形态、链式比较、:=、for-else、嵌套解包、方法绑定、functools.partial）。
- **fuzz 逮到真 bug（已记、未修）**：字面量里的**星号解包**没生效 —— `[0, *first, 9]` 得到 `[0, [1, 2], 9]`、`(*first, 9)` 把列表整个塞进去、`[*'ab']` 得到 `['ab']`；`{**d}` 是对的。`emit_sequence` 完全不认 `starred`。
- 修复尝试（`PyList_New(0)` + `PyList_Extend` + `PyList_AsTuple` / `set.update`）能编译但运行期 **0xC0000005**，已整体回滚；fuzz 里该项暂时移出，缺口写在 ROADMAP #383。
- 顺手修回一处**误覆盖**：写新字符串 fuzz 时覆盖了已有的 `tests/test_differential_fuzz_strings.py`（101 行），已从 git 恢复，新内容改名 `..._strings_format.py`。
- **`crft explain --top N`**（默认 10）：回退原因只列前 N 条；`--json` 同时给出 `top_reasons`（全量仍在 `reasons` 里），CI 不必自己截断。
- 本轮再次尝试修异常上下文缺口（handler 里显式补 `__context__` / 同步 handled 状态），实测仍未生效，**已整体回滚**，缺口仍由 `tests/test_exception_context_gap.py` 的两个 `expectedFailure` 钉住。
- **异常上下文缺口钉住**：`tests/test_exception_context_gap.py` 用 `expectedFailure` 记录两处与 CPython 的差异（`except` 里抛新异常时的隐式 `__context__`、`raise X from None` 的 `__suppress_context__`），修好后会自动报 "unexpected success"。
- 尝试过两条修法（handler 进入时 `PyErr_SetHandledException` 同步、`crft_raise_from` 里先 SetObject 再写属性），实测都没让上下文变对，已**整体回滚**并留下排查记录（ROADMAP #381）。
- **异常/清理语义差分 fuzz**（`tests/test_differential_fuzz_exceptions_cleanup.py`）：try/else/finally、with 的 `__exit__` 吞异常/抛异常、嵌套 with、异常链、bare raise、finally 覆盖 return、循环 break/continue 与 finally 顺序、assert 消息。
- **修掉 `try/finally` 的异常路径**（fuzz 逮到）：`emit_try_handlers` 只在有 try_blocks/with_blocks 时才发分派，**纯 try/finally 没有分派** -> 异常传播时 finally 被整段跳过。
- **修掉 assert 消息**（fuzz 逮到）：`PyErr_Format("%s", PyObject_Str(msg))` 把 PyObject* 当 C 字符串，断言消息变成 `'\x03'`；改用 `PyErr_SetObject`。
- **共享 DEFLATE 容器发布扛并发**：`precompress_deflate` 里发布容器用的裸 `os.replace` 在门禁上偶发 `PermissionError [WinError 5]`（两个构建同时写同一个 `deflate.d9.p3.14.zip`）；改用 `_replace_tolerant`，并且缓存写失败一律不让构建挂（缓存是纯优化）。
- **函数内定义的类引用它自己**（差分 fuzz 逮到）：`class Local: def describe(self): return Local.tag` 以前编译成模块级方法直接引用 `Local` -> 运行期 `NameError`（去掉这个名字后又变成 `KeyError: 'Local'`）。修法：类自身的名字也计入外层函数的 cell 捕获，类工厂的晚绑定路径在调用时从 `_crft_cells['Local']` 取；类创建后把类对象写进 cell 字典。
- **嵌套 def 的非字面量默认值也能 AOT 了**：CPython 在 def 语句处求值、每个函数对象各自记住；现在 def 语句处求值后放进**该 def 专属的 cell 字典**（`\001parent` 挂外层链），内层 helper 参数缺省时才取 —— 循环里 `for i: def f(j=i)` 每个函数拿到当次的值。标准库函数 AOT 14935 -> **15030**（+95），回退 477 -> **436**。
- **回退原因归位**：`_threading_local.create_dict` 这类"嵌套 def 的默认值不是字面量"以前报成 `嵌套定义（未登记）`（症状），现在登记时带上真实原因；标准库函数回退里这一类的数量从分散的 13 + 32 合并为 **45**（唯一可行动大类）。
- **`match` 的嵌套结构模式也能 AOT 了**：`case {"items": [a, *rest]}:` / `case [*_] as whole:` 这类"序列/映射当子模式"以前整函数回退，现在统一走语句级 `_match_check()`（失败跳下一个 case、整 case 匹配成功才绑定）；match fuzz 的 60 个函数从 13 个回退降到 **0**，标准库函数 AOT 14932 -> 14935（回退 480 -> 477）。
- **match 回退原因可读**：`_match_condition` 兜底报错带模式种类（如 `match 条件（嵌套的 sequence 模式）`），原来是笼统的 `match 条件`；并纠正 #374 里"13 个回退是类模式带子模式"的误判（顶层类模式早就支持，真正原因是嵌套序列模式）。
- **`match` 语句的差分模糊测试**（`tests/test_differential_fuzz_match.py`）：60 函数 × 19 种主语（字面量/序列（含 `*rest`）/元组/映射（含 `**rest`）/类模式/守卫/`as`/嵌套/`str()|bytes()`/`[*_]`/`None`）= 约 1140 次与 CPython 比对；语义全一致，13/60 因"类模式带子模式"仍回退（已知缺口，见 ROADMAP #374）。
- **f-strings 与容器就地修改的差分模糊测试**：`tests/test_differential_fuzz_fstrings.py`（90 函数 × 6 输入 = 540 次：对齐/填充/宽度变量/精度/整数格式/插槽内表达式）与 `tests/test_differential_fuzz_state.py`（70 函数 × 6 输入 = 420 次：dict 计数/setdefault、列表就地 += 与切片赋值、set 运算、update/pop 返回值、str += 与 join/split、实例属性就地累加、sort(key=lambda)）；两者都要求全部 AOT。
- **共享 stub 缓存加锁**：`variant/.build.lock` 抢占式；没抢到就等别人的 `stub.exe`（≤15 s），等不到编到进程私有目录 —— 两个构建不会在同一个共享目录里各跑一遍 cl.exe。
- **标准库缓存的发布也扛并发**：临时目录名改为每进程唯一（以前固定 `<key>.tmp`，两个构建同时冷启动会往同一目录编译并互相 rmtree），发布收进 `_publish_cache_dir()`（先到先赢、输的那份丢弃、真错误不挂构建）。
- **修共享缓存并发写**：`_write_atomic` 的 `os.replace` 在"两边写同一个缓存键"时会 `WinError 5`（门禁偶发失败的**真凶**，由 #363 的失败日志定位）；改为 `_replace_tolerant`（重试 + 目标已有内容即当成功 + 真错误仍抛）。
- **`CRFT_NO_SITE=1`**（实验开关）：跳过 CPython 的 `site` 导入；实测 `Py_InitializeEx` 段 115 ms -> 约 93-108 ms，默认仍关闭（行为不变）。
- **修启动阶段计时**：`CRFT_STARTUP_TIMING=1` 以前只打印 Python 引导那几行，stub 阶段因三个坑（先 return 后初始化 / 走要 CRFT_DEBUG 的 cy_log / 写 stdout）从来没出现过；现在 stub 各阶段写 stderr，且基准点是进程刚起来。
- **`crft cache`**（`list` / `clear [--name stdlib|compress|stub]`，支持 `--json`）：共享缓存看得见也删得掉，不保留"`--clean` 清不到的神秘占用"。
- **`crft doctor` 报共享缓存体积**：三处跨工程缓存（标准库 / 压缩 / stub）的路径与大小，`--json` 里的 `caches` 字段机器可读；路径与大小逻辑集中到新模块 `packaging/caches.py`（`pipeline.py` / `payload.py` 不再各抄一份 LOCALAPPDATA 默认值）。
- **载荷缺失/损坏的优雅失败**（`tests/e2e/test_damaged_payload.py`）：目录发行版漏拷 `payload.zip`、下载被截断、文件被改坏三种情形都必须退出码 2 + 一行 `[crft] 启动失败：…`，且尽快退出不弹窗。
- **宿主环境隔离的回归测试**（`tests/e2e/test_host_env_isolation.py`）：产物在敌意 `PYTHONPATH` / 敌意 cwd（同名 `json.py`、`app.py`、会爆炸的 `sitecustomize.py`）/ `PYTHONHOME` / `PYTHONSTARTUP` 下都必须照常跑且不捡宿主模块。
- **数值/位运算/比较的差分模糊测试**（`tests/test_differential_fuzz_numbers.py`）：120 个随机生成的函数 × 12 组输入 = **1440 次**与 CPython 逐条比对，覆盖 //、%、**、位运算、混合浮点、链式比较、三元、tuple/list 比较；要求**全部 AOT**（0 回退）。
- **`crft build --compile-only`**：只做 AOT 编译 + 覆盖率判定（含 `--strict-aot` 与差分探针语义），不写载荷/不拼装/不出产物；`report.json` 里带 `compile_only: true` 与完整覆盖率明细（失败也落盘，CI 可解析）。hello AOT 构建 9.5 s -> 6.0 s。
- **`scripts/run_tests.py` 记录每项耗时**（门禁的单元测试步骤改用它，跑完打印最慢 15 项）：以前 300+ 项测试只知道总耗时，优化只能猜。
- **压缩结果与 stub 也跨工程共享缓存**（`CRFT_COMPRESS_CACHE` / `CRFT_STUB_CACHE`）：`--clean` 重复构建 10.8 s -> **2.7 s**（载荷写出 8.5 s -> 0.7 s）。
- **修 `crft build --clean --json` 的 stdout 污染**：`--clean` 提示以前直接进 stdout，与 JSON 混在一起；现在 `--json` 时走 stderr。
- **标准库编译产物跨工程共享缓存**：编译树按「解释器 + 优化级别 + 剪裁口径」建键放进 `%LOCALAPPDATA%\crft\stdlibcache`（`CRFT_STDLIB_CACHE` 可改），临时目录编译完原子改名；hello 冷构建 18.2 s -> 10.8 s（标准库步骤 6.8 s -> 0.7 s）。
- **覆盖率扫描改成多进程**：`scripts/coverage_report.py` 用 `ProcessPoolExecutor` 并行编译（结果按任务顺序聚合，数字与串行完全一致），标准库 642 个模块 **57 s → 23 s**。
- **跨类直调的零参/单参快路径**：零参用共享空元组、单参复用静态元组（守卫成立时才走），`self_calls` 1.29x -> 1.35x、`attribute_reads` 1.04x -> 1.15x。
- **构建末的体积建议**：默认口径把 `_tkinter`/`_ssl`/`_sqlite3`/`_decimal` 收进载荷、而项目闭包里没用到对应包装模块时，构建结束给一行提示（告诉用户可加 `--ext-scope closure` 省几 MB）；已用 closure 时不再提示。
- **`[payload] stdlib_scope`**：`all`（默认，全收）/ `closure`（只收静态 import 能走到的标准库模块，并把命中的包整棵保留）；实测标准库互引很密，能剪掉的主要是 turtle 这类无人引用的顶层树（脚本类应用载荷 6.19 MB，全收 14.4 MB）。
- **`[payload] ext_scope`**：`all`（默认，收全部标准库 C 扩展）/ `closure`（只收项目闭包 + `include_modules` 点名的扩展，hello 实测载荷 14.4 MB -> 7.1 MB、原生条目 37 -> 3）；`--ext-scope` 可临时覆盖。
- **`crft payload`**：读已打好的载荷，按条目/类别/顶层目录给体积排行（找 exe 变大的元凶）；`--json` 机器可读。
- **严格 AOT + onedir 的中文/空格路径用例**：AOT 要调 MSVC、onedir 要让 stub 从中文目录旁置的 payload.zip 读载荷，两条路径都验证构建与启动。
- **`docs/architecture.md` 架构总览**：构建流水线九步、源码地图、AOT 编译器（粒度/子集/增量/并发）、载荷格式与压缩策略、运行期引导链、诊断与 JSON 输出、质量体系、已知限制。
- **`crft verify --json`**：{ok, exe, checks{zero_disk/no_console/run}}，其中 run 带 mode（smoke/entry）、退出码、stdout 首行与尾部；退出码与人读模式一致。
- **`crft build --json`**：stdout 只有一份构建结果（产物路径/字节/sha256、模块分类计数、AOT 覆盖、缺失模块、阶段耗时），构建摘要改走 stderr。
- **`doctor` 增加 `stub 可编译` 检查**：真的在临时缓存目录编一遍 stub（源码 + 工具链指纹增量，首次 ~8 s、之后 ~0.3 s），把"vcvars 找得到但 cl/MASM 编不动我们的 C"这类环境问题在体检阶段就抓出来。
- **`crft doctor --json`**：输出 `{ok, checks[{name,ok,detail}], advisories, failed, toolchain}`，退出码与人读模式一致（0 通过 / 4 未通过）。
- **`docs/env-vars.md` 环境变量参考**：构建期/运行期/诊断开关/内部变量四张表，另加一条自检测试（文档里的 `CRFT_*` 必须在源码里真实存在）。
- **`crft build --clean`**：先清空构建缓存（`build/crft`：AOT 产物/指纹/压缩缓存）再构建，产物目录 `build/public` 不动（方便对比新旧产物）。
- **`crft info --json`**：输出生效配置 + 裁剪表 + site 根 + 上次构建摘要（产物/覆盖率/缺失模块）+ 工具链，供 CI/工具解析（告警仍走 stderr）。
- **启动耗时诊断**：`CRFT_STARTUP_TIMING=1` 时引导模块与 stub 都按阶段打印耗时（stub 需同时设 `CRFT_DEBUG=1`）；引导内 `json`/`zipfile` 改为懒导入并单列计时。实测热点：`import json` 43 ms、`import zipfile` 56 ms、`Py_InitializeEx` 44 ms、映射解释器 ~62 ms。
- **类/继承/属性模糊测试**：36 组随机类（槽位类、property 链、继承 + super、`__add__`/`__eq__`/`__repr__`、classmethod/staticmethod、跨类调用）× 4 组输入 = 144 次比较全一致；129 个函数进 AOT、0 回退。
- **语句级模糊测试**：60 个随机语句模板（for/while + break/continue/else、try/except/finally、嵌套循环、推导式、星号解包、条件表达式）× 5 组输入 = 300 次比较，AOT 与源码一致且全部函数进 AOT。
- **字符串/列表方法模糊测试**：120 个随机方法链（upper/split/strip/replace/find/count/切片 + append/sort/reverse/pop）× 7 组输入 = 560 次比较，AOT 与源码一致。
- **差分模糊测试**：固定种子随机生成 120 个表达式（算术/位运算/比较/布尔短路/切片/索引），逐值（含异常类型）比较 AOT 与源码，共 480 次比较全一致。
- **AOT 模块并发编译**：`--jobs N`（`0` 自动、`1` 串行）现在也管模块编译（每模块独立临时目录/指纹，结果顺序与串行一致）；新增 e2e 对比串行/4 路产物输出一致。
- **内置序列类模式**：`case {"items": list(x)}` 这类「单个位置子模式」绑定的是**主语本身**（PEP 634 语义），pdb 的协议校验因此进入 AOT。
- **现代特性集成 e2e**：元类 + property 链（叠装饰器）+ 类体 del 方法 + `@`/`@=` + 嵌套类模式 + 模块级控制流 def 打进同一个产物 ✅。
- **property 链**（`@property` + `@x.setter/getter/deleter`，可叠额外装饰器 ✅）：整组按源码 exec 到类命名空间（语义与 CPython 一致），类不再整类回退。
- **AOT 异常提示**：未捕获异常在 AOT 边界自动 `add_note`，traceback 里能看到 `crft AOT: 模块:函数` 调用链（已捕获的异常不加，正常路径零开销）。
- **原生扩展真实包 e2e**：`Pillow`（原生 `_imaging` + DLL 依赖 ✅）与 `PyMySQL`（纯 Python ✅）同包运行 ✅。
- **真实包 e2e 扩展**：`pypdf` + `python-docx`（含原生 `lxml` ✅）—— 生成 docx/pdf 再读回 ✅。
- **真实第三方包 e2e**：`packaging` + `pygments` 走 AOT 打包并跑通（`in_spec=True` / `highlighted=True`）。
- **嵌套类模式**：`case {"kind": str()}` 这类「映射/序列里的类模式」以前整函数回退；现在条件走 `PyObject_IsInstance`（无子模式的类模式）。
- **类体 `del` 删方法**：`del method_name` 以前只有属性可删；现在方法直接**不挂**（类体 del 语义更完整）。
- **矩阵乘 `@` / `@=`**：`BINOP_FUNCS` / `AUG_FUNCS` 补上 `PyNumber_MatrixMultiply`（以前整函数回退）。
- **重名方法**：类里同名 `def` 现在只编译**最后一个**（CPython 里前面的会被覆盖，定义本身无副作用；
  带装饰器的重名（`@property` + `@x.setter` 链）仍整类回退）。

- **元类定义**（`class Meta(type)`）：`__new__` 按 CPython 语义套 **staticmethod**（原生描述符要取裸 `PyCFunction`）；
  顺带修了零参 `super()` 在 `__new__` 里认错首参的问题（`mcls`，以前误用函数体里赋值的 `cls` 局部）；
  `class C(metaclass=Meta, tag=7)` 现在正常 AOT。
- **类体 `del name`**：`del x` 以前整类回退；现在建类后把属性从类上删掉（`pydoc.Helper` / `textwrap.TextWrapper` 等受益）。
- **`match` 映射模式 `**rest`**：`case {"kind": k, **rest}:` —— `dict(subject)` 再删掉显式键（与 CPython 一致）。
- **类体独立表达式**：`_months.insert(0, ...)` 这种 —— 建类后按源码执行（类命名空间当 locals），subset 不再拒绝。
- **打包**：`onefile` 单文件 exe 与 `onedir` 目录发行版；**零落盘**运行；**字节级可复现**（同源两跑 sha256 一致）。
- **AOT 编译器**：自研 IR + C 后端（产出真 `.pyd`，不经 Cython/mypyc），运行期从**内存**加载；
  指纹增量（命中即跳过 cl+link，热构建约 3 s）。
- **语言子集**：类（属性槽位 / 原生方法描述符 / 元类 `__prepare__` / 枚举 / `Generic[T]`）、闭包与 `nonlocal`、
  `try/except/else/finally`（含 `finally` 里套 `try`）、`with`、推导式与生成器表达式、`match`（常用形态）、
  装饰器跳板、模块级注解、`from __future__ import annotations`。
- **命令行**：`crft build / deps / explain / verify / init / info`；
  - `explain --json`、`deps --json`：结构化输出，给 CI 做**覆盖率门禁**与依赖清单；
  - `info` 会打印**工具链**（Python 版本与路径、平台、MSVC 路径），没有配置文件时也会打印；
  `--strict-aot`（任何回退即失败）与 `--strict-aot-allow`（按原因子串放行已知可接受的回退）。
- **示例**：`examples/hello`（最小）、`examples/notes`（类/异常/JSON/子命令，AOT 16/16）、
  `examples/stats`（枚举/try-finally/argparse，AOT 12/12）—— 三个都进质量门做**严格 AOT 构建**。
- **自检体系**：`tests/e2e/test_include_overrides.py`（`--include-module` / `--include-file`：非字面量动态导入与数据文件从载荷字节 + 运行期两头验证）、`tests/e2e/test_payload_trim.py`（`exclude_stdlib` 单文件模块 / `exclude_packages` / `exclude_stdlib_extensions` 都从**载荷字节 + 运行期**两头验证）、`tests/e2e/test_gui_product.py`（GUI 形态 `console=false`：退出码 3 / 失败 4 + `stub_error.log` / `verify --no-console`）、`scripts/check.py`（**快速**约 900 s / **`--full`** 另加探针、基准与克隆自检两档质量门；端到端含 onedir 元数据/资源/入口点 + 目录搬移 ✅）、
  `scripts/probe_package.py`（真实包命名空间差分，默认自动分批）、
  `scripts/check_clone.py`（干净克隆可构建）、`scripts/check_docs.py`（文档路径与链接）。
- **测试**：356 项（单元/集成 + 端到端真打包运行 + 新特性语义 + **README 设计约束的不变量**）。
- **`match` 映射模式**：`case {"kind": k}:` / `case {"kind": "add", "value": v}:` ——
  要求主语是 `collections.abc.Mapping`；键不存在按「不匹配」处理（KeyError 被吞），不可哈希等其它异常照常抛出；
  `**rest` 仍按源码回退。
- **`match` 结构模式**：`case [first, *rest]:` 的 `rest` 绑定**列表**（元组主语也给列表）；`*_` 不绑定；
  `case (0 | 1) as small:` / `case other as last:` 先匹配子模式再绑名字；
  `case Point(0, 1):` / `case Point(x=0):` 类模式（`__match_args__` 位置属性 + 关键字属性，
  位置过多 -> TypeError、属性缺失 -> AttributeError）；映射模式仍按源码回退。
- **类体解包赋值**（`__add__, __radd__ = _operator_fallbacks(...)`）：以前 subset 直接拒绝 -> 整类回退；
  现在建类时求值一次、按 `PySequence_Fast` 解包再逐个挂属性（长度不符报 ValueError）。
  实测 `fractions.Fraction` 整类进入 AOT；AOT 函数 14070 -> **14121**，0 崩溃。
- **更深层嵌套 def**：`f` 里 `g` 里再定义 `h` 时，以前第二层漏登记 -> 外层整个函数回退（`嵌套定义（未登记）`）；
  现在递归收集所有嵌套 def，且只要更深的 def **不捕获 child 作用域之外的名字** 就照常 AOT ✅。
  实测 AOT 函数 14044 -> **14070**、`嵌套定义` 回退 15 -> 10，0 崩溃。
- **类属性求值补上“类体可见性”**：非 const 类属性在建类时按源码求值，现在能看见**前面定义的方法/属性**
  （`value = property(_get, _set)` ✅）；`codec = codec` 这种同名赋值按 Python 语义取**模块全局** ✅。
  引用后面才定义的名字仍整类源码回退 ✅；AOT 比例从 0.952 回到 **0.964**（0 崩溃）。
- **并发压缩路数可配**：`[build] jobs` / `--jobs N` / `CRFT_JOBS`（优先级 CLI > 环境变量 > 配置）——
  `0` 自动、`1` 串行，低配机器/CI 限流不必再吃满 8 路；载荷日志改为“N 路并发”（本来就是线程）；
  `crft info` 也会显示当前设置。非法值（负数/非整数）按用法错误退出（码 3）。
- **质量门加「AOT 覆盖率扫描（崩溃 = 0）」**：642 个标准库模块 + pip 全量编译，任何崩溃都 FAIL；
  同时给编译成功数加护栏（当前 640/642；掉 10 个以上判异常）。单元测试只覆盖挑出来的语料，
  这一步才回答「没被挑中的模块会不会崩」。
- **模块级不支持的语句/表达式只回退这一条**：`type X = ...`、`TEMPLATE = t"..."` 这类以前会让
  **整个模块**回退；现在按**源码位置整段执行**（模块级语句的语义就是在模块字典里执行）+
  建 IR 前用 `builder` 试建一次探测表达式级不支持；`if cond: async def f(): ...` 也登记成回退 site。
  覆盖率：模块级回退 8 -> 2，函数 AOT 标准库 13791 -> 14040，0 崩溃。
- **控制流里的回退 def 不再拖垮整个模块**：`if cond: def gen(): yield` 这类 def 编译不了时，
  以前 codegen 走到 `funcdef` 报“嵌套定义（未登记）” / 建 IR 时撞上 `yield` -> **整个模块回退**；
  现在注册 `inner_sites` 回退项 ✅，建 IR 时把这类 def 换成 `FallbackDef` 占位 ✅，codegen 在**语句位置**
  用 `PyRun_String` 执行源码 ✅ —— 模块继续 AOT（覆盖率：标准库 +71 个函数，pip +78 个函数）。
- **模块体里的 `def` 必须按源码位置绑定**（两处真 bug）：
  - 回退函数（生成器/装饰器…）以前在**模块体之后**统一 exec -> 模块级 `VALUES = list(gen())`
    报 `NameError: name 'gen' is not defined`；现在顶层回退 def 在**源码位置**执行（IR `fallback_def`），
    “先用后定义”仍然 `NameError`（与 CPython 一致）；
  - 模块级 `async def` 以前**直接跳过** -> 引用它 `NameError`；现在按源码位置 exec（回退原因
    「async 函数」）。
  - 实测：生成器/装饰器（`@contextmanager`）/`async def` 三种模块体用法全部正确。
- **重名顶层函数导致 import 期 `NameError`**：
  ```python
  def f(): return 1
  x = f()
  def f(): return 2
  ```
  旧口径把重名 def 都做成“模块体之后 exec 的回退函数” -> 模块体里的 `x = f()` 报
  `NameError: name 'f' is not defined`（Python 语义应是 `x == 1`）。现在这类模块**整模块源码回退**，
  实测产物输出 `x=1` / `f2=2`；覆盖率重扫 0 崩溃。
- **`verify` 默认冒烟会明说“不是应用真实入口”**：默认只验运行时/载荷能起来（内置 `crft_smoke`），
  以前 PASS 容易被当成“应用已验证”；现在 PASS 后追加提示「要跑应用真实入口加 --entry」。
- **`crft info` 显示上次构建摘要**：产物路径/体积、AOT 覆盖率、`missing_tops`、空的 `include_files` 模式、
  `report.json` 路径 —— 报“产物不对/为什么缺模块”时不用再去翻 report。没有构建过会明说。
- **`doctor` 补 site-packages 与 `include_modules` 检查**：site 根不可用（构建会直接失败）判 ❌；
  声明的 `include_modules` 在 site 根里找不到时判 ❌ 并列出模块名（构建只会 warning，产物运行才报错）。
- **`crft doctor` 也体检项目**：找到 `crft.toml` 时额外检查项目配置能否解析、入口源码/入口属性、
  项目目录可写、严格 AOT 后端是否匹配；`include_files` 空模式只给 ⚠️ 提示（构建本来也只警告）。
- **重建时文件被占用不再“静默卡 30 秒”**：产物正在运行 / 杀毒扫描时，拼装阶段会打印
  “等待文件释放（拼装 onefile 产物）：产物可能正在运行或被杀毒软件扫描…”。并发构建的锁提示也
  去掉了裸 `[Errno 13]`，改成“同一项目不支持并发构建 + 等它结束”的可操作说明。
- **构建目录不可写时报中文错误**：只读源码目录（CI checkout / 只读共享盘）以前直接抛 `PermissionError`
  traceback（退出码 1，用户看不懂）。现在建目录后写一个探针文件，失败给出“构建目录不可写 … 只读源码目录
  请先复制到可写位置再构建”。
- **UNC 路径（`\\server\share\...`）构建失败**：cmd 的 `cd` 报 “CMD does not support UNC paths as
  current directories.”。stub 编译改用 `pushd`（cmd 自动映射临时盘符、进程退出即消失），UNC 构建与运行都通。
- **长路径（>260）构建不再死在 MSVC 里**：cmd 的 `cd /d` 报 “The current directory is invalid.”、
  ml64 的 /Fo 报 A1009 —— 现在 cmd 用 8.3 短路径 `cd`、输出保持相对名；同时构建期检查产物路径长度，
  超 MAX_PATH 会警告“这个 exe 启动时会报 WinError 206”。
- **换图标必须重编 stub** 的端到端断言：stub 指纹覆盖图标内容（mtime + size + sha256），
  换一个图标后产物 sha256 必须变化；防止“旧 stub 被复用 -> 图标没换”的静默错误。
- **增量构建 correctness 有端到端断言**：改一个模块重编 -> 产物反映新值；并且**增量产物与全量重建逐字节一致**
  （缓存命中最容易出的错是“旧字节被复用”，这条不变量直接把它钉住）。
- **`report.json` 字段在 README 文档化**（CI 契约）：产品/产物/体积/sha256、模块分类、覆盖率明细、
  `missing_tops`、`empty_include_patterns`、`project_data_files`、`third_party_tops`、耗时等 25 个字段；
  `test_onedir_extras` 增加 key 集合断言，字段被误删会直接让门禁失败。
- **项目模块语法错误的行号直接进构建失败信息**：以前只报 `项目 .py 编译失败：app/bad.py`，
  还要再跑 `crft explain` 才知道第几行。现在解析失败会带 `（第 1 行：invalid syntax）`。
- **`.ico` 内容非法要等到 rc.exe 才炸**：把 PNG/文本改名成 `.ico` 时，以前一路进到资源编译，
  报 `RC2175 ... is not in 3.00 format`（看不懂，还在构建后半段）。现在配置校验阶段就看 ICO 头
  （`00 00 01 00 <数量>` + 目录项长度），给出中文错误并退出 3。
- **`crft build --quiet`**：只保留警告/错误 + 精简摘要（产物 + 体积 + 总耗时）；进度行、阶段耗时表、
  `[payload]` 统计全部静默 —— CI 日志不再几十行。警告仍然必须可见（实测 include_files 拼错照样提示）。
- **构建摘要按产物分别给出体积**：多目标（onefile + onedir）以前只有聚合的 `产物大小`，分不清谁大；
  现在每个产物一行 + 人类可读单位（`14.8 MB（15537865 字节）`），`report.json` 新增 `artifacts`。
- **项目顶层包被站点同名包覆盖**：第三方包 `import mytop`、站点里也有 `mytop` 时，站点版本会被收进
  载荷并覆盖项目条目 -> 产物打印站点版本（实测 `dep-site`，应为 `dep-project`）。现在项目根下的
  包/模块自动登记为 `project_tops`：站点同名包跳过，第三方引用时按需补收项目版本（.pyc 回退）。
- **`exclude_modules` 的子模块前缀不生效**：`is_excluded_module` 支持 `pkg.tests` 前缀，但收集器
  只拿**顶层包名**去比 -> 写 `exclude_modules = ["pkg.tests"]` 时整个 `pkg` 照收（或整包被裁），
  子模块裁不掉。现在 `_collect_package_dir` 按文件/目录的模块路径判定，子模块与包数据一起跳过。
- **`native_in_package` 覆盖能把解释器本体甩掉**：用户只写 `["zlib1.dll"]` 时，载荷缺
  `python3xx.dll` / `python3.dll` -> 产物直接起不来（没有任何提示）。现在覆盖是**追加**语义：
  缺的必需项自动补回并打印警告。
- **裁剪警告的判定和实际裁剪口径不一致**：警告只做集合交集 -> `exclude_modules` 的前缀写法
  永远不告警；`exclude_packages` 也不参与。现在统一成一个判定（前缀 / 精确名分清楚），
  并在 README 里把四个裁剪键的语义写明确。
- **`[payload] exclude_stdlib` 对“顶层单文件模块”不生效**：条目名是 `wave.pyc`，裁剪检查却拿
  `wave.pyc` 去比 `wave` -> 永远匹配不上（包目录能裁掉，单文件模块裁不掉）。构建还会打印
  “项目 import 了被裁掉的模块”警告，但载荷里明明还有 —— 现在比较前先剥掉 `.pyc` 后缀；
  内层 `pythonXY.zip` 的收集路径同样修正。
- **入口崩溃时，之前 `print` 的缓冲内容全丢**：入口抛异常时 stub 直接 `return 4`、跳过
  `Py_FinalizeEx` -> stdout 缓冲区没冲 -> 崩溃日志里看不到“崩之前发生了什么”。现在 Python 失败
  路径（入口异常 / async 入口误用）先摘下异常、flush stdout/stderr、再挂回去，然后才打印失败信息。
- **GUI 产物的错误日志在只读目录静默失败**：`stub_error.log` 只写 exe 同目录，装进 Program Files
  这类位置时写不进去，弹窗却仍说“详细日志已写入同目录”。现在优先 exe 目录、失败时回退到
  `%TEMP%\crft_<exe>_stub_error.log`，弹窗显示**实际路径**；都写不了时如实提示。
- **`async def main` 直接当入口会静默成功**：入口返回协程对象，以前被当成“非 int 返回值”忽略 ->
  进程退出 0（只在 stderr 留 `coroutine was never awaited` 警告）—— CI 假绿。现在明确报错
  （退出码 3 + 提示用 `asyncio.run` 包一层）；同步入口里 `asyncio.run` 的返回值仍按退出码处理。
- **`multiprocessing` 在产物里会递归爆进程**：`sys.frozen=True` 时 stdlib 用
  `[sys.executable, "--multiprocessing-fork", k=v...]` 调起子进程，产物会**再跑一遍应用入口**
  -> Pool/Process 递归 spawn（实测差点把机器打满）。现在引导模块识别该参数并交给
  `multiprocessing.freeze_support()`；实测 `Pool(1).map(...)` 在产物里返回 9。
- **`--full` 的性能基准没有回归护栏**：跑出来多少都算 PASS。现在 `bench_aot.py` 支持 `--min-geo R`
  （GEO 低于下限即 FAIL），`check.py --full` 带 `--min-geo 1.10` —— 实测噪声 ±0.02（1.30~1.44 是
  机器降频/缓存差异），真正的回退会掉到 1.0 附近，因此这个下限足够保守。
- **`include_files` 模式拼错会静默漏包**：显式声明却匹配不到文件时以前什么都不说 -> 运行期
  `FileNotFoundError`。现在构建会警告“这些 include_files 模式没有匹配到文件”，`report.json` 新增
  `empty_include_patterns`（只警告不拦构建，与 `missing_tops` 同口径）。
- **`crft info` 看不到“第三方包从哪里找”**：漏包时最常问的就是这个。现在 info 会列出实际使用的
  **site 根**（用户 site / 系统 site / `CRFT_SITE_PACKAGES`），顺序与收集一致。
- **项目里的数据文件不会进载荷**：应用用 `Path(__file__).with_name("data.txt")` 读模板/词表时，
  产物启动就 `FileNotFoundError`（项目只收 `.py` 模块）。新增
  `[payload] include_files = ["app/*.json"]`（相对项目根的 glob），文件按相对路径进载荷，
  运行期由 VFS 读；`report.json` 的 `project_data_files` 可核对。CLI 也可用 `--include-file "app/*.txt"`
  （可重复、与配置合并去重、同样校验）；`crft info` 会显示「数据文件」。
- **`crft verify --exe <onedir 目录>` 报“产物不存在”**：目录明明在，只是里面才是 exe。现在给目录时
  自动选里面唯一的 `.exe`（多个时列出候选让你指定）；`--exe <exe>` 行为不变。
- **`importlib.resources` 读不了打进包的**数据文件**：包数据条目用 ZSTD 存，产物里 zipfile 解压 ZSTD
  依赖 `compression.zstd`（在 zipfile 导入那一刻尝试导入，引导模块早期导入时扩展还没装好）->
  `RuntimeError: Compression requires the (missing) compression.zstd module`。
  现在只有原生二进制（`.pyd`/`.dll`/…）用 ZSTD，其它条目一律 DEFLATE（zipfile 原生支持）；
  实测 openpyxl 产物只增大 **+20 KB（+0.08%）**。
- **产物里 `importlib.metadata` 查不到已打包的第三方包版本**：只收了代码、没收集器的
  `*.dist-info/METADATA` -> `pluggy.__version__`（内部调 `metadata.version("pluggy")`）直接
  `PackageNotFoundError`。现在把 METADATA 一起收进载荷（自定义 site 根也认）；
  且 METADATA 用 DEFLATE 存 —— zipfile 的 ZSTD 解压依赖 `compression.zstd`，产物里不一定有。
  同时把 `entry_points.txt` 一起收进载荷：产物里 `importlib.metadata.entry_points(group=...)` 能发现插件、
  `EntryPoint.load()` 能加载。
- **`import` 了没装的第三方模块，构建期几乎没有提示**：只有一行 payload 日志，`report.json` 里看不到，
  CI 只能等运行时 `ModuleNotFoundError`。现在构建末尾打印明确**警告**（不拦构建 —— 可选依赖常见），
  `report.json` 新增 `missing_tops`；项目自己的顶层包（未解析的子模块）不会误报。
- **中文 Windows 控制台下 `--full` 的探针 / 克隆自检会“假 FAIL”**：这些脚本直接 `print("… ✅")`，
  子进程 stdout 是 cp936 -> `UnicodeEncodeError` -> 门里看起来是探针/克隆失败（实际是脚本自己崩了）。
  现在 `check.py` 给所有子进程设 `PYTHONIOENCODING=utf-8`，探针/克隆自检/基准脚本自身也先切 UTF-8 输出；
  cp936 模拟下 `check_clone.py` 与探针都能正常跑完。`scripts/coverage_report.py` / `probe_frozen.py`
  也补了同样的 UTF-8 输出切换（覆盖率报告里的 ✅ 同样会让脚本崩），并加了静态守护测试。
- **`entry` 属性拼错要等产物启动才报**：`entry = "app.main:mian"` 以前能构建成功，运行期才
  “入口模块缺少属性”（退出码 3）。现在构建期做一次宽松的**静态检查**（模块里任何位置都没有这个
  绑定就失败）；`exec` / `globals` / 模块 `__getattr__` / `import *` 动态注入会自动跳过。
- **`CRFT_CONFIG` 环境变量不生效**：文档写着“优先级最高”，但只有 `defaults` 导入期认它，
  构建期 `apply_policy(cfg.policy)` 会覆盖。现在统一到 `find_config`（`--config` > `CRFT_CONFIG` > 向上查找）；
  指向的文件不存在会给出明确错误。
- **从别的目录 `--config` 构建时裁剪表被静默忽略**：`apply_policy(cfg.policy)` 在“收集”之后才调，
  收集阶段用的还是 defaults 导入时（cwd 配置）的旧表；`payload.PROJECT_TOPS` 还有模块级别名，
  永远停在导入时的值。现在构建开始就应用策略、`project_tops` 动态读取；
  实测 `project_tops` / `exclude_packages` 在 `--config proj/crft.toml`（cwd 是父目录）下也生效。
  `apply_policy` 同时改成**全量重置**（同一进程连续构建不会粘住上一轮的裁剪表；`native_in_package` 空值回内置默认）。
- 顺带补了控制台 UTF-8 的端到端测试（中文/emoji 的 stdout/stderr/argv/stdin，原先只有路径测试）。
- **`explain --json` 找不到“哪个模块整体回退”**：模块级回退（例如语法错误）只出现在人读输出和
  `reasons[]` 里，CI 只能看到 `ratio=0`。现在 `modules[]` 带 `module_ok` / `module_reason`，
  并新增 `module_fallbacks[]`（模块 / 原因）。
- `[payload] qt_keep_plugins` 一直是**未接线的预留项**（Qt 插件最小集没实现）：现在设置时会提示“预留项”，
  不再让人误以为生效。
- **动态导入的依赖没法显式声明**：静态扫描看不见 `''.join(['plug','gy'])` 这种 import，
  以前只能“靠宿主机器上装着”，换台机器就 `ModuleNotFoundError`。新增
  `[payload] include_modules = ["pluggy"]`（顶层模块名清单），把这类依赖收进载荷；
  写成包内路径会报错，标准库名会提示无需声明。CLI 也可用 `--include-module pluggy`（可重复）；
  `crft info` 与 `crft deps --json` 都会显示这一项。
- **启动期仍会执行宿主用户 site 的 `sitecustomize`**：Python 在 `Py_Initialize` 里就会 import 用户 site
  的 `sitecustomize`，比引导模块早；现在 stub 在**映射解释器之前**用 `_wputenv_s` 设 `PYTHONNOUSERSITE`
  （实测：映射之后再 `SetEnvironmentVariableW` 不生效 —— `sys.flags.no_user_site` 仍是 0）。
- **运行期会悄悄用宿主用户 site 的包**：拼出来的动态 import（静态扫描看不见）会从**构建机**的
  用户 site 捡到包 -> 本机可跑、换台机器 `ModuleNotFoundError`（实测 pluggy）。
  现在引导模块默认把用户 site 从 `sys.path` 摘掉（A 形态解释器不认 `PYTHONNOUSERSITE`），
  `CRFT_ALLOW_USER_SITE=1` 可显式放行；stub 同时设置 `PYTHONNOUSERSITE` 作为 B 形态兜底。
- **`pip install --user` 的包被静默漏收**：第三方收集只认 `sysconfig` 的 purelib（系统 site），
  用户 site（Windows 非管理员 pip 的默认落点）里的包只打印一行“找不到”就继续；
  产物其实是从**构建机**的用户 site 捡到包的，换台机器就 `ModuleNotFoundError`。
  现在系统 + 用户 site 一起收（用户 site 在前，与解释器 `sys.path` 一致），`CRFT_SITE_PACKAGES` 支持多根。
- **配置拼错不报错**：`[build] target`（少个 s）会用默认值构建、`[payload] exclude_module` 静默无效；
  现在未知项直接报错并给最接近的名字，纯附加项（如 `[project] description`）打印“已忽略”提示；
  `targets = []` 也报错（以前静默按 onefile 构建）。
- **`--strict-aot` 配 pyc 后端等于没检查**：以前静默 PASS；现在报用法错误（退出码 3），
  因为 pyc 后端一个函数都不 AOT。
- `[compiler] scope / packages / skip` 是 PLAN 里的预留项：设置时打印“还没实现”，避免误以为生效。
- **TOML 类型不校验导致“静默写反”**：`console = "false"`（带引号）以前走 `bool("false")` -> `True`，
  窗口/控制台形态正好相反；`targets = "onedir"` 被 `list()` 拆成字符 -> “未知构建目标：o”；
  `exclude_modules = "json"` 被 `tuple()` 拆成字符 -> 静默裁掉以 j/s/o/n 开头的模块。
  现在 `[project]` / `[build]` / `[compiler]` / `[payload]` 的布尔、字符串、字符串数组都有类型校验并给出改法。
- **`name` / `version` 里的路径字符会把产物写错地方**：实测 `name = "../evil"` 时构建成功，
  产物落到 `build/`（`build/public` 之外），`verify` 又按 glob 取到**旧产物**并 PASS；
  现在配置阶段直接拒绝（文件名保留字符 / 空值），`verify` 也改为先按 `<name>_<version>` 精确找产物。
- **`--icon` 非 `.ico` 会拖到 rc.exe 才报错**：配置文件早就校验，CLI 覆盖却只查“文件存在”，
  于是一路进到 `RC2175 ... is not in 3.00 format`；现在两条路共用同一份校验（存在 / `.ico` / 非空）。
- **`crft verify --exe` 也要求 crft.toml**：发行/CI 机器上只有产物时被“找不到 crft.toml”挡住；
  现在只给 `--exe` 就不需要配置（两者都没有时才报用法错误）。
- **项目模块与标准库同名**：`json.py` 会被标准库包盖住、`json/` 包会覆盖标准库条目——
  实测后者让产物 `bootstrap 装载失败`（启动即崩）；现在构建期直接失败并给出改名建议。
  同时 `python -m crft` 从项目根运行时不再被项目里的 `json.py` 搞崩（启动时把 cwd 从 `sys.path` 摘掉）。
- **入口退出码恒为 0**：`def main(): return 1` 或 `sys.exit(2)` 的打包产物以前都以 0 退出，
  `verify --entry` 因此对“业务失败”判 PASS；现在入口返回 `int` 就是进程退出码、
  `SystemExit` 按 CPython 顶层语义翻译（None→0 / int→N / 其他打印后 1），其他异常仍是 4；
- 类里同名方法（`@property` + `@x.setter`）导致 C 重定义；
- 超长字符串字面量触发 `C2026`；
- `finally` 体被复制多份导致标签重定义/未定义（改为按副本重命名标签并克隆分派项）；
- 建类时命名空间缺 `__module__`（`typing` 相关库直接 `KeyError`）；
- 打包产物擅自 `chdir` 到 exe 目录（命令行工具的相对路径全失效）；
- `.gitignore` 的裸 `build/` 规则把 `src/crft/build/` 源码包整个忽略（克隆下来无法构建）。

### 已知限制

- **生成器 / `async`** 走源码回退：语义正确、无 AOT 加速（占剩余回退约 78%，见 `docs/ROADMAP.md` #203）；
- **AOT 帧不进 traceback**：入口是 C 代码、没有 Python 帧（#205）；建议 `raise ... from ...` 或把上下文拼进消息；
- 单个函数生成的 C 超过 120 KB 自动回退（避免 MSVC 构建卡死，#185）；
- 真实包探针受「批量加载偶发崩溃」影响，78 个模块中可稳定覆盖 61 个（#212 / #217）。

### 未决定

- **许可证**：仓库尚未声明 LICENSE（需要项目所有者选择），`pyproject.toml` 也还没有 `license` 字段。