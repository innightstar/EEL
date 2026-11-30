import json
import socket
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from eel.brief import Option, build  # noqa: E402
from eel.feedback import Feedback, RuleFeedback  # noqa: E402
from eel.rpc import (  # noqa: E402
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    RpcFeedback,
    Server,
    _dispatch,
)


def _brief(quality: float = 1.0) -> dict:
    return build("t", quality,
                 options=[Option("compress-1", "合并"), Option("plan-pro", "补齐")]).to_dict()


class TestDispatch(unittest.TestCase):
    def setUp(self):
        self.agent = RuleFeedback()

    def test_ping(self):
        res = _dispatch(self.agent, {"jsonrpc": "2.0", "id": 1, "method": "system.ping"})
        self.assertEqual(res["result"]["agent"], "rule-feedback")

    def test_propose_returns_feedback(self):
        res = _dispatch(self.agent, {"jsonrpc": "2.0", "id": 2,
                                     "method": "feedback.propose",
                                     "params": {"brief": _brief(0.4)}})
        self.assertEqual(res["result"]["choice"], "plan-pro")

    def test_unknown_method(self):
        res = _dispatch(self.agent, {"jsonrpc": "2.0", "id": 3, "method": "nope"})
        self.assertEqual(res["error"]["code"], METHOD_NOT_FOUND)

    def test_bad_jsonrpc_version(self):
        res = _dispatch(self.agent, {"id": 4, "method": "system.ping"})
        self.assertEqual(res["error"]["code"], INVALID_REQUEST)

    def test_bad_brief(self):
        res = _dispatch(self.agent, {"jsonrpc": "2.0", "id": 5,
                                     "method": "feedback.propose",
                                     "params": {"brief": "不是字典"}})
        self.assertEqual(res["error"]["code"], INVALID_PARAMS)

    def test_agent_exception_becomes_error_not_crash(self):
        class Boom:
            name = "boom"

            def propose(self, brief):
                raise RuntimeError("模型炸了")

        res = _dispatch(Boom(), {"jsonrpc": "2.0", "id": 6,
                                 "method": "feedback.propose",
                                 "params": {"brief": _brief()}})
        self.assertEqual(res["error"]["code"], INTERNAL_ERROR)
        self.assertIn("模型炸了", res["error"]["message"])

    def test_agent_returning_wrong_type_is_rejected(self):
        class Weird:
            name = "weird"

            def propose(self, brief):
                return {"choice": "compress-1"}

        res = _dispatch(Weird(), {"jsonrpc": "2.0", "id": 7,
                                  "method": "feedback.propose",
                                  "params": {"brief": _brief()}})
        self.assertEqual(res["error"]["code"], INTERNAL_ERROR)


class TestRoundTrip(unittest.TestCase):
    def test_client_and_server_agree(self):
        with Server(RuleFeedback()) as server:
            client = RpcFeedback(server.host, server.port)
            try:
                self.assertEqual(client.ping()["agent"], "rule-feedback")
                direct = RuleFeedback().propose(
                    build("t", 0.4, options=[Option("plan-pro", "补齐")]))
                via_rpc = client.propose(
                    build("t", 0.4, options=[Option("plan-pro", "补齐")]))
                self.assertEqual(via_rpc, direct)
            finally:
                client.close()

    def test_multiple_calls_on_one_connection(self):
        with Server(RuleFeedback()) as server:
            client = RpcFeedback(server.host, server.port)
            try:
                for _ in range(5):
                    self.assertEqual(client.ping()["agent"], "rule-feedback")
            finally:
                client.close()

    def test_server_survives_a_bad_request(self):
        with Server(RuleFeedback()) as server:
            sock = socket.create_connection((server.host, server.port), timeout=5)
            fh = sock.makefile("rwb")
            try:
                fh.write("这不是 JSON\n".encode("utf-8"))
                fh.flush()
                response = json.loads(fh.readline().decode())
                self.assertEqual(response["error"]["code"], PARSE_ERROR)
                # 之后还能继续用
                fh.write((json.dumps({"jsonrpc": "2.0", "id": 9,
                                      "method": "system.ping"}) + "\n").encode())
                fh.flush()
                self.assertEqual(json.loads(fh.readline())["result"]["agent"],
                                 "rule-feedback")
            finally:
                fh.close()
                sock.close()

    def test_protocol_is_swappable(self):
        """RpcFeedback 与 RuleFeedback 满足同一协议，循环可互换。"""
        brief = build("t", 1.0, options=[Option("compress-1", "合并")])
        with Server(RuleFeedback()) as server:
            client = RpcFeedback(server.host, server.port)
            try:
                for agent in (RuleFeedback(), client):
                    decision = agent.propose(brief)
                    self.assertIsInstance(decision, Feedback)
                    self.assertEqual(decision.choice, "compress-1")
            finally:
                client.close()

    def test_error_propagates_to_client(self):
        class Bad:
            name = "bad"

            def propose(self, brief):
                raise ValueError("不干了")

        with Server(Bad()) as server:
            client = RpcFeedback(server.host, server.port)
            try:
                with self.assertRaises(RuntimeError) as ctx:
                    client.propose(build("t", 1.0))
                self.assertIn("不干了", str(ctx.exception))
            finally:
                client.close()


if __name__ == "__main__":
    unittest.main()
