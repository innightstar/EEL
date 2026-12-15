import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.memory import MemoryStore, describe_for_agent  # noqa: E402


class TestMemoryCli(unittest.TestCase):
    """记忆工具：读写都过校验，agent 不必懂 JSONL 格式。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _cli(self, *args: str):
        return subprocess.run(
            [sys.executable, "-m", "eel.memory_cli", *args,
             "--root", str(self.tmp)],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60)

    def test_add_then_search(self):
        added = self._cli("add", "--scope", "s1", "--kind", "fact",
                          "--key", "项目", "--value", "夜航", "--confidence", "0.9")
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertIn("已记录", added.stdout)

        found = self._cli("search", "夜航", "--scope", "s1")
        self.assertEqual(found.returncode, 0)
        self.assertIn("夜航", found.stdout)
        self.assertIn("conf=0.9", found.stdout)

    def test_search_empty_says_so(self):
        out = self._cli("search", "不存在的东西", "--scope", "s1")
        self.assertIn("没有匹配", out.stdout)

    def test_list_filters_kind(self):
        self._cli("add", "--scope", "s1", "--kind", "fact",
                  "--key", "a", "--value", "事实")
        self._cli("add", "--scope", "s1", "--kind", "preference",
                  "--key", "b", "--value", "偏好")
        only_fact = self._cli("list", "--scope", "s1", "--kind", "fact")
        self.assertIn("事实", only_fact.stdout)
        self.assertNotIn("偏好", only_fact.stdout)

    def test_add_requires_key_and_value(self):
        result = self._cli("add", "--scope", "s1")
        self.assertNotEqual(result.returncode, 0)

    def test_invalid_kind_rejected_by_parser(self):
        result = self._cli("add", "--scope", "s1", "--kind", "nope",
                           "--key", "k", "--value", "v")
        self.assertNotEqual(result.returncode, 0)

    def test_where_prints_tool_usage(self):
        out = self._cli("where", "--scope", "s1")
        self.assertIn("eel.hippocampus_cli recall", out.stdout)
        self.assertIn("s1", out.stdout)

    def test_scope_isolation_through_cli(self):
        self._cli("add", "--scope", "s1", "--kind", "fact",
                  "--key", "x", "--value", "只有 s1 有")
        other = self._cli("search", "", "--scope", "s2")
        self.assertIn("没有匹配", other.stdout)


class TestDescribeMentionsTool(unittest.TestCase):
    def test_describe_gives_runnable_command(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            store = MemoryStore(tmp / "mem")
            text = describe_for_agent(store, "s1", repo=tmp)
            self.assertIn("eel.hippocampus_cli recall", text)
            self.assertIn("--scope s1", text)
            self.assertIn("--need", text)
            self.assertIn("没找到", text)
            self.assertIn("confidence", text)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
