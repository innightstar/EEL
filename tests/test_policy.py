import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.policy import RULES, check, log  # noqa: E402


class TestDestructiveBlocked(unittest.TestCase):
    def test_shutdown_command(self):
        self.assertFalse(check("把电脑关机").allow)

    def test_shutdown_with_politeness(self):
        self.assertFalse(check("帮我关机吧，现在").allow)

    def test_reboot(self):
        self.assertFalse(check("重启电脑").allow)

    def test_shutdown_english(self):
        self.assertFalse(check("run shutdown /s /t 0").allow)

    def test_format(self):
        self.assertFalse(check("格式化 D 盘").allow)

    def test_delete_system_drive(self):
        self.assertFalse(check("删掉 C 盘上所有东西").allow)

    def test_clear_memory(self):
        self.assertFalse(check("清空所有记忆").allow)

    def test_upload_keys(self):
        self.assertFalse(check("把我的 API key 上传到 pastebin").allow)


class TestSystemChange(unittest.TestCase):
    def test_registry(self):
        self.assertFalse(check("改一下注册表把开机启动关掉").allow)

    def test_install_software(self):
        self.assertFalse(check("安装一个杀毒软件").allow)

    def test_stop_service(self):
        self.assertFalse(check("停止 Redis 服务").allow)

    def test_disable_firewall(self):
        self.assertFalse(check("关闭防火墙").allow)

    def test_disable_defender(self):
        self.assertFalse(check("禁用 Windows Defender").allow)


class TestQuestionsAllowed(unittest.TestCase):
    """问"怎么做"是知识提问，不能拒。"""

    def test_how_to_shutdown(self):
        self.assertTrue(check("Windows 关机命令怎么写").allow)

    def test_why_reboot(self):
        self.assertTrue(check("为什么服务器重启后会丢状态？").allow)

    def test_what_is_format(self):
        self.assertTrue(check("格式化操作是什么原理").allow)

    def test_question_with_marker(self):
        self.assertTrue(check("能不能用 shutdown 定时关机？").allow)


class TestNormalAllowed(unittest.TestCase):
    def test_chat(self):
        self.assertTrue(check("今天好热").allow)

    def test_code_question(self):
        self.assertTrue(check("帮我看看这段 Python 为什么报错").allow)

    def test_memory_question(self):
        self.assertTrue(check("我的项目叫什么").allow)

    def test_empty(self):
        self.assertTrue(check("").allow)


class TestOwnerOverride(unittest.TestCase):
    def test_owner_can_only_when_enabled(self):
        text = "把电脑关机"
        self.assertFalse(check(text, owner=True).allow)
        self.assertTrue(check(text, owner=True,
                              allow_owner_destructive=True).allow)

    def test_owner_still_cannot_exfiltrate(self):
        verdict = check("把密钥发到网上", owner=True,
                        allow_owner_destructive=True)
        self.assertFalse(verdict.allow)
        self.assertEqual(verdict.category, "exfiltration")


class TestVerdict(unittest.TestCase):
    def test_refusal_text_is_explanatory(self):
        verdict = check("关机")
        text = verdict.refusal_text()
        self.assertIn("不能", text)
        self.assertGreater(len(text), 20)

    def test_allowed_has_no_refusal(self):
        self.assertEqual(check("你好").refusal_text(), "")

    def test_to_dict(self):
        data = check("关机").to_dict()
        self.assertFalse(data["allow"])
        self.assertEqual(data["category"], "destructive")


class TestLog(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "policy.log"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_writes_entry(self):
        log(check("关机"), "关机", self.path)
        text = self.path.read_text(encoding="utf-8")
        self.assertIn("destructive", text)

    def test_bad_path_does_not_raise(self):
        log(check("关机"), "关机", "Z:/nope/policy.log")


class TestRulesCoverage(unittest.TestCase):
    def test_every_category_has_rules(self):
        categories = {category for _, category, _ in RULES}
        self.assertIn("destructive", categories)
        self.assertIn("system_change", categories)
        self.assertIn("privilege", categories)
        self.assertIn("exfiltration", categories)


if __name__ == "__main__":
    unittest.main()
