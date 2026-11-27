"""apply_policy 必须**全量重置**：连续两次构建不能粘住上一轮的裁剪表。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.packaging import defaults


class PolicyStateTest(unittest.TestCase):

    def tearDown(self):
        defaults.apply_policy({})  # 别把状态留给别的测试

    def test_policy_is_reset_between_applications(self):
        defaults.apply_policy({"project_tops": ["a"], "exclude_packages": ["b"], "exclude_modules": ["c"]})
        self.assertEqual(defaults.PROJECT_TOPS, frozenset({"a"}))
        self.assertEqual(defaults.EXCLUDED_PACKAGES, ("b",))
        defaults.apply_policy({})
        self.assertEqual(defaults.PROJECT_TOPS, frozenset())
        self.assertEqual(defaults.EXCLUDED_PACKAGES, ())
        self.assertEqual(defaults.EXCLUDED_MODULES, ())

    def test_native_default_survives_empty_policy(self):
        default = defaults.NATIVE_IN_PACKAGE
        defaults.apply_policy({"native_in_package": ["x.dll"]})
        self.assertEqual(defaults.NATIVE_IN_PACKAGE, ("x.dll",))
        defaults.apply_policy({})
        self.assertEqual(defaults.NATIVE_IN_PACKAGE, default, "空值应回到内置默认清单")


if __name__ == "__main__":
    unittest.main()
