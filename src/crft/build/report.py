"""构建报告（report.json）。

报告是机器可读的构建事实：模块分类、失败原因、阶段耗时、产物大小与哈希。
报告在**拼装之后**才写 —— 失败时不会留下"成功"的报告。
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def write_report(path: Path, report: dict) -> Path:
    """原子写 report.json（sort_keys + 固定缩进 → 可复现 ✅）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + chr(10),
        encoding="utf-8",
    )
    os.replace(tmp, path)
    return path