"""**IR 指纹门** —— 语料的「优化后 IR 形状」快照，变了就必须显式更新。

为什么需要它：折叠 / 语句简化 / 常量传播 / 站点过滤 这些改动**不改语义**，
但会悄悄改变生成的 IR 与 C。以前只能靠"盯着输出看"，或者等基准数字变化。
把每个函数的 IR 指纹（节点数 / 节点种类 / 名字绑定 / 整数读 / 优化遍命中）钉进文件后，
任何优化器行为变化都会在评审里以**可读的 diff** 出现。

用法：
    python scripts/ir_fingerprint.py           # 对比（不一致 -> 退出码 1）
    python scripts/ir_fingerprint.py --write   # 重新生成快照（改优化器后要人工确认 diff）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

GOLDEN = ROOT / "tests" / "golden" / "ir_fingerprint.json"


def _corpus_files():
    return sorted((ROOT / "tests" / "corpus").glob("*.py"))


def _function_rows(module, stem):
    """一个模块里每个 AOT 函数的 IR 指纹（与 `crft explain --ir` 同源）。"""
    from crft.compiler import ir as _ir

    rows = {}
    for gen in module.functions or ():
        body = list(getattr(gen, "body", ()) or ())
        if not body:
            continue
        nodes = list(_ir.walk(_ir.node("module", body=body)))
        kinds = {}
        bindings = {}
        int_loads = 0
        types: dict = {}
        for node in nodes:
            kinds[node.kind] = kinds.get(node.kind, 0) + 1
            if node.kind == "name":
                binding = node.get("binding") or "unknown"
                bindings[binding] = bindings.get(binding, 0) + 1
                if node.get("int_safe"):
                    int_loads += 1
                ty = node.get("ty")
                if ty:
                    types[ty] = types.get(ty, 0) + 1
        stats = dict(getattr(gen, "ir_stats", {}) or {})
        # 短键 + 紧凑字符串：快照要能进 diff，又不能压成几 MB。
        # **种类全留**（只按名字排序）：只留 top-N 会漏掉"小子类 ±1"这种折叠回归。
        top = sorted(kinds.items())
        rows[stem + "." + str(gen.func_name)] = {
            "n": len(nodes) - 1,
            "k": ",".join(kind + ":" + str(count) for kind, count in top),
            "b": ",".join(kind + ":" + str(count) for kind, count in sorted(bindings.items())),
            "i": int_loads,
            "t": ",".join(kind + ":" + str(count) for kind, count in sorted(types.items())),
            "p": int(stats.get("propagated") or 0),
        }
    return rows


def collect() -> dict:
    from crft.compiler import driver

    out = {}
    for path in _corpus_files():
        module = driver.compile_module(path, "corpus_" + path.stem)
        if not module.module_ok:
            continue
        out.update(_function_rows(module, path.stem))
    return dict(sorted(out.items()))


def _diff(old: dict, new: dict) -> list:
    lines = []
    for key in sorted(set(old) | set(new)):
        if key not in old:
            lines.append("+ " + key + "（新增函数）")
        elif key not in new:
            lines.append("- " + key + "（函数消失）")
        elif old[key] != new[key]:
            a = old[key]
            b = new[key]
            labels = {"n": "节点数", "i": "整数读", "p": "常量传播", "k": "节点种类", "b": "名字绑定", "t": "类型事实"}
            parts = []
            for field, label in labels.items():
                if a.get(field) != b.get(field):
                    parts.append(label + " " + str(a.get(field)) + " -> " + str(b.get(field)))
            lines.append("~ " + key + "：" + "，".join(parts))
    return lines


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    current = collect()
    if "--write" in argv:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(current, ensure_ascii=False, indent=1, sort_keys=True) + chr(10), encoding="utf-8")
        print("[ir] 已写入指纹：" + str(GOLDEN.relative_to(ROOT)) + "（" + str(len(current)) + " 个函数）")
        return 0
    if not GOLDEN.is_file():
        print("[ir] 缺少指纹文件：" + str(GOLDEN), file=sys.stderr)
        return 1
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    changes = _diff(golden, current)
    if changes:
        print("[ir] 优化后的 IR 形状变了（" + str(len(changes)) + " 处）：", file=sys.stderr)
        for line in changes[:40]:
            print("  " + line, file=sys.stderr)
        if len(changes) > 40:
            print("  ……还有 " + str(len(changes) - 40) + " 处", file=sys.stderr)
        print("[ir] 确认是有意改动后执行：python scripts/ir_fingerprint.py --write", file=sys.stderr)
        return 1
    print("[ir] IR 指纹一致（" + str(len(current)) + " 个函数）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
