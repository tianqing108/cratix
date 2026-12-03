# 变更记录

格式：每个版本记录「新增 / 变更 / 修复 / 已知限制」。

## 0.1.0（未发布）

首个可用版本：**自研 AOT 编译器 + 单文件/目录发行版打包**。

### 变更
- **项目更名为 `crft`（原 `cratix`）**：包名、CLI、`CRFT_*` 环境变量、`crft.toml`、缓存目录与内部符号统一改名。
  `cratix_loader` → `crft_loader`、`_cratix_*` → `_crft_*`、`cratix_bootstrap` → `crft_bootstrap`。
  旧缓存目录（`%LOCALAPPDATA%\cratix\...`）不再读取；旧 `cratix.toml` 不再自动识别，请改名为 `crft.toml`。

### 修复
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