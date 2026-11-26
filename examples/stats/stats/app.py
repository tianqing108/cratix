"""示例：一个真实形状的统计 CLI（AOT 友好，作为第二个打包样例）。

用法：
    stats FILE...                 # 人读输出
    stats FILE... --json          # 机器读输出
"""

import argparse
import enum
import json
import sys
from pathlib import Path


class Format(enum.Enum):
    TEXT = "text"
    JSON = "json"


class Sample:
    """一条样本（名字 + 若干数值）。"""

    def __init__(self, name, values):
        self.name = name
        self.values = values

    def total(self):
        out = 0
        for value in self.values:
            out = out + value
        return out

    def mean(self):
        if len(self.values) == 0:
            return 0.0
        return self.total() / len(self.values)


class Report:
    """聚合多个样本。"""

    def __init__(self):
        self.samples = []

    def add(self, sample):
        self.samples.append(sample)

    def biggest(self):
        best = None
        for sample in self.samples:
            if best is None or sample.total() > best.total():
                best = sample
        return best

    def rows(self):
        rows = []
        for sample in sorted(self.samples, key=lambda item: item.total()):
            rows.append((sample.name, sample.total(), sample.mean()))
        return rows


def load_sample(path):
    base = Path(path)
    try:
        text = base.read_text(encoding="utf-8")
    except OSError as exc:
        print("跳过 " + path + "：" + str(exc), file=sys.stderr)
        return None
    finally:
        pass
    try:
        data = json.loads(text)
    except ValueError:
        print("跳过 " + path + "：不是合法 JSON", file=sys.stderr)
        return None
    values = []
    for item in data if isinstance(data, list) else [data]:
        if isinstance(item, (int, float)) and not isinstance(item, bool):
            values.append(item)
    return Sample(base.name, values)


def render_text(report):
    best = report.biggest()
    lines = []
    for name, total, mean in report.rows():
        lines.append("  %-18s total=%-8s mean=%.2f" % (name, total, mean))
    lines.append("样本数：%d" % len(report.samples))
    if best is not None:
        lines.append("最大样本：%s（%s）" % (best.name, best.total()))
    return "\n".join(lines)


def render_json(report):
    rows = []
    for name, total, mean in report.rows():
        rows.append({"name": name, "total": total, "mean": mean})
    return json.dumps({"count": len(report.samples), "rows": rows}, ensure_ascii=False)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="stats")
    parser.add_argument("files", nargs="*")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    report = Report()
    for path in args.files:
        sample = load_sample(path)
        if sample is not None:
            report.add(sample)

    fmt = Format.JSON if args.json else Format.TEXT
    try:
        if fmt is Format.JSON:
            print(render_json(report))
        else:
            print(render_text(report))
    finally:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
