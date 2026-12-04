"""**C 体积指纹门** —— 生成的 C 大小被钉在 `tests/golden/c_sizes.json`。

为什么需要它：IR 指纹只看**优化后的 IR 形状**，看不到 codegen 的变化。
但第 7~8 轮（条件上下文、临时量复用）把 `re/_parser` 的 C 从 ~1.08 MB 压到 ~783 KB，
第 23 轮的一次实验又让 `pprint` / `random` 各涨了 ~20 KB —— 这类**只涨不降的体积回归**
以前只能靠人肉比对输出。

口径：每个语料文件的**模块级 C 文本字节数**（确定性：同一份源码 + 同一个编译器 -> 同一个数）。
改动 codegen 后跑 `--write` 重新固化；评审时看 diff 就知道体积是涨是跌。

用法：
    python scripts/c_size_fingerprint.py           # 对比（不一致时给出 diff）
    python scripts/c_size_fingerprint.py --write   # 重新固化
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
from typing import Dict, List, Tuple

ROOT = pathlib.Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden" / "c_sizes.json"
sys.path.insert(0, str(ROOT / "src"))


def corpus_files() -> List[pathlib.Path]:
    return sorted((ROOT / "tests" / "corpus").glob("*.py"))


def collect() -> Dict[str, Dict[str, int]]:
    """语料文件 -> {函数数, C 字节数}。编译失败的文件记 `-1`（不静默跳过）。"""
    from crft.compiler import driver

    out: Dict[str, Dict[str, int]] = {}
    for path in corpus_files():
        module = driver.compile_module(path, "cs_" + path.stem)
        if not module.module_ok:
            out[path.name] = {"functions": 0, "bytes": -1}
            continue
        out[path.name] = {
            "functions": len([g for g in (module.functions or ())]),
            "bytes": len(module.c_source or ""),
        }
    return out


def diff(old: Dict[str, Dict[str, int]], new: Dict[str, Dict[str, int]]) -> List[str]:
    """体积/函数数的变化（用于门禁报错与评审 diff）。"""
    changes: List[str] = []
    for name in sorted(set(old) | set(new)):
        before = old.get(name)
        after = new.get(name)
        if before is None:
            changes.append("+ " + name + "（新语料）")
            continue
        if after is None:
            changes.append("- " + name + "（语料没了）")
            continue
        if before.get("bytes") != after.get("bytes"):
            delta = after["bytes"] - before["bytes"]
            changes.append("~ %s：C %d -> %d（%+d）" % (name, before["bytes"], after["bytes"], delta))
        if before.get("functions") != after.get("functions"):
            changes.append("~ %s：函数数 %s -> %s" % (name, before.get("functions"), after.get("functions")))
    return changes


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="C 体积指纹门")
    parser.add_argument("--write", action="store_true", help="重新固化 golden")
    opts = parser.parse_args(argv)

    current = collect()
    if opts.write:
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(current, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        total = sum(row["bytes"] for row in current.values() if row["bytes"] >= 0)
        print("[csize] 已写入指纹：" + str(GOLDEN.relative_to(ROOT)) + "，" + str(len(current)) + " 个语料，合计 " + str(total) + " 字节")
        return 0

    if not GOLDEN.is_file():
        print("[csize] 还没有 golden：先跑 python scripts/c_size_fingerprint.py --write")
        return 1
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    changes = diff(golden, current)
    if changes:
        print("[csize] C 体积变了：" + str(len(changes)) + " 处")
        for line in changes[:20]:
            print("  " + line)
        print("[csize] 确认是有意改动后执行：python scripts/c_size_fingerprint.py --write")
        return 1
    total = sum(row["bytes"] for row in current.values() if row["bytes"] >= 0)
    print("[csize] C 体积一致：" + str(len(current)) + " 个语料，合计 " + str(total) + " 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
