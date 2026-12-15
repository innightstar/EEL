import io
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

from eel.explore import load_gaps, load_history, pick_topics
from eel.selfstory import StoryStore

print("now:", time.strftime("%H:%M:%S"))
history = load_history()
print("history size:", len(history))
for item in list(history)[-3:]:
    print("  hist:", item[:50])

gaps = load_gaps("runs/gaps.jsonl", limit=10)
gaps += StoryStore(Path("runs/qq-bot/self.json")).load().known_gaps
memories = []
for path in sorted(Path("runs/qq-bot/memory").glob("*.jsonl")):
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                memories.append(json.loads(line))
            except Exception:
                continue
topics = pick_topics(gaps, memories, limit=3, exclude=history)
print("picked:")
for topic in topics:
    print(" ", topic.route, "|", topic.text[:70])
