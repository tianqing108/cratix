"""AOT 覆盖率门 ✅ —— 扫标准库（+ pip 如有 ✅），**崩溃必须为 0** ✅。

用法 ✅：`python scripts/check_coverage.py`

**为什么进质量门** ✅：单元测试只覆盖我们**挑出来**的语料 ✅；真崩溃往往藏在
没人测过的标准库模块里 ✅（历史上 642 个模块全量扫描抓出过多起 ✅）。
这一步**不写文档**（写文档用 `scripts/coverage_report.py --write` ✅），只判定 ✅。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import coverage_report as cr  # noqa: E402  （同目录脚本 ✅）


def _line(label: str, data: dict) -> str:
    return (label + "：编译成功 " + str(data["ok"]) + " / " + str(data["total"])
            + "（模块级回退 " + str(data["module_fallback"]) + "），函数 AOT "
            + str(data["aot"]) + " / 回退 " + str(data["fallback"])
            + "，崩溃 " + str(data["crashes"]))


def main() -> int:
    # **IR 结构自检也进这道门**：全量扫一遍时每个函数优化完都跑 validate()，
    # 形状不对会让该函数回退（原因带「IR 校验失败」）-> 下面单独判一条，
    # 而不是只靠"回退数没涨太多"这种间接信号。
    os.environ.setdefault("CRFT_IR_VALIDATE", "1")
    data = cr.collect()
    third = cr._third_party()
    data["third_party"] = third
    print("  " + _line("标准库", data))
    if third is not None:
        print("  " + _line("pip", third))
    problems = []
    if data["crashes"]:
        problems.append("标准库崩溃 " + str(data["crashes"]) + " 个模块")
    # **成功率护栏** ✅：不是要求 100% ✅（生成器/async 本来就会回退 ✅），
    # 但掉太多说明编译器退化了 ✅（当前 640/642 ✅ -> 阈值留 10 个余量 ✅）。
    if data["ok"] < data["total"] - 10:
        problems.append("标准库编译成功数异常：" + str(data["ok"]) + " / " + str(data["total"]))
    if third is not None:
        if third["crashes"]:
            problems.append("pip 崩溃 " + str(third["crashes"]) + " 个模块")
        if third["ok"] < third["total"] - 10:
            problems.append("pip 编译成功数异常：" + str(third["ok"]) + " / " + str(third["total"]))
    # **IR 结构自检失败**要单独报（哪怕没有崩溃、回退数也还在阈值内）
    for label, item in (("标准库", data), ("pip", third)):
        if not item:
            continue
        for reason in (item.get("func_reasons") or {}):
            if "IR 校验" in str(reason):
                problems.append(label + " 有函数 IR 结构自检失败：" + str(reason))
    if problems:
        print("  [coverage] " + "；".join(problems), file=sys.stderr)
        return 1
    print("  [coverage] 0 崩溃 ✅")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
