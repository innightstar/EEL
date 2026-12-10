import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.allowlist import AllowList  # noqa: E402


class TestResolve(unittest.TestCase):
    """优先级：命令行 > --allow-file > 默认文件 > 空（全拒）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.default = self.tmp / "default.json"
        self.default.write_text(json.dumps({"users": [1, 2], "groups": [9]}),
                                encoding="utf-8")
        self.explicit = self.tmp / "explicit.json"
        self.explicit.write_text(json.dumps({"users": [3]}), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_cli_beats_files(self):
        allow = AllowList.resolve(users="7", groups="8",
                                  file=str(self.explicit),
                                  default_file=str(self.default))
        self.assertEqual(allow.users, {7})
        self.assertEqual(allow.groups, {8})
        self.assertEqual(allow.source, "命令行")

    def test_file_beats_default(self):
        allow = AllowList.resolve(file=str(self.explicit),
                                  default_file=str(self.default))
        self.assertEqual(allow.users, {3})

    def test_default_used_when_nothing_else(self):
        allow = AllowList.resolve(default_file=str(self.default))
        self.assertEqual(allow.users, {1, 2})
        self.assertEqual(allow.groups, {9})

    def test_missing_default_is_empty_and_denies(self):
        allow = AllowList.resolve(default_file=str(self.tmp / "nope.json"))
        self.assertFalse(allow.allow_all)
        self.assertEqual(allow.users, set())
        self.assertIn("全拒", allow.describe())

    def test_repo_default_file_admits_the_configured_user(self):
        """仓库里那份配置要真的生效（不然就是个摆设）。"""
        path = ROOT / "specs" / "qq-allowlist.json"
        self.assertTrue(path.exists(), "specs/qq-allowlist.json 应当存在")
        allow = AllowList.resolve(default_file=str(path))
        self.assertTrue(allow.users, "至少要放行一个用户")
        self.assertFalse(allow.allow_all, "不要图省事写成全放行")


if __name__ == "__main__":
    unittest.main()
