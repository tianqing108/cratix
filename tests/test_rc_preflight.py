"""`rc.exe` 定位与预检（#471）。

为什么单测：构建**总是**要编 `.rc`（清单 + 版本资源）✅，而 `rc.exe` 不在 vcvars 的默认搜索路径里 ✅ ——
少了它老口径只在 cmd 里冒一句「rc 不是内部或外部命令」✅，用户不知道缺的是 Windows SDK 组件 ✅。
"""
from __future__ import annotations

import unittest
from pathlib import Path

from cratix.packaging.stubbuild import find_rc_exe


class FindRcTest(unittest.TestCase):

    def test_finds_rc_when_toolchain_present(self):
        try:
            path = find_rc_exe()
        except RuntimeError as exc:
            self.skipTest("本机没有 rc.exe：" + str(exc))
        self.assertTrue(path.lower().endswith("rc.exe"), path)
        self.assertTrue(Path(path).is_file(), path)

    def test_message_is_actionable_when_missing(self):
        # **伪造一个不存在的 vcvars** ✅：必须给出"缺什么、怎么装"，而不是一句 where 失败 ✅。
        with self.assertRaises(RuntimeError) as ctx:
            find_rc_exe(Path("C:/definitely-not-here/vcvars64.bat"))
        msg = str(ctx.exception)
        self.assertIn("rc.exe", msg)
        self.assertTrue("SDK" in msg or "vcvars" in msg, "错误消息要能指导用户：" + msg)


if __name__ == "__main__":
    unittest.main()
