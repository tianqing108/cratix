"""一键质量门 ✅ —— 测试 ✅ + 构建 ✅ + 严格 AOT ✅ + 基准 ✅。

用法 ✅：
    python scripts/check.py                 # 全跑 ✅
    python scripts/check.py --skip-bench    # 跳过基准（快 ✅）
    python scripts/check.py --record        # 顺带把基准记进历史 ✅

**为什么要有它** ✅：这几件事必须**每次都一起**跑 ✅ ——
测试绿 ✅ 但构建坏了 ✅ / 构建好 ✅ 但性能掉了 ✅ 都是"假绿" ✅。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _env():
    """**cratix 没装进环境** ✅ -> 子进程统一走 `src` ✅（否则 `python -m cratix` 找不到模块 ✅）。"""
    env = dict(os.environ)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = str(ROOT / "src") + ((os.pathsep + existing) if existing else "")
    # 子进程（探针/克隆自检/基准）会打印 ✅ ❌；中文 Windows 控制台是 GBK -> 统一 UTF-8。
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run(title: str, command: list, cwd: Path | None = None) -> tuple:
    """跑一步 ✅ —— 打印耗时与结果 ✅（失败不抛 ✅，交给调用方汇总 ✅）。"""
    print("")
    print("=== " + title + " ===")
    start = time.perf_counter()
    proc = subprocess.run(command, cwd=str(cwd or ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=_env())
    elapsed = time.perf_counter() - start
    ok = proc.returncode == 0
    tail = (proc.stdout or "").strip().splitlines()[-6:]
    for line in tail:
        print("  " + line)
    if not ok:
        for line in (proc.stderr or "").strip().splitlines()[-8:]:
            print("  ! " + line)
        # **失败要能复盘** ✅：以前只打最后几行 ✅ -> 具体哪个测试失败被截掉 ✅
        # （实测：某轮门禁只显示 "! FAILED (failures=1)" ✅，重跑又全绿 ✅，完全查不出是哪个 ✅）。
        # 现在把整份输出落盘 ✅，并把失败/错误行摘出来 ✅。
        try:
            safe = "".join(c if (c.isalnum() or c in "_-") else "_" for c in title)[:40]
            fail_log = ROOT / "build" / ("check-fail-" + safe + ".log")
            fail_log.parent.mkdir(parents=True, exist_ok=True)
            fail_log.write_text(
                "# " + title + chr(10) + chr(10)
                + "## stdout" + chr(10) + (proc.stdout or "") + chr(10) + chr(10)
                + "## stderr" + chr(10) + (proc.stderr or ""),
                encoding="utf-8",
            )
            highlights = [
                line.strip()
                for line in ((proc.stdout or "") + chr(10) + (proc.stderr or "")).splitlines()
                if line.startswith(("FAIL:", "ERROR:", "FAILED"))
            ][:12]
            for line in highlights:
                print("  ! " + line[:200])
            print("  ! 完整输出：" + str(fail_log))
        except OSError:
            pass
    print("  -> " + ("PASS" if ok else "FAIL") + "  (%.1f s)" % elapsed)
    return ok, elapsed


def main() -> int:
    import time as _time
    _wall_start = _time.perf_counter()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true",
                        help="完整模式：额外跑第三方包探针 + 性能基准 + 克隆自检（默认只跑快速步骤）")
    parser.add_argument("--skip-bench", action="store_true", help="跳过基准 ✅")
    parser.add_argument("--record", action="store_true", help="把基准写入历史 ✅")
    args = parser.parse_args()

    python = sys.executable
    steps: list = []
    if args.full and not args.skip_bench:
        # **性能回归护栏** ✅：GEO 低于 1.10 才 FAIL ✅ —— 实测噪声 ±0.02（1.30~1.44 是机器状态差异 ✅），
        # 真正的回退（快路径失效/多一次装箱）会掉到 1.0 附近 ✅。
        bench_cmd = [python, "tests/bench/bench_aot.py", "--repeat", "5", "--history", "3",
                     "--min-geo", "1.10"]
        if args.record:
            bench_cmd.append("--record")
        steps.append(_run("性能基准", bench_cmd))

    # **基准放最前面**：它对机器负载最敏感。实测同一份代码，跑在一堆重活后面报 GEO 1.30，
    # 放在最前面报 1.35 —— 差的不是代码而是机器状态（CPU 降频、缓存被挤）。
    # 所以：基准第一、测试其次、探针与克隆自检最后。
    # **并行跑测试模块**（#480）：默认最多 4 路（按 CPU 核数收敛），`CRATIX_TEST_JOBS=1` 可强制串行。
    # 实测：176 个模块串行约 42 min -> 4 路约 14 min（全部 0 失败）。
    _test_jobs = int(os.environ.get("CRATIX_TEST_JOBS", "0") or 0)
    if _test_jobs <= 0:
        _test_jobs = max(1, min(4, (os.cpu_count() or 4) - 1))
        os.environ["CRATIX_TEST_JOBS"] = str(_test_jobs)
    steps.append(_run("单元测试", [python, "scripts/run_tests.py", "--top", "15", "--jobs", str(_test_jobs)]))
    # **两个示例都过门** ✅：`hello` 最小 ✅ `stats` 更接近真实 CLI ✅
    # （枚举 ✅ 类 ✅ `try/finally` ✅ `argparse` ✅ `json` ✅ 都覆盖到了 ✅）
    for _name in ("stats", "notes"):
        _ex = ROOT / "examples" / _name
        steps.append(_run("示例工程构建（" + _name + " · 严格 AOT）",
                          [python, "-m", "cratix", "build", "--config", "cratix.toml",
                           "--backend", "aot", "--strict-aot"], cwd=_ex))
    # **仓库自检**：src 下的每个 .py 都必须**被 git 跟踪** ✅（#209 ✅）——
    # 曾经 `.gitignore` 里的裸 `build/` 把 `src/cratix/build/` 这个**源码包**整个忽略了 ✅，
    # 于是"克隆下来根本构建不了" ✅，而本地一切正常 ✅ -> 必须有自动化守住 ✅。
    def _tracked_sources_ok() -> bool:
        import subprocess as sp

        try:
            out = sp.run(["git", "ls-files"], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
        except (OSError, sp.SubprocessError):
            return True  # 不是 git 仓库（比如源码包发布）就跳过
        if out.returncode != 0:
            return True
        tracked = set(out.stdout.split())
        missing = [
            p.relative_to(ROOT).as_posix()
            for p in (ROOT / "src").rglob("*.py")
            if "__pycache__" not in p.parts and p.relative_to(ROOT).as_posix() not in tracked
        ]
        if missing:
            print("  [自检] 有源码文件未被 git 跟踪：" + ", ".join(missing[:6]))
            return False
        return True

    # 与 `_run` 的返回形状一致 ✅：`(ok, elapsed)` ✅
    # **文档自检**：文档引用的仓库路径/相对链接必须真实存在（约 0.1 s）
    steps.append(_run("文档自检（路径与链接有效）", [python, "scripts/check_docs.py"]))
    _selfcheck_ok = _tracked_sources_ok()
    print("")
    print("=== 仓库自检（src 下源码都已入库） ===")
    print("  -> " + ("PASS" if _selfcheck_ok else "FAIL"))
    steps.append((_selfcheck_ok, 0.0))
    # **AOT 覆盖率门** ✅：642 个标准库模块 + pip 全量编译 ✅，**崩溃必须为 0** ✅
    # （单元测试只覆盖挑出来的语料 ✅；真崩溃往往藏在没人测的模块里 ✅）。
    steps.append(_run("AOT 覆盖率扫描（崩溃 = 0）", [python, "scripts/check_coverage.py"]))
    example = ROOT / "examples" / "hello"
    steps.append(_run("示例工程构建（严格 AOT）",
                      [python, "-m", "cratix", "build", "--config", "cratix.toml",
                       "--backend", "aot", "--strict-aot"], cwd=example))
    exe = example / "build" / "public" / "hello_0.1.0.exe"
    if exe.is_file():
        steps.append(_run("产物冒烟运行", [python, "-m", "cratix", "verify",
                                      "--config", "cratix.toml", "--zero-disk"], cwd=example))
        # **真实入口也要能起来**（冒烟入口只验运行时/载荷）——约 1 秒，放门里很划算
        steps.append(_run("产物真实入口运行", [python, "-m", "cratix", "verify",
                                        "--config", "cratix.toml", "--entry"], cwd=example))
    # **真实第三方包探针** ✅（可选 ✅ —— 没装 pip 就自动跳过 ✅）——
    # 覆盖率只回答"编了多少" ✅，这一步回答"**编出来的对不对**" ✅
    # （#168~#172 的六个真 bug 全是它抓出来的 ✅）。
    # **限 20 个、每批 10 个** ✅ —— 一批里加载太多 `.pyd` 会累积崩 ✅（见 #188 ✅）
    # **门里只跑一小批** ✅ —— `--limit 20 --batch 10` 要 570 秒 ✅（门总时长翻倍 ✅）；
    # 门要**天天跑得快** ✅，全量 80 个模块的扫描留给手动/夜间任务 ✅（见 ROADMAP #188 ✅）。
    # **默认不跑探针**：它要 ~230 秒，而门的主要价值是"改了代码立刻知道有没有坏"。
    # 探针属于"夜间/发版前"的检查，用 --full 打开（README 有说明）。
    if args.full:
        # **四个包的探针并行跑**：它们彼此独立，串行要 540 s，并行只要最长那个（约 210 s）。
        # 每个包只取一小批（够发现"编出来的对不对"，又不至于让门太长）。
        import concurrent.futures as _cf

        _probe_jobs = []
        for _pkg, _limit in (("pip", 10), ("_pytest", 10), ("openpyxl", 8), ("pluggy", 8)):
            _probe_jobs.append(("第三方包探针（" + _pkg + "）",
                               [python, "scripts/probe_package.py", "--package", _pkg,
                                "--limit", str(_limit), "--batch", "5", "--strict"]))
        if _probe_jobs:
            with _cf.ThreadPoolExecutor(max_workers=len(_probe_jobs)) as _ex:
                _futs = [_ex.submit(_run, t, c) for t, c in _probe_jobs]
                for _fut in _futs:
                    steps.append(_fut.result())
    if args.full:
        # **克隆自检**：干净克隆 + 用克隆自己的 src 构建示例 + 跑一组测试（约 40 s）
        # 它抓的是"本地正常、克隆才炸"的一类问题（#209）；夜间任务里跑一次就够。
        steps.append(_run("克隆自检（干净克隆可构建）", [python, "scripts/check_clone.py"]))

    total = sum(elapsed for _ok, elapsed in steps)
    # **并行步骤会让"之和"大于墙钟**（探针是并发的）-> 两个都报，别让读者误解
    wall = _time.perf_counter() - _wall_start
    failed = []
    for index, (ok, _elapsed) in enumerate(steps, 1):
        if not ok:
            # 具体哪一步上面已打印 PASS/FAIL；这里只报序号（步骤数会变，别写死标题）
            failed.append("第 " + str(index) + " 步")
    print("")
    print("=" * 60)
    print("总耗时 %.1f s（墙钟；各步骤之和 %.1f s）" % (wall, total))
    if failed:
        print("质量门：FAIL ✅ -> " + ", ".join(failed))
        return 1
    print("质量门：PASS ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())