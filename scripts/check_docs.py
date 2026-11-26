"""**文档自检** —— 防止文档引用到不存在的文件/链接。

抓两类问题（都是实测踩到过的）：
1. 反引号里写的仓库路径（`scripts/xxx.py` / `docs/xxx.md` …）实际不存在；
2. Markdown 相对链接指向不存在的文件。

退出码：0 通过 / 1 有问题。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFIXES = ('scripts/', 'tests/', 'src/', 'examples/', 'docs/')
PATH_RE = re.compile(r'`((?:' + '|'.join(re.escape(p) for p in PREFIXES) + r')[A-Za-z0-9_./-]+)`')
LINK_RE = re.compile(r'\]\(([^)\s]+)\)')


def main() -> int:
    # **根目录 + docs/ + 每个示例的 README**（示例文档也会引用仓库路径与相对链接）
    docs = sorted(
        list(ROOT.glob('*.md'))
        + list((ROOT / 'docs').glob('*.md'))
        + list((ROOT / 'examples').glob('*/README.md'))
    )
    problems = []
    for doc in docs:
        text = doc.read_text(encoding='utf-8', errors='replace')
        for cand in sorted(set(PATH_RE.findall(text))):
            if not (ROOT / cand).exists():
                problems.append(str(doc.relative_to(ROOT)) + ' 引用了不存在的路径：' + cand)
        for link in sorted(set(LINK_RE.findall(text))):
            if link.startswith(('http://', 'https://', '#', 'mailto:')):
                continue
            target = link.split('#')[0]
            if not target:
                continue
            if not (doc.parent / target).exists():
                problems.append(str(doc.relative_to(ROOT)) + ' 的链接失效：' + link)
    if problems:
        print('[docs] 发现 ' + str(len(problems)) + ' 处问题：')
        for item in problems[:20]:
            print('  · ' + item)
        return 1
    print('[docs] ' + str(len(docs)) + ' 份文档：路径与链接全部有效')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())