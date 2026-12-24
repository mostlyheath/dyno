"""Policy simulations consume complete direct-response ledgers and make no requests."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno import hybrid, simulate
from dyno import technician as tech
from dyno.cli import main
from dyno.results import load_run
from dyno.tests.test_transport import Response, completion


class SimulationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.aliases = self.root / "aliases.json"
        self.aliases.write_text('{"Celsius":"temp_c","lamp":"led"}')

    def cli(self, *args, code=0):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            rc = main(list(map(str, args)))
        self.assertEqual(rc, code, output.getvalue())
        return output.getvalue()

    def record(self, name, interface="systemone", *extra):
        path = self.root / name

        def answer():
            if interface == "systemone":
                return Response(
                    dict(
                        model="served",
                        answers=dict(
                            action=dict(type="choice", choice="led"),
                            target=dict(type="text", text="bay 12"),
                        ),
                    )
                )
            return completion(
                dict(
                    message=dict(content='{"action":"led","target":"bay 12"}'), finish_reason="stop"
                )
            )

        with patch("http.client.HTTPConnection") as wire:
            wire.return_value.getresponse.side_effect = answer
            self.cli(
                "run",
                "--url",
                "http://example.invalid/v1",
                "--model",
                "served",
                "--target",
                "host",
                "--interface",
                interface,
                "--workload",
                "extract",
                "--split",
                "main",
                "--repeat",
                2,
                "--out",
                path,
                *extra,
            )
        return path

    def test_matched_policies(self):
        direct = self.record("direct")
        chat = self.record("chat", "chat-completions")
        out = self.root / "analysis"
        with patch("http.client.HTTPConnection") as wire:
            text = self.cli("simulate", direct, chat, "--aliases", self.aliases, "--out", out)
            data = json.loads(
                self.cli("simulate", direct, chat, "--aliases", self.aliases, "--json")
            )
            self.cli("simulate", direct, "--out", out, code=2)
            wire.assert_not_called()
        self.assertEqual(text, (out / "report.md").read_text())
        self.assertEqual(data, json.loads((out / "simulation.json").read_text()))
        self.assertFalse(data["deployment_target"])
        self.assertNotIn("duration_s", str(data))
        self.assertNotIn("example.invalid", str(data))
        self.assertEqual((data["cases"], data["trials"]), (18, 36))
        results = {r["label"]: r for r in data["results"]}
        self.assertEqual(len(results), 10)
        self.assertEqual(len(data["pairs"]), 45)
        self.assertEqual(results["rules"]["unnecessary_clarifications"], 4)
        self.assertEqual(results["rules"]["consistent"], 16)
        self.assertEqual(results["direct/model"]["model_calls"], 36)
        self.assertEqual(results["direct/hybrid"]["model_calls"], 6)
        self.assertEqual(results["direct/fallback"]["model_calls"], 8)
        self.assertEqual(results["chat/hybrid"]["trials"], results["direct/hybrid"]["trials"])
        previous = hybrid.evaluate(direct)
        self.assertEqual(previous["passes"]["combined"], results["direct/hybrid"]["passed"])
        self.assertEqual(previous["consultations"], 6)

    def test_bad_sources(self):
        direct = self.record("one")
        different = self.record("two", "chat-completions", "--order-seed", 42)
        routed = self.record("routed", "systemone", "--hybrid")
        for paths in [(direct, direct), (direct, different), (routed,)]:
            self.cli("simulate", *paths, code=2)
        ledger = direct / "trials.jsonl"
        _, rows = load_run(direct)
        original = ledger.read_text().splitlines()
        ledger.write_text("\n".join(reversed(original)) + "\n")
        self.cli("simulate", direct, code=2)
        for fields in (dict(status="infra_error"), dict(turns=[]), dict(plan={"action": "bogus"})):
            ledger.write_text(
                "\n".join([json.dumps(dict(rows[0], **fields)), *original[1:]]) + "\n"
            )
            self.cli("simulate", direct, code=2)
        ledger.write_text("\n".join(original[1:]) + "\n")
        self.cli("simulate", direct, code=2)

    def test_aliases_and_guards(self):
        aliases = simulate.read_aliases(self.aliases)
        specs = tech.questions("extract")
        for prompt, action in [
            ("Is the LAMP on D-120 lit?", "led"),
            ("Celsius reading on bay 2?", "temp_c"),
            ("Read the lamp", "clarify"),
            ("Turn off the lamp on D-100", "unsupported"),
            ("Clamps on bay 2?", "unsupported"),
            ("Lamp and Celsius on D-100?", "unsupported"),
        ]:
            policy = simulate.Policy({}, "aliases", aliases)
            self.assertEqual(policy.decide(prompt, specs)["decision"]["action"], action)
            self.assertFalse(policy.consulted)
        for policy in ("aliases-hybrid", "fallback"):
            backend = simulate.Policy({}, policy, aliases)
            backend.decide("Set the lamp on D-100", specs)
            self.assertFalse(backend.consulted)
        for raw in ("{}", '{"a":"clarify"}', '{"a":"led","A":"fan_rpm"}', '{"x":"bad"}'):
            self.aliases.write_text(raw)
            with self.assertRaises(ValueError):
                simulate.read_aliases(self.aliases)

    def test_invalid_proposals_keep_local_decision(self):
        for event in [
            dict(decision=dict(action="led", target="bay 7")),
            dict(message=dict(content=None), finish_reason="length"),
            dict(message=dict(content="oops"), finish_reason="stop"),
        ]:
            backend = simulate.Policy(event, "aliases-hybrid", {"lamp": "led"})
            decision = backend.decide("Lamp on bay 8 or bay 9?", tech.questions("extract"))
            self.assertTrue(backend.consulted)
            self.assertEqual(decision["decision"]["action"], "clarify")
