"""共享 stub 缓存目录的并发保护 —— 两个构建同时冷启动不能在一个目录里跑 cl.exe。

`_build_stub_shared()` 的口径：抢到锁就正常编；没抢到就等别人的 `stub.exe`；
等不到就编到进程私有目录（宁可这次不复用缓存，也要构建成功）。
"""
from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cratix.build.pipeline import _build_stub_shared  # noqa: E402


class FakePlatform:
    """假平台：`build_stub` 睡一会儿再写个 stub.exe，用来制造"有人正在编"的窗口。"""

    def __init__(self, delay: float = 0.4) -> None:
        self.delay = delay
        self.calls: list[Path] = []
        self.lock = threading.Lock()

    def build_stub(self, build_dir: Path, console: bool = False, icon=None, **kwargs) -> Path:
        with self.lock:
            # **`**kwargs` 而不是逐个参数**：门禁里加新参数时不用再改替身（#476 的教训）。
            self.calls.append(Path(build_dir))
        build_dir = Path(build_dir)
        build_dir.mkdir(parents=True, exist_ok=True)
        time.sleep(self.delay)
        exe = build_dir / "stub.exe"
        exe.write_bytes(b"MZ" + b"\x00" * 64)
        return exe


CFG = SimpleNamespace(console=True, icon=None)


class SharedStubBuildTest(unittest.TestCase):

    def test_second_builder_waits_instead_of_sharing_dir(self):
        with tempfile.TemporaryDirectory(prefix="cratix_stublock_") as tmp:
            root = Path(tmp)
            variant = root / "stubcache" / "console"
            plat = FakePlatform(delay=0.5)
            results: list[Path] = []
            errors: list[BaseException] = []
            barrier = threading.Barrier(2)

            def worker() -> None:
                try:
                    barrier.wait()
                    results.append(_build_stub_shared(plat, variant, root / "stubcache", "console", CFG, lambda *a, **k: None))
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)

            self.assertEqual(errors, [], "并发编 stub 不该抛：" + repr(errors[:3]))
            self.assertEqual(len(results), 2)
            for path in results:
                self.assertTrue(path.is_file(), "每个构建都要拿到可用的 stub.exe")
            # **只编一次**：第二个应该等到第一个的结果（FakePlatform 只被调一次）
            self.assertEqual(len(plat.calls), 1, "两个构建不该在同一个共享目录里各编一次：" + repr(plat.calls))
            # 锁必须被释放
            self.assertFalse((variant / ".build.lock").exists(), "构建完锁要删掉")

    def test_stale_lock_falls_back_to_private_dir(self):
        """锁被占着但迟迟没有 stub.exe -> 编到私有目录，构建照样成。"""
        with tempfile.TemporaryDirectory(prefix="cratix_stublock2_") as tmp:
            root = Path(tmp)
            variant = root / "stubcache" / "gui"
            variant.mkdir(parents=True)
            (variant / ".build.lock").write_text("held", encoding="utf-8")
            plat = FakePlatform(delay=0.0)
            exe = _build_stub_shared(
                plat, variant, root / "stubcache", "gui", CFG, lambda *a, **k: None, wait_seconds=0.0,
            )
            self.assertTrue(Path(exe).is_file(), "该编到私有目录并返回可用 stub.exe")
            self.assertIn(".tmp.", str(exe), "私有目录名要能看出是临时目录：" + str(exe))
            self.assertNotEqual(Path(exe).parent, variant, "不能在别人持锁的目录里编")

if __name__ == "__main__":
    unittest.main()