"""裁剪表 / project_tops 必须在**收集之前**生效（用 --config 从别的目录构建也一样）。

历史 bug：apply_policy 在收集之后才调 -> 收集阶段用的是 defaults 导入时（cwd 配置）的旧表
-> 从别的目录 `--config path/to/cratix.toml` 构建时 exclude_* / project_tops 被静默忽略。
同时 payload 里 PROJECT_TOPS 的模块级别名会停在导入时的值。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"

try:
    import pluggy  # noqa: F401
    HAVE_PLUGGY = True
except Exception:  # noqa: BLE001
    HAVE_PLUGGY = False


def _have_msvc() -> bool:
    return Path(r"C:\\Program Files (x86)\\Microsoft Visual Studio\\Installer\\vswhere.exe").exists()


BASE_CONFIG = textwrap.dedent("""
    [project]
    name = "policycwd"
    version = "0.1.0"
    entry = "app.main:main"

    [build]
    targets = ["onefile"]
    console = true

    [compiler]
    backend = "pyc"
    probe = "off"

    [payload]
    {policy}
""")

APP = "import pluggy\n\n\ndef main():\n    print('pluggy=' + str(getattr(pluggy, '__version__', '?')))\n    return 0\n"


@unittest.skipUnless(HAVE_PLUGGY, "需要 pluggy（用户 site 或系统 site 均可）")
@unittest.skipUnless(_have_msvc(), "需要 MSVC 工具链")
class PolicyFromOtherCwdTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="cratix_policycwd_")
        self.root = Path(self._tmp.name)
        self.proj = self.root / "proj"
        (self.proj / "app").mkdir(parents=True)
        (self.proj / "app" / "__init__.py").write_text("", encoding="utf-8")
        (self.proj / "app" / "main.py").write_text(APP, encoding="utf-8")
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        env.pop("CRATIX_ENTRY", None)
        self.env = env

    def tearDown(self):
        self._tmp.cleanup()

    def _build(self, policy: str):
        (self.proj / "cratix.toml").write_text(BASE_CONFIG.format(policy=policy), encoding="utf-8")
        # **注意 cwd 是父目录**（不是项目目录）—— 这正是历史 bug 的触发条件。
        proc = subprocess.run(
            [sys.executable, "-m", "cratix", "build", "--config", "proj/cratix.toml"],
            cwd=str(self.root), env=self.env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=1800,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, out[-1500:])
        report = json.loads((self.proj / "build" / "cratix" / "report.json").read_text(encoding="utf-8"))
        return report.get("third_party_tops") or []

    def test_policy_tables_apply_when_config_is_elsewhere(self):
        # 对照：不裁剪时 pluggy 会被收（证明后面不是“本来就没收”）。
        self.assertEqual(self._build(""), ["pluggy"])
        # 1) project_tops：声明为项目自有 -> 不收
        self.assertEqual(self._build('project_tops = ["pluggy"]'), [])
        # 2) exclude_packages：裁剪表 -> 不收（这条以前也失效）
        self.assertEqual(self._build('exclude_packages = ["pluggy"]'), [])


if __name__ == "__main__":
    unittest.main()
