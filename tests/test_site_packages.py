"""site-packages 根：系统 + 用户（pip install --user 的默认落点）。

只认 purelib 会把用户 site 的包静默漏收 -> 产物只在构建机上能跑。
"""
from __future__ import annotations

import site
import sys
import sysconfig
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from cratix.build.pipeline import _site_packages
from cratix.packaging.payload import _site_roots


class SitePackagesTest(unittest.TestCase):

    def test_purelib_is_in_roots(self):
        roots = _site_packages()
        self.assertTrue(roots, "至少要有一个 site-packages 根")
        purelib = Path(sysconfig.get_path("purelib")).resolve()
        self.assertIn(purelib, roots)

    def test_user_site_is_in_roots_when_exists(self):
        try:
            user = Path(site.getusersitepackages()).resolve()
        except Exception:  # noqa: BLE001
            self.skipTest("没有用户 site")
        if not user.is_dir():
            self.skipTest("用户 site 不存在")
        self.assertIn(user, _site_packages())

    def test_roots_helper_accepts_path_and_list(self):
        one = Path(sysconfig.get_path("purelib")).resolve()
        self.assertEqual(_site_roots(one), [one])
        self.assertEqual(_site_roots([one, one]), [one, one])
        self.assertEqual(_site_roots(None), [])


if __name__ == "__main__":
    unittest.main()
