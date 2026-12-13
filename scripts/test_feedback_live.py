import io
import json
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from eel.selflog import record, recent, summary  # noqa: E402
from eel.selfstory import SelfStory, reinforce  # noqa: E402


class FakeMemory:
    def __init__(self):
        self.rows = []

    def add(self, record_dict, scope, source=""):
        self.rows.append({**record_dict, "scope": scope, "source": source,
                          "created_at": "2026-12-14T00:00:00",
                          "superseded_by": ""})

    def active(self, scope):
        class Item:
            def __init__(self, data):
                self._d = data

            def to_dict(self):
                return self._d

        return [Item(row) for row in self.rows if row["scope"] == scope]


memory = FakeMemory()
record(memory, "initiated", "群里没人说话，我提了一句周六的事")
record(memory, "refused", "拒绝了 destructive 类请求：关机")
record(memory, "explored", "星布谷地 → 学到 2 条")
print("=== 自我活动摘要 ===")
print(summary(memory))

story = SelfStory(version=1, story="我是 EEL 的对话端",
                  interests=["哨兵机制"], known_gaps=["星布谷地装没装",
                                                     "夜航的仓库结构"])
print("\n=== 回流前 ===")
print("interests:", story.interests)
print("gaps:", story.known_gaps)

reinforce(story, learned=["sqlite-vec", "sqlite-vss"], resolved=["星布谷地装没装"])
print("\n=== 回流后 ===")
print("interests:", story.interests)
print("gaps:", story.known_gaps)
