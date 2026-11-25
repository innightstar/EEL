import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.store import AssetStore  # noqa: E402

NODES = ROOT / "assets" / "nodes"


def _workdir() -> Path:
    base = ROOT / "runs" / "_test"
    base.mkdir(parents=True, exist_ok=True)
    d = base / f"git-{uuid.uuid4().hex[:8]}"
    d.mkdir()
    return d


def _git_available() -> bool:
    return shutil.which("git") is not None


@unittest.skipUnless(_git_available(), "git not available")
class TestAssetStore(unittest.TestCase):
    def setUp(self):
        self.workdir = _workdir()
        self.store = AssetStore(self.workdir)
        self.store.init()
        for src in NODES.glob("*.json"):
            dst = self.store.nodes_dir / src.name
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    def test_commit_and_head(self):
        sha = self.store.commit("initial assets")
        self.assertNotEqual(sha, "dev")
        self.assertEqual(self.store.head(), sha)

    def test_snapshot_at_commit_reproduces_assets(self):
        sha = self.store.commit("v1")
        original = self.store.load()
        restored = self.store.load_at(sha)
        self.assertEqual(set(original.assets), set(restored.assets))
        self.assertEqual(
            {k: v.to_dict() for k, v in original.assets.items()},
            {k: v.to_dict() for k, v in restored.assets.items()},
        )

    def test_history_is_reproducible_after_change(self):
        sha_first = self.store.commit("v1")
        asset = self.store.load()["flow.tests"]
        before = asset.version
        asset.version = before + 1
        asset.notes = "changed"
        self.store.save(asset)
        sha_second = self.store.commit("v2")
        self.assertNotEqual(sha_first, sha_second)
        old = self.store.load_at(sha_first)["flow.tests"]
        new = self.store.load_at(sha_second)["flow.tests"]
        self.assertEqual(old.version, before)
        self.assertEqual(new.version, before + 1)

    def test_integrity_gate_blocks_dangling_child(self):
        assets = self.store.load()
        route = assets["route.fix-generic"]
        route.children = list(route.children) + ["ghost.asset"]
        self.store.save(route)
        self.assertNotEqual(self.store.integrity(), [])
        with self.assertRaises(RuntimeError):
            self.store.gate()

    def test_gate_passes_on_clean_bundle(self):
        self.store.gate()  # 不抛异常即通过

    def test_fingerprint_is_short_sha(self):
        sha = self.store.commit("v1")
        self.assertEqual(self.store.asset_commit_fingerprint(), sha[:12])


if __name__ == "__main__":
    unittest.main()
