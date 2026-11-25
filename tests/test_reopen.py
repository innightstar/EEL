import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.artifact import ARCHIVE, LOCAL, ArtifactStore  # noqa: E402
from eel.reopen import (  # noqa: E402
    DISTILL_ONLY,
    HARDEN_POSTCONDITION,
    NEW_ROUTE,
    TIGHTEN_BOUNDARY,
    candidates,
    queue_text,
    suggest_for,
)


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"re-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


class TestSuggest(unittest.TestCase):
    def test_abandoned_outranks_others(self):
        self.assertEqual(suggest_for({"abandoned": 1, "failed": 5}), NEW_ROUTE)

    def test_failed_beats_revert(self):
        self.assertEqual(suggest_for({"failed": 1, "revert": 2}), HARDEN_POSTCONDITION)

    def test_revert(self):
        self.assertEqual(suggest_for({"revert": 1}), TIGHTEN_BOUNDARY)

    def test_nothing_actionable_means_distill_only(self):
        self.assertEqual(suggest_for({}), DISTILL_ONLY)
        self.assertEqual(suggest_for({"done": 3}), DISTILL_ONLY)


class TestCandidates(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.store = ArtifactStore(self.workdir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def _put(self, task_id: str, task_class: str, state: str, name: str = "note") -> None:
        self.store.put(
            task_id=task_id, name=name, content=f"{task_id}/{state}",
            terminal_state=state, task_class=task_class,
        )

    def test_groups_by_task_class_and_suggests(self):
        self._put("t1", "dep-repair", "done")
        self._put("t2", "dep-repair", "abandoned")
        self._put("t3", "cache-repair", "failed")
        self.store.enforce_policy()  # 失败/放弃强制归档，done 留在 local
        found = candidates(self.store)
        by_class = {c.task_class: c for c in found}
        self.assertEqual(by_class["dep-repair"].suggested, NEW_ROUTE)
        self.assertEqual(by_class["cache-repair"].suggested, HARDEN_POSTCONDITION)

    def test_only_archived_by_default(self):
        self._put("t1", "dep-repair", "failed")
        self.assertEqual(candidates(self.store), [])  # 还在 local，没归档
        self.store.enforce_policy()
        self.assertEqual(len(candidates(self.store)), 1)

    def test_local_can_be_included(self):
        self._put("t1", "dep-repair", "failed")
        found = candidates(self.store, archive_only=False)
        self.assertEqual(len(found), 1)

    def test_filter_by_class(self):
        self._put("t1", "dep-repair", "abandoned")
        self._put("t2", "cache-repair", "abandoned")
        self.store.enforce_policy()
        found = candidates(self.store, classes=["cache-repair"])
        self.assertEqual([c.task_class for c in found], ["cache-repair"])

    def test_unknown_class_is_grouped_not_dropped(self):
        self.store.put(task_id="t1", name="n", content="x", terminal_state="failed")
        self.store.enforce_policy()
        self.assertEqual(candidates(self.store)[0].task_class, "(unknown)")

    def test_ordering_puts_capability_gap_first(self):
        self._put("t1", "a-boundary", "revert")
        self._put("t2", "b-contract", "failed")
        self._put("t3", "c-capability", "abandoned")
        self.store.enforce_policy()
        found = candidates(self.store)
        self.assertEqual([c.task_class for c in found],
                         ["c-capability", "b-contract", "a-boundary"])

    def test_queue_text(self):
        self._put("t1", "dep-repair", "abandoned")
        self.store.enforce_policy()
        text = queue_text(candidates(self.store))
        self.assertIn("dep-repair", text)
        self.assertIn("补新路线", text)

    def test_empty_queue(self):
        self.assertEqual(queue_text(candidates(self.store)), "回流队列为空：归档里没有可重开的任务类")


if __name__ == "__main__":
    unittest.main()
