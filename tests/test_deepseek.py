import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from integrations.deepseek import Caller, load_key  # noqa: E402


class _Resp:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._body = json.dumps(payload).encode()
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _ok(content: str = '{"choice": "compress-1"}', prompt=10, completion=5):
    return _Resp({"choices": [{"message": {"content": content}}],
                  "usage": {"prompt_tokens": prompt, "completion_tokens": completion}})


class TestLoadKey(unittest.TestCase):
    def test_env_wins(self):
        with mock.patch.dict(os.environ, {"DEEPSEEK_API_KEY": "sk-env"}, clear=False):
            self.assertEqual(load_key(), "sk-env")

    def test_falls_back_to_credentials_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".credentials.yaml"
            path.write_text("records:\n  - DEEPSEEK_API_KEY: sk-file\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}
            env["DSH_HOME"] = tmp
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(load_key(), "sk-file")

    def test_missing_key_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}
            env["DSH_HOME"] = tmp
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(RuntimeError):
                    load_key()

    def test_file_without_key_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".credentials.yaml").write_text("other: 1\n", encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}
            env["DSH_HOME"] = tmp
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(RuntimeError):
                    load_key()


class TestCaller(unittest.TestCase):
    def _caller(self, **kw):
        return Caller(api_key="sk-test", **kw)

    def test_returns_content_and_records_stats(self):
        caller = self._caller()
        with mock.patch("integrations.deepseek.urllib.request.urlopen",
                        return_value=_ok()):
            self.assertEqual(caller("hi"), '{"choice": "compress-1"}')
        self.assertEqual(caller.stats.calls, 1)
        self.assertEqual(caller.stats.prompt_tokens, 10)
        self.assertEqual(caller.stats.completion_tokens, 5)

    def test_request_shape(self):
        caller = self._caller(model="deepseek-chat", temperature=0.0)
        captured = {}

        def fake(req, timeout=None):
            captured["url"] = req.full_url
            captured["auth"] = req.headers.get("Authorization")
            captured["body"] = json.loads(req.data.decode())
            return _ok()

        with mock.patch("integrations.deepseek.urllib.request.urlopen", side_effect=fake):
            caller("给点建议")
        self.assertTrue(captured["url"].endswith("/chat/completions"))
        self.assertEqual(captured["auth"], "Bearer sk-test")
        self.assertEqual(captured["body"]["model"], "deepseek-chat")
        self.assertEqual(captured["body"]["messages"][0]["content"], "给点建议")
        self.assertFalse(captured["body"]["stream"])

    def test_client_error_is_not_retried(self):
        import urllib.error

        err = urllib.error.HTTPError("u", 401, "unauthorized", {}, io.BytesIO(b"bad key"))
        caller = self._caller(retries=2)
        with mock.patch("integrations.deepseek.urllib.request.urlopen", side_effect=err) as m:
            with self.assertRaises(RuntimeError) as ctx:
                caller("hi")
        self.assertEqual(m.call_count, 1, "4xx 不该重试")
        self.assertIn("401", str(ctx.exception))

    def test_missing_choices_raises(self):
        caller = self._caller()
        with mock.patch("integrations.deepseek.urllib.request.urlopen",
                        return_value=_Resp({"choices": []})):
            with self.assertRaises(RuntimeError) as ctx:
                caller("hi")
        self.assertIn("choices", str(ctx.exception))

    def test_stats_describe(self):
        caller = self._caller()
        with mock.patch("integrations.deepseek.urllib.request.urlopen",
                        return_value=_ok()):
            caller("a")
            caller("b")
        text = caller.stats.describe()
        self.assertIn("调用 2 次", text)
        self.assertIn("20", text)


class TestContractWithModelFeedback(unittest.TestCase):
    def test_caller_plugs_directly_into_model_feedback(self):
        from eel.brief import Option, build
        from eel.feedback import ModelFeedback

        caller = Caller(api_key="sk-test")
        with mock.patch("integrations.deepseek.urllib.request.urlopen",
                        return_value=_ok('{"choice": "compress-1", "why": "省成本"}')):
            agent = ModelFeedback(caller)
            decision = agent.propose(build("t", 1.0, options=[Option("compress-1", "合并")]))
        self.assertEqual(decision.choice, "compress-1")
        self.assertFalse(decision.escalate)


if __name__ == "__main__":
    unittest.main()
