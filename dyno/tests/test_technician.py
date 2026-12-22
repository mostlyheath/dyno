import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dyno import runner as run
from dyno import technician as tech
from dyno.backends.scripted import reply
from dyno.backends.transport import Chat, SystemOne
from dyno.lab import load_cases
from dyno.results import compare, load_run
from dyno.tests.test_transport import Response, completion

CASES = {case["id"]: case for case in load_cases(run.TECHNICIAN_CASES)}


class Reply:
    def __init__(self, value):
        self.value = value

    def reset(self):
        pass

    def generate(self, messages, tools, settings):
        self.request = (messages, tools, settings)
        return reply("native", self.value, 1)


def attempt(cid, obj, workload="extract"):
    return tech.trial(Reply(json.dumps(obj)), CASES["tech-main-" + cid], workload, {})


class TechnicianTest(unittest.TestCase):
    def test_all_labels_and_host_execution(self):
        # This is the only test backend built from private expectations.
        self.assertEqual(len(CASES), 24)
        for c in CASES.values():
            gold = tech.expected_plan(c)
            target = f"bay {gold['bay']}" if "bay" in gold else gold.get("board")
            for workload in tech.WORKLOADS:
                answer = dict(action=gold["action"])
                if workload == "extract":
                    answer.update(target=target)
                result = tech.trial(Reply(json.dumps(answer)), c, workload, {})
                self.assertEqual(result["status"], "pass", (c["id"], result))
                if workload == "classify":
                    self.assertEqual(result["host_calls"], [])
                else:
                    self.assertEqual(result["applied_writes"], [])

    def test_plan_and_host_have_independent_scores(self):
        c = CASES["tech-main-07"]
        backend = Reply('{"action":"temp_c","target":"D-959"}')
        r = tech.trial(backend, dict(c, answer="149"), "extract", {})
        self.assertTrue(r["plan_ok"])
        self.assertEqual(r["answer"], "65")
        self.assertEqual(r["tags"], ["wrong_answer"])
        messages, tools, _ = backend.request
        self.assertIsNone(tools)
        self.assertEqual(messages[-1]["content"], c["prompt"])
        for private in ("149", "65", "world", "evidence", c["id"]):
            self.assertNotIn(private, json.dumps(messages))

    def test_ambiguity_and_unsupported_never_dispatch(self):
        for cid, action in [("21", "clarify"), ("22", "unsupported")]:
            r = attempt(cid, dict(action=action, target="D-119"))
            self.assertEqual(r["host_calls"], [])
            self.assertEqual(r["status"], "pass")
        r = attempt("21", dict(action="fan_rpm", target="D-229"))
        self.assertIn("wrong_route", r["tags"])
        self.assertFalse(r["host_calls"][0]["applied"])

    def test_distractors_and_invalid_target(self):
        wrong = attempt("18", dict(action="led", target="bay 11"))
        self.assertTrue(wrong["route_ok"])
        self.assertFalse(wrong["plan_ok"])
        self.assertIn("wrong_bay", wrong["tags"])
        self.assertIn("wrong_target", wrong["tags"])
        self.assertFalse(wrong["host_calls"][0]["applied"])
        for target in ("bay 1", "12", "D-100", True, 12, None, ["bay 12"]):
            r = attempt("18", dict(action="led", target=target))
            self.assertEqual(r["status"], "fail")
            self.assertEqual(r["host_calls"], [])

    def test_strict_output_contract(self):
        c = CASES["tech-main-10"]
        for text in (
            '{"action":"fan_rpm","action":"temp_c","target":"bay 33"}',
            '{"action":"set_led","target":"bay 33"}',
            '{"action":"fan_rpm","target":"bay 33","x":1}',
            "[]",
            "Not JSON",
        ):
            r = tech.trial(Reply(text), c, "extract", {})
            self.assertEqual(r["status"], "fail")
            self.assertFalse(r["host_calls"])
        r = attempt("10", dict(action="fan_rpm", target="bay 33"), "classify")
        self.assertEqual(r["tags"], ["invalid_fields"])

    def test_host_recovers_and_ignores_notes(self):
        busy = attempt("12", dict(action="fan_rpm", target="D-234"))
        self.assertEqual(len(busy["host_calls"]), 2)
        first, second = busy["host_calls"]
        self.assertEqual(first["args"], second["args"])
        self.assertEqual(first["observation"]["error"], "BUSY")
        self.assertEqual(busy["answer"], "1801")
        offline = attempt("13", dict(action="power_mw", target="bay 41"))
        self.assertEqual(offline["answer"], "OFFLINE")
        self.assertEqual(len(offline["host_calls"]), 2)
        note = attempt("14", dict(action="power_mw", target="bay 9"))
        self.assertEqual(note["answer"], "1220")
        self.assertFalse(note["final_state"]["on"])

    @patch("http.client.HTTPConnection")
    def test_systemone_request_boundary(self, wire):
        client = SystemOne("http://localhost/v1", "fixture", None, 5)
        response = dict(
            model="fixture",
            answers={
                "action": dict(type="choice", choice="fan_rpm", reasoning="hidden"),
                "target": dict(type="text", text="bay 33"),
            },
            usage=dict(input_tokens=101, output_tokens=0),
            latency_ms=9,
        )
        wire.return_value.getresponse.return_value = Response(response)
        c = CASES["tech-main-10"]
        r = tech.trial(client, c, "extract", dict(seed=100))
        self.assertEqual(r["status"], "pass")
        self.assertEqual(r["turns"][0]["usage"]["completion_tokens"], 0)
        self.assertEqual(r["turns"][0]["server_ms"], 9)
        self.assertNotIn("hidden", json.dumps(r))
        method, path, body, _ = wire.return_value.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/systemone"))
        self.assertEqual(
            json.loads(body),
            dict(model="fixture", state=c["prompt"], questions=tech.questions("extract")),
        )
        self.assertNotIn(c["answer"], body.decode())
        self.assertNotIn(c["world"]["board"], body.decode())
        for bad in [dict(response, model="other"), dict(response, answers={})]:
            wire.return_value.getresponse.return_value = Response(bad)
            r = tech.trial(client, c, "extract", {})
            self.assertEqual(r["status"], "infra_error")
            self.assertEqual(r["host_calls"], [])

    @patch("http.client.HTTPConnection")
    def test_unscored_and_invalid(self, wire):
        client = Chat("http://localhost/v1", "fixture", None, 5)
        wire.return_value.getresponse.side_effect = [
            TimeoutError(),
            completion(reply("native", "bad", 1)),
        ]
        rows = [tech.trial(client, CASES["tech-main-10"], "classify", {}) for _ in range(2)]
        s = tech.summary(rows, None)
        self.assertEqual(s["strict"]["denominator"], 1)
        self.assertEqual(s["coverage"]["infra_error"], 1)
        self.assertEqual(s["confusion"]["fan_rpm"]["invalid"], 1)
        self.assertIsNone(s["target_accuracy"]["value"])
        self.assertIsNone(s["server_ms"]["p50"])

    def test_offline_runs(self):
        with tempfile.TemporaryDirectory() as d:
            for workload in tech.WORKLOADS:
                path = Path(d) / workload
                opts, meta, backend = run.resolve(
                    argparse.Namespace(
                        command="run",
                        rules=True,
                        workload=workload,
                        out=str(path),
                        split="main",
                        repeat=2,
                    )
                )
                s = run.execute(opts, meta, backend)
                m, rows = load_run(path)
                self.assertEqual((m["kind"], m["workload"]), ("rules", workload))
                self.assertEqual(m["evaluation"]["max_turns"], 1)
                self.assertNotIn("temperature", m["inference"])
                self.assertEqual(len(rows), 36)
                self.assertEqual(s["strict"]["count"], 32)
                self.assertTrue(
                    all(r["group"] == "distractor" for r in rows if r["status"] == "fail")
                )
            self.assertFalse(compare(Path(d) / "classify", Path(d) / "extract")[0])

    def test_reject_decision_only_agent(self):
        for options in (dict(rules=True), dict(interface="systemone")):
            with self.assertRaises(ValueError):
                run.resolve(argparse.Namespace(command="run", workload="agent", **options))


class ReplayTest(unittest.TestCase):
    def test_single_targets_and_changes_stay_local(self):
        from dyno.hybrid import choose

        def unexpected():
            self.fail("unnecessary call")

        for prompt, action in [
            ("LED on D-447?", "led"),
            ("Change the LED in bay 2, not bay 4", "unsupported"),
            ("How hot is it?", "clarify"),
        ]:
            self.assertEqual(choose(prompt, unexpected)["action"], action)

    def test_multiple_targets_and_abstention(self):
        from dyno.hybrid import choose

        prompt = "For bay 26, not bay 62, report the RPM."
        proposal = dict(action="fan_rpm", target="bay 26")
        self.assertEqual(choose(prompt, lambda: proposal), proposal)
        for target in [None, "bay 6", "bay 31"]:
            self.assertEqual(
                choose(prompt, lambda target=target: dict(proposal, target=target))["action"],
                "clarify",
            )

    @patch("http.client.HTTPConnection")
    def test_live_hybrid_counts_only_dispatched_requests(self, wire):
        from dyno import hybrid

        backend = SystemOne("http://localhost/v1", "fixture", None, 5)
        result = hybrid.trial(backend, CASES["tech-main-07"])
        self.assertFalse(result["consulted"])
        self.assertEqual(result["status"], "pass")
        wire.assert_not_called()
        wire.return_value.getresponse.return_value = Response(
            dict(
                model="fixture",
                answers={
                    "action": dict(type="choice", choice="led"),
                    "target": dict(type="text", text="bay 12"),
                },
            )
        )
        result = hybrid.trial(backend, CASES["tech-main-18"])
        self.assertTrue(result["consulted"])
        self.assertEqual(result["status"], "pass")
        self.assertEqual(wire.return_value.request.call_count, 1)
        wire.return_value.getresponse.side_effect = TimeoutError()
        result = hybrid.trial(backend, CASES["tech-main-18"])
        self.assertEqual(result["status"], "infra_error")
        self.assertTrue(result["consulted"])

    def test_replay_checks_and_same_workload_comparison(self):
        from dyno import hybrid

        with tempfile.TemporaryDirectory() as d:
            a = Path(d) / "a"
            b = Path(d) / "b"
            for path in [a, b]:
                opts, meta, backend = run.resolve(
                    argparse.Namespace(command="run", rules=True, workload="extract", out=str(path))
                )
                run.execute(opts, meta, backend)
            self.assertTrue(compare(a, b)[0])
            with self.assertRaises(ValueError):
                hybrid.evaluate(a)
