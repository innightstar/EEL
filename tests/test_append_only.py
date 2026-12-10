import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.acpclient import AcpBackedChat  # noqa: E402


class _Sessions:
    def ask(self, bucket, text, timeout=0, images=None):
        class R:
            ok = True
            text = "x"
            stop_reason = "end_turn"
            seconds = 0.1

            def to_dict(self):
                return {"ok": True, "chars": 1}
        return R()


class _Cold:
    def __init__(self):
        self.keys = []

    def put(self, kind, key, payload, producer=""):
        self.keys.append(key)


class _Hot:
    def __init__(self):
        self.keys = []

    def put(self, key, value, ttl_s):
        self.keys.append(key)


class TestAppendOnly(unittest.TestCase):
    """L3 是长期记忆，必须只追加；重启不能覆盖历史。"""

    def _chat(self, bucket="b"):
        cold = _Cold()
        return AcpBackedChat(bucket, _Sessions(), cold), cold

    def test_keys_include_run_id(self):
        chat, cold = self._chat()
        chat.say("hi")
        self.assertRegex(cold.keys[0],
                         r"^b-\d{8}T\d{6}-[0-9a-f]{6}-0001$")

    def test_two_instances_do_not_collide(self):
        first, cold_a = self._chat()
        second, cold_b = self._chat()
        first.say("hi")
        first.say("hi2")
        second.say("hi")
        self.assertFalse(set(cold_a.keys) & set(cold_b.keys),
                         "同桶两个实例（重启/双开）不能写出同样的键")

    def test_counter_still_increments_within_run(self):
        chat, cold = self._chat()
        chat.say("a")
        chat.say("b")
        self.assertTrue(cold.keys[0].endswith("-0001"))
        self.assertTrue(cold.keys[1].endswith("-0002"))

    def test_hot_uses_same_unique_key(self):
        hot = _Hot()
        chat = AcpBackedChat("b", _Sessions(), _Cold(), hot=hot)
        chat.say("hi")
        self.assertEqual(hot.keys[0], f"exchange:{chat.cold.keys[0]}")


if __name__ == "__main__":
    unittest.main()
