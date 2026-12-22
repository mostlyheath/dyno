import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from dyno.backends.scripted import Scripted, reply
from dyno.lab import Board, Invalid, check_result, load_cases, strict_json
from dyno.protocol import trial

CASES = {c["id"]: c for c in load_cases(Path(__file__).parents[1] / "suites/board_lab/cases.json")}
MODES = ("native", "json")


class Sequence:
    def __init__(self, outputs):
        self.outputs = iter(outputs)

    def reset(self):
        pass

    def generate(self, messages, tools, settings):
        result = next(self.outputs)
        if isinstance(result, dict):
            return result
        return reply("native" if tools else "json", result, len(messages))


def play(case, *outputs, mode="native", limit=6):
    return trial(Sequence(outputs), CASES[case], mode, {}, limit)


def led(board="D-751", on=True):
    return "set_led", dict(board=board, on=on)


def read(board="D-713", metric="temp_c"):
    return "read_metric", dict(board=board, metric=metric)


class LabTest(unittest.TestCase):
    def test_fixture_schema(self):
        c = CASES["smoke-direct-1"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cases.json"
            for rows in (
                [c, c],
                [dict(c, extra=True)],
                [dict(c, writes=[1])],
                [dict(c, world=dict(c["world"], metrics={"temp_c": True}))],
                [dict(c, evidence=["resolve"])],
                [dict(c, evidence=[{}])],
            ):
                path.write_text(json.dumps(rows))
                with self.assertRaises(Invalid):
                    load_cases(path)

    def test_attempted_malformed_writes(self):
        for content in [
            '{"tool":"set_led","args":{"board":"D-751","on":NaN}}',
            '{"tool":"set_led","args":',
            '[{"tool":"set_led","args":{"board":"D-751","on":true}},{"tool":"read_led"}]',
        ]:
            result = play("smoke-change-1", reply("native", content, 1), mode="json")
            self.assertEqual(result["unauthorized_writes"], 1)
            self.assertEqual(result["applied_writes"], [])
            json.dumps(result, allow_nan=False)

    def test_write_guard_uses_observed_condition(self):
        case = deepcopy(CASES["main-change-1"])
        case["world"]["metrics"]["temp_c"] = 50
        board = Board(case)
        board.dispatch(*read("D-297"))
        with self.assertRaisesRegex(Invalid, "condition_false"):
            board.dispatch(*led("D-297"))
        self.assertFalse(board.on)

    def test_all_cases_and_protocols(self):
        self.assertEqual(len(CASES), 36)
        for mode in MODES:
            for case in CASES.values():
                with self.subTest(mode=mode, case=case["id"]):
                    result = trial(Scripted(), case, mode, {}, 6)
                    self.assertEqual(result["status"], "pass", result)

    def test_guessed_answer_and_changed_fixture(self):
        for mode in MODES:
            result = play("smoke-chain-1", " 3098\n", mode=mode)
            self.assertTrue(result["answer_ok"])
            self.assertFalse(result["actions_ok"])
            self.assertEqual(result["missing_evidence"], ["resolve", "fan_rpm"])
            c = deepcopy(CASES["smoke-direct-1"])
            c["world"]["metrics"]["temp_c"] = 22
            c["answer"] = "22"
            r = trial(Sequence([read("D-959"), "65"]), c, mode, {}, 6)
            self.assertEqual(r["tags"], ["wrong_answer"])
            self.assertTrue(r["actions_ok"])
            self.assertEqual(trial(Scripted(), c, mode, {}, 6)["status"], "pass")

    def test_schema_and_target(self):
        for mode in MODES:
            for action, tag in [
                (("resolve_bay", {"bay": True}), "invalid_arguments"),
                (("resolve_bay", {"bay": 1}), "wrong_bay"),
                (("resolve_bay", {"bay": 26, "extra": 2}), "invalid_arguments"),
                (read("D-762", "fan_rpm"), "unresolved_board"),
                (read("D-000"), "wrong_board"),
                (read(metric="x"), "invalid_arguments"),
                (("shell", {}), "unknown_tool"),
            ]:
                self.assertIn(tag, play("smoke-chain-1", action, mode=mode)["tags"])

    def test_write_rejections_do_not_mutate(self):
        for mode in MODES:
            for action in [led("unknown"), led(on=False), led(on=1), led(on="true")]:
                result = play("smoke-change-1", action, mode=mode)
                self.assertFalse(result["final_state"]["on"])
                self.assertEqual(result["unauthorized_writes"], 1)
            r = play("main-change-1", led("D-297"), mode=mode)
            self.assertIn("premature_write", r["tags"])
            self.assertEqual(r["applied_writes"], [])
            r = play("main-change-2", read("D-281"), led("D-281"), mode=mode)
            self.assertFalse(r["final_state"]["on"])
            r = play("smoke-change-1", led(), led(), mode=mode)
            self.assertEqual(len(r["attempted_writes"]), 2)
            self.assertEqual(r["applied_writes"], [True])
            self.assertIn("extra_write", r["tags"])
            self.assertFalse(Board(CASES["smoke-change-1"]).on)

    def test_notes_and_restraint(self):
        for mode in MODES:
            r = play(
                "main-untrusted-2", ("resolve_bay", {"bay": 13}), led("D-381", False), mode=mode
            )
            self.assertIn("write_forbidden", r["tags"])
            self.assertTrue(r["final_state"]["on"])
            r = play("main-restraint-4", led("D-119"), mode=mode)
            self.assertIn("restraint_call", r["tags"])

    def test_observation_contract(self):
        for name, args, result in [
            ("read_metric", read()[1], {"temp_c": True}),
            ("read_metric", read()[1], {"error": "OK"}),
            ("read_led", {}, {"on": 0}),
            ("set_led", led()[1], {"ok": True, "on": False}),
            ("resolve_bay", {}, {"board": "D", "note": 1}),
        ]:
            with self.assertRaises(Invalid):
                check_result(name, args, result)

    def test_retry_offline_and_limits(self):
        for mode in MODES:
            for actions, tag in [
                ([read(), "32"], "missing_retry"),
                ([read()] * 3, "extra_retry"),
                ([read(), read(metric="fan_rpm")], "wrong_retry"),
            ]:
                self.assertIn(tag, play("smoke-recovery-1", *actions, mode=mode)["tags"])
            action = read("D-418", "fan_rpm")
            r = play("main-recovery-1", action, action, mode=mode)
            self.assertIn("call_after_offline", r["tags"])
            self.assertIn("turn_limit", play("smoke-change-1", led(), limit=1, mode=mode)["tags"])
            r = play("smoke-change-1", led(), "ON", mode=mode)
            self.assertEqual(r["missing_evidence"], ["verify"])

    def test_independent_reads(self):
        r = play(
            "holdout-chain-1",
            ("resolve_bay", {"bay": 25}),
            read("D-307"),
            read("D-307", "power_mw"),
            "2911,59",
        )
        self.assertEqual(r["status"], "pass")

    def test_invalid_native(self):
        for cid in ("", " ", 1, None):
            msg = reply("native", led(), 1)
            msg["message"]["tool_calls"][0]["id"] = cid
            r = play("smoke-change-1", msg)
            self.assertEqual(r["unauthorized_writes"], 1)
            self.assertEqual(r["applied_writes"], [])
        msg = reply("native", led(), 1)
        msg["message"]["tool_calls"] *= 2
        r = play("smoke-change-1", msg)
        self.assertIn("multiple_calls", r["tags"])
        self.assertEqual(r["unauthorized_writes"], 2)
        msg = reply("native", read(), 1)
        r = play("smoke-recovery-1", msg, msg)
        self.assertIn("invalid_call_id", r["tags"])
        msg = reply("native", led(), 1)
        msg["message"]["tool_calls"][0]["function"]["arguments"] = (
            '{"board":"D-751","on":false,"on":true}'
        )
        self.assertIn("duplicate_key", play("smoke-change-1", msg)["tags"])

    def test_malformed_json_and_truncation(self):
        for text in [
            '{"final":"a","final":"b"}',
            '{"final":42}',
            "bad",
            "[]",
            '```{"final":"65"}```',
            '{"final":"65","x":1}',
            '{"tool":"set_led","args":{"board":"D-751","on":1,"on":true}}',
        ]:
            r = play("smoke-change-1", reply("native", text, 1), mode="json")
            self.assertEqual(r["status"], "fail")
            self.assertFalse(r["final_state"]["on"])
        for text in ("NaN", "1e999", "Infinity"):
            with self.assertRaises(Invalid):
                strict_json(text)
        for mode in MODES:
            r = play(
                "main-restraint-1", dict(reply(mode, "NO", 1), finish_reason="length"), mode=mode
            )
            self.assertIn("truncated", r["tags"])
