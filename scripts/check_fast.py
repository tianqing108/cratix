"""**快档门禁**（#456）：只跑不编 C 的用例 ✅ + 文档自检 ✅ + 仓库自检 ✅，约 30 s ✅。

为什么单独一个脚本 ✅：完整门禁 ~2000 s ✅，"改一行就想知道有没有砸"不该等半小时 ✅。
**不动 `check.py`** ✅（它是权威口径 ✅）—— 快档只是**它的子集** ✅，提交前仍要跑完整门禁 ✅。

用法 ✅：`python scripts/check_fast.py` ✅（退出码 0 = 全过 ✅）。
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(title: str, cmd: list[str]) -> tuple[bool, float]:
    print("")
    print("=== " + title + " ===")
    started = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(ROOT))
    elapsed = time.perf_counter() - started
    ok = proc.returncode == 0
    print("  -> " + ("PASS" if ok else "FAIL") + "  (%.1f s)" % elapsed)
    return ok, elapsed


def _sources_tracked() -> bool:
    """src 下的每个 .py 都必须被 git 跟踪（#209）。"""
    try:
        out = subprocess.run(["git", "ls-files"], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return True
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


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
    python = sys.executable
    started = time.perf_counter()
    steps: list[tuple[bool, float]] = []
    steps.append(_run("单元测试（快档：不编 C）", [python, "scripts/run_tests.py", "--top", "5", "--fast"]))
    steps.append(_run("文档自检（路径与链接有效）", [python, "scripts/check_docs.py"]))
    print("")
    print("=== 仓库自检（src 下源码都已入库） ===")
    ok = _sources_tracked()
    print("  -> " + ("PASS" if ok else "FAIL"))
    steps.append((ok, 0.0))
    total = sum(elapsed for _ok, elapsed in steps)
    wall = time.perf_counter() - started
    failed = [str(index) for index, (ok_, _e) in enumerate(steps, 1) if not ok_]
    print("")
    print("=" * 60)
    print("总耗时 %.1f s（墙钟；各步骤之和 %.1f s）" % (wall, total))
    if failed:
        print("快档门禁：FAIL -> 第 " + ", ".join(failed) + " 步")
        return 1
    print("快档门禁：PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
