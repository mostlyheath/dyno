"""Wire fixtures with no sockets, credentials, or endpoint discovery."""

import io
import json
import os
import re
import unittest
from unittest.mock import patch

from dyno.backends.scripted import reply
from dyno.backends.transport import Chat, doctor, read_stream
from dyno.protocol import ServiceError, trial
from dyno.tests.test_lab import CASES, MODES


class Response(io.BytesIO):
    def __init__(self, body, status=200):
        self.status = status
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())


def completion(response):
    return Response(dict(choices=[response], model="served"))


def probe_reply(payload):
    messages = payload["messages"]
    mode = "native" if "tools" in payload else "json"
    if len(messages) == 2:
        match = re.search(r"slot (\d+)", messages[1]["content"])
        value = ("read_slot", dict(slot=int(match[1]))) if match else "READY"
    else:
        result = messages[-1]
        if mode == "native":
            assert result["role"] == "tool"
            assert result["tool_call_id"] == messages[-2]["tool_calls"][0]["id"]
        else:
            assert result["content"].startswith("TOOL DATA: ")
        value = json.loads(result["content"].removeprefix("TOOL DATA: "))["value"]
    return completion(reply(mode, value, 1))


def stream(counts=None, extra=None, texts=("one", "two")):
    events = [{"choices": [{"delta": dict(content=t, **(extra or {}))}]} for t in texts]
    events.append({"choices": [{"delta": {}, "finish_reason": "length"}]})
    if counts is not None:
        events.append({"choices": [], "usage": counts})
    return Response(
        ("".join("data: " + json.dumps(e) + "\n\n" for e in events) + "data: [DONE]\n\n").encode()
    )


class WireTest(unittest.TestCase):
    def setUp(self):
        mock = patch("http.client.HTTPConnection")
        self.connection = mock.start().return_value
        self.addCleanup(mock.stop)
        self.client = Chat("http://host.invalid:8080/v1", "served", None, 2)

    def payload(self):
        method, path, body, _headers = self.connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
        return json.loads(body)

    def test_probe_and_control_both_protocols(self):
        self.connection.getresponse.side_effect = lambda: probe_reply(self.payload())
        for mode in MODES:
            first = doctor(self.client, mode, {})
            second = doctor(self.client, mode, {})
            self.assertEqual(first["status"], "supported")
            self.assertEqual(len(first["evidence"]), 3)
            self.assertNotEqual(first["evidence"][1]["request"], second["evidence"][1]["request"])

    def test_probe_errors(self):
        for response, status in [
            (Response({"error": "model does not support tools"}, 400), "unsupported"),
            (Response({"error": "bad template"}, 400), "integration_error"),
            (Response({}, 401), "integration_error"),
            (Response(b"not JSON"), "integration_error"),
            (completion(reply("native", "I cannot", 1)), "unknown"),
            (completion(reply("native", ("read_slot", {"slot": True}), 1)), "unknown"),
        ]:
            self.connection.getresponse.return_value = response
            self.assertEqual(doctor(self.client, "native", {})["status"], status)

    def test_failed_followup_and_control(self):
        for stage in (2, 3):
            self.connection.reset_mock()

            def answer(stage=stage):
                if self.connection.request.call_count == stage:
                    return completion(reply("native", "wrong", 1))
                return probe_reply(self.payload())

            self.connection.getresponse.side_effect = answer
            result = doctor(self.client, "native", {})
            self.assertEqual(result["status"], "unknown")
            self.assertEqual(len(result["evidence"]), stage)

    def test_outage_and_malformed_action(self):
        self.connection.getresponse.side_effect = TimeoutError("private address")
        result = trial(self.client, CASES["smoke-chain-1"], "native", {}, 6)
        self.assertEqual(result["status"], "infra_error")
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(self.connection.request.call_count, 1)
        self.connection.getresponse.side_effect = None
        self.connection.getresponse.return_value = completion(reply("native", "bad", 1))
        result = trial(self.client, CASES["smoke-chain-1"], "json", {}, 6)
        self.assertEqual(result["status"], "fail")
        self.assertIn("invalid_json", result["tags"])

    def test_private_boundary_and_sanitized_response(self):
        with patch.dict(os.environ, {"TEST_KEY": "privatetoken"}):
            client = Chat("http://host.invalid:8080/v1", "served", "TEST_KEY", 2)
        for mode in MODES:
            msg = reply(mode, "privatetoken http://host.invalid:8080/v1", 1)
            msg["message"]["reasoning_content"] = "private thoughts"
            self.connection.getresponse.return_value = completion(msg)
            row = trial(client, CASES["smoke-chain-1"], mode, {}, 6)
            payload = self.payload()
            self.assertEqual("tools" in payload, mode == "native")
            self.assertEqual(len(payload["messages"]), 2)
            self.assertEqual(payload["messages"][1]["content"], CASES["smoke-chain-1"]["prompt"])
            for hidden in ["D-762", "3098", "evidence", "smoke-chain-1", "world", "privatetoken"]:
                self.assertNotIn(hidden, json.dumps(payload))
            for secret in ["privatetoken", "host.invalid", "private thoughts"]:
                self.assertNotIn(secret, json.dumps(row))
            self.assertIsNone(row["turns"][0]["usage"]["completion_tokens"])

    def test_stream_measurement(self):
        with patch("dyno.backends.transport.time.monotonic", side_effect=[2.0, 5.0, 6.0]):
            data = read_stream(stream({"prompt_tokens": 2, "completion_tokens": 13}), 1.0)
        self.assertEqual(data["decode_tokens_s"], 4.0)
        self.assertEqual(data["first_visible_s"], 1.0)
        self.assertEqual(data["duration_s"], 5.0)
        self.assertEqual(data["usage"]["prompt_tokens"], 2)
        for fixture in [
            stream(),
            stream({"completion_tokens": 1}),
            stream({"completion_tokens": 3}, texts=["only"]),
            stream({"completion_tokens": 3}, {"reasoning_content": "hidden"}),
            stream({"completion_tokens": 3, "completion_tokens_details": {"reasoning_tokens": 2}}),
        ]:
            self.assertIsNone(read_stream(fixture, 0.0)["decode_tokens_s"])
        with self.assertRaises(ServiceError):
            read_stream(Response(b'data: {"choices": []}\n'), 0.0)
