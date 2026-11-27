"""**干净克隆自检** —— 用一份全新的 `git clone` 验证仓库是自洽的。

为什么需要 ✅（#209 ✅）：`.gitignore` 曾经写成裸的 `build/` ✅，
把 `src/cratix/build/` 这个**源码包**一起忽略了 ✅ —— 本地一切正常 ✅，克隆下来却**根本构建不了** ✅。
这类问题只有"换个干净目录真的构建一次"才暴露 ✅。

用法 ✅：
    python scripts/check_clone.py              # clone 到 <repo>/build/clone_check 并构建示例
    python scripts/check_clone.py --keep       # 保留克隆目录，便于排查
    python scripts/check_clone.py --work DIR   # 指定克隆位置

退出码 ✅：0 通过 ✅ / 1 失败 ✅ / 2 不是 git 仓库（跳过）✅。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys

# **中文 Windows 控制台是 GBK**：脚本里的 ✅ / ❌ 会 UnicodeEncodeError ✅ -> 统一先切 UTF-8 输出 ✅。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, OSError, ValueError):
        pass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(cmd, cwd, env=None, timeout=1800):
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout, env=env)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", default=str(ROOT / "build" / "clone_check"))
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--example", default="hello")
    args = parser.parse_args()

    if not (ROOT / ".git").exists():
        print("[clone-check] 不是 git 仓库，跳过")
        return 2

    work = Path(args.work)
    # **清理要可靠**：目录里可能有只读/占用文件 —— rmtree 失败就换个唯一名字
    # （不然 `git clone` 会报 "destination path already exists" ✅ 实测 ✅）。
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    if work.exists():
        work = work.with_name(work.name + "_" + str(int(__import__("time").time())))
        print("[clone-check] 旧目录清不掉，改用 " + str(work))
    work.parent.mkdir(parents=True, exist_ok=True)

    print("[clone-check] 克隆到 " + str(work))
    proc = _run(["git", "clone", "--quiet", str(ROOT), str(work)], ROOT, timeout=600)
    if proc.returncode != 0:
        print("[clone-check] 克隆失败：\n" + (proc.stdout + proc.stderr)[-1500:])
        return 1

    # **关键**：用**克隆自己的 src** ✅ —— 用原仓库的 src 会掩盖"克隆缺文件"的问题 ✅（实测踩过 ✅）。
    env = dict(**{k: v for k, v in __import__("os").environ.items()})
    env["PYTHONPATH"] = str(work / "src")
    env["PYTHONIOENCODING"] = "utf-8"

    example = work / "examples" / args.example
    print("[clone-check] 构建示例 " + args.example + "（严格 AOT）")
    proc = _run([sys.executable, "-m", "cratix", "build", "--config", "cratix.toml",
                 "--backend", "aot", "--strict-aot"], example, env=env)
    ok_build = proc.returncode == 0
    print("[clone-check] 构建：" + ("PASS" if ok_build else "FAIL"))
    if not ok_build:
        print((proc.stdout + proc.stderr)[-2000:])

    print("[clone-check] 在克隆里跑一组快速测试")
    proc = _run([sys.executable, "-m", "unittest", "tests.test_new_features"], work, env=env, timeout=1800)
    ok_tests = proc.returncode == 0
    print("[clone-check] 测试：" + ("PASS" if ok_tests else "FAIL"))
    if not ok_tests:
        print((proc.stdout + proc.stderr)[-2000:])

    if not args.keep:
        shutil.rmtree(work, ignore_errors=True)

    ok = ok_build and ok_tests
    print("[clone-check] 结论：" + ("PASS ✅" if ok else "FAIL ❌"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
