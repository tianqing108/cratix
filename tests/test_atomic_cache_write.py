"""共享缓存的**并发写**必须扛得住 —— 真实踩到过 PermissionError（#143）。

场景：`deflatecache` 跨工程共享；两个构建（或同构建的两个线程）对**相同内容**算出同一个
缓存文件名 -> 一个还在读/杀软在扫 -> 另一个 `os.replace` 报 `WinError 5 拒绝访问`。
约定：重试几次；目标已有内容就当成功（缓存有一份就行）；否则才抛。
"""
from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cratix.packaging import payload  # noqa: E402


class AtomicCacheWriteTest(unittest.TestCase):

    def test_concurrent_same_target_does_not_raise(self):
        """同一个目标路径被多线程同时写 —— 不能抛（缓存有一份就够）。"""
        import tempfile

        with tempfile.TemporaryDirectory(prefix="cratix_atomic_") as tmp:
            target = Path(tmp) / "cache.bin"
            errors: list[BaseException] = []
            barrier = threading.Barrier(4)

            def worker(payload_bytes: bytes) -> None:
                try:
                    barrier.wait()
                    for _ in range(20):
                        payload._write_atomic(target, payload_bytes)
                except BaseException as exc:  # noqa: BLE001 - 收集起来给断言
                    errors.append(exc)

            threads = [
                threading.Thread(target=worker, args=(b"A" * 4096,)),
                threading.Thread(target=worker, args=(b"B" * 4096,)),
                threading.Thread(target=worker, args=(b"C" * 4096,)),
                threading.Thread(target=worker, args=(b"D" * 4096,)),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=120)

            self.assertEqual(errors, [], "并发写同一个缓存目标不该抛：" + repr(errors[:3]))
            final = target.read_bytes()
            self.assertIn(len(final), (4096,), "最终内容应是某一次完整写入")
            self.assertEqual(len(set(final)), 1, "内容应是某一线程的完整字节（不是拼接）")

    def test_replace_tolerant_reports_existing_target(self):
        """目标已有内容 + 源文件不存在 -> 不抛，返回 False（当成功）。"""
        import tempfile

        with tempfile.TemporaryDirectory(prefix="cratix_atomic2_") as tmp:
            target = Path(tmp) / "exists.bin"
            target.write_bytes(b"keep")
            missing = Path(tmp) / "missing.bin"
            self.assertFalse(payload._replace_tolerant(missing, target, attempts=2))
            self.assertEqual(target.read_bytes(), b"keep")

    def test_publish_cache_dir_concurrent_writers(self):
        """两个"进程"同时把各自的临时树发布成同一个缓存键 —— 不能抛、不能半棵树。"""
        import tempfile

        with tempfile.TemporaryDirectory(prefix="cratix_publish_") as tmp:
            root = Path(tmp)
            target = root / "cache" / "key1"
            errors: list[BaseException] = []
            barrier = threading.Barrier(2)

            def worker(tag: str) -> None:
                built = root / ("built-" + tag)
                try:
                    (built / "encodings").mkdir(parents=True)
                    (built / ".done").write_text("marker-" + tag, encoding="utf-8")
                    (built / "encodings" / "utf_8.pyc").write_bytes(b"PYC" + tag.encode())
                    barrier.wait()
                    payload._publish_cache_dir(built, target)
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(tag,)) for tag in ("a", "b")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=120)

            self.assertEqual(errors, [], "并发发布不该抛：" + repr(errors[:3]))
            self.assertTrue((target / ".done").is_file(), "缓存应有一份完整标记")
            self.assertTrue((target / "encodings" / "utf_8.pyc").is_file(), "缓存应有一份完整内容")
            # 标记和内容必须来自**同一份**（不能一半 A 一半 B）
            tag = (target / ".done").read_text(encoding="utf-8").rsplit("-", 1)[1]
            self.assertEqual((target / "encodings" / "utf_8.pyc").read_bytes(), b"PYC" + tag.encode(), "缓存被拼成了半棵树")

    def test_replace_tolerant_raises_when_target_absent(self):
        """源和目标都不在 -> 真有错误，必须抛出来（不能装没事）。"""
        import tempfile

        with tempfile.TemporaryDirectory(prefix="cratix_atomic3_") as tmp:
            missing = Path(tmp) / "missing.bin"
            target = Path(tmp) / "absent.bin"
            with self.assertRaises(OSError):
                payload._replace_tolerant(missing, target, attempts=1)


if __name__ == "__main__":
    unittest.main()