import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.model import (  # noqa: E402
    Action, Asset, AssetKind, AssetSet, Precondition, Rationale,
)
from eel.statebackup import commit_mirror, mirror, snapshot  # noqa: E402


def _assets():
    flow = Asset(id="flow.a", kind=AssetKind.FLOW,
                 why=Rationale(claim="读入", evidence=["t"]),
                 action=Action("csv_load", {"encoding": "utf-8"}),
                 reads=["workdir"], writes=["raw"], expects=["raw exists"])
    route = Asset(id="route.t", kind=AssetKind.ROUTE,
                  why=Rationale(claim="单步路线", evidence=["t"]),
                  entry=Precondition(all_of=["phase == t"]),
                  children=["flow.a"])
    return AssetSet(assets={"flow.a": flow, "route.t": route}, roots=["route.t"])


class TestSnapshot(unittest.TestCase):
    def test_contains_key_fields(self):
        snap = snapshot(_assets())
        self.assertEqual(snap["roots"], ["route.t"])
        self.assertEqual(snap["assets"]["flow.a"]["tool"], "csv_load")
        self.assertEqual(snap["assets"]["flow.a"]["reads"], ["workdir"])
        self.assertEqual(snap["assets"]["route.t"]["children"], ["flow.a"])

    def test_deterministic(self):
        """同样的资产必须产出同样的文本，否则 diff 会全是噪音。"""
        a = snapshot(_assets())
        b = snapshot(_assets())
        self.assertEqual(a, b)

    def test_reads_writes_sorted(self):
        flow = Asset(id="f", kind=AssetKind.FLOW,
                     why=Rationale(claim="c", evidence=[]),
                     action=Action("t"), reads=["z", "a"], writes=["y", "b"])
        snap = snapshot(AssetSet(assets={"f": flow}, roots=["f"]))
        self.assertEqual(snap["assets"]["f"]["reads"], ["a", "z"])
        self.assertEqual(snap["assets"]["f"]["writes"], ["b", "y"])


class TestMirrorAndCommit(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.repo = self.tmp
        subprocess.run(["git", "init", "-q"], cwd=self.tmp, check=True)
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t",
                        "commit", "-q", "--allow-empty", "-m", "init"],
                       cwd=self.tmp, check=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_mirror_writes_file(self):
        path = mirror(_assets(), self.tmp / "state" / "mirror.json")
        self.assertTrue(path.exists())
        self.assertIn("flow.a", path.read_text(encoding="utf-8"))

    def test_commit_creates_one_commit_then_noop(self):
        path = self.tmp / "state" / "mirror.json"
        mirror(_assets(), path)
        first = commit_mirror(self.tmp, "round 0", path)
        self.assertTrue(first)
        second = commit_mirror(self.tmp, "round 0 again", path)
        self.assertEqual(second, "", "内容没变就不该再提交")

    def test_commit_message_lands_in_history(self):
        path = self.tmp / "state" / "mirror.json"
        mirror(_assets(), path)
        commit_mirror(self.tmp, "round 7: 面积 808->504", path)
        log = subprocess.run(["git", "log", "--oneline"], cwd=self.tmp,
                             capture_output=True, text=True).stdout
        self.assertIn("round 7", log)

    def test_only_mirror_file_is_committed(self):
        (self.tmp / "unrelated.txt").write_text("x", encoding="utf-8")
        path = self.tmp / "state" / "mirror.json"
        mirror(_assets(), path)
        commit_mirror(self.tmp, "r", path)
        files = subprocess.run(["git", "show", "--name-only", "--pretty=", "HEAD"],
                               cwd=self.tmp, capture_output=True, text=True).stdout
        self.assertIn("state/mirror.json", files)
        self.assertNotIn("unrelated.txt", files)


if __name__ == "__main__":
    unittest.main()
