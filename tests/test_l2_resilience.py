import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import eel.chatmem as chatmem  # noqa: E402
from eel.chatmem import MemoryConfig, TieredMemory, make_hot  # noqa: E402
from eel.workspace import Workspace  # noqa: E402


class _ExplodingHot:
    name = "exploding"

    def put(self, key, value, ttl_s):
        raise RuntimeError("READONLY You can't write against a read only replica")

    def get(self, key):
        raise RuntimeError("boom")

    def keys(self, pattern="*"):
        return []


class TestL2WriteIsNotFatal(unittest.TestCase):
    """L2 只是加速层：写失败不能让回复变成"内部错误"。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.workspace = Workspace(self.tmp)
        self.memory = TieredMemory("probe", self.workspace,
                                   hot=_ExplodingHot(), cfg=MemoryConfig())

    def test_record_survives_write_error(self):
        turn = self.memory.record("user", "你好")
        self.assertIsNotNone(turn)
        self.assertGreaterEqual(getattr(self.memory, "hot_errors", 0), 1)

    def test_errors_are_counted_not_swallowed_silently(self):
        for i in range(3):
            self.memory.record("user", f"第{i}条")
        self.assertEqual(getattr(self.memory, "hot_errors", 0), 3)


class TestMakeHotNeverReturnsReadOnly(unittest.TestCase):
    def test_uses_sentinel_master(self):
        with mock.patch.object(chatmem, "redis_available", return_value=True), \
             mock.patch.object(chatmem, "sentinel_master_url",
                               return_value="redis://127.0.0.1:6380/0"), \
             mock.patch.object(chatmem, "RedisHot") as hot_cls:
            hot_cls.return_value.name = "redis"
            make_hot(Path("x.jsonl"), backend="auto")
            hot_cls.assert_called_once_with(url="redis://127.0.0.1:6380/0")

    def test_falls_back_to_file_when_replica_and_no_sentinel(self):
        with mock.patch.object(chatmem, "redis_available", return_value=True), \
             mock.patch.object(chatmem, "sentinel_master_url", return_value=""), \
             mock.patch.object(chatmem, "redis_role", return_value="slave"):
            hot = make_hot(Path("x.jsonl"), backend="auto")
            self.assertEqual(hot.name, "file")

    def test_uses_redis_when_master(self):
        with mock.patch.object(chatmem, "redis_available", return_value=True), \
             mock.patch.object(chatmem, "sentinel_master_url", return_value=""), \
             mock.patch.object(chatmem, "redis_role", return_value="master"):
            hot = make_hot(Path("x.jsonl"), backend="redis")
            self.assertEqual(hot.name, "redis")


class TestDaemonLaunchArgs(unittest.TestCase):
    """哨兵/daemon 重启 bot 时参数必须和手动一致，否则悄悄降级。"""

    def test_bot_command_includes_sentinel_and_keepawake(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        from run_daemon import bot_command

        args = " ".join(bot_command(8080))
        self.assertIn("--hot-sentinel", args)
        self.assertIn("26379", args)
        self.assertIn("--keep-awake", args)
        self.assertIn("on", args)
        self.assertIn("--mic off", args)


if __name__ == "__main__":
    unittest.main()
