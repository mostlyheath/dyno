"""Offline checks for the text workload. No external dataset or judge."""

import csv
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno import ifeval
from dyno.backends.scripted import reply
from dyno.cli import main
from dyno.results import compare, load_run
from dyno.tests.test_transport import completion


class InstructionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.live = ["--url", "http://test.invalid/v1", "--model", "served", "--target", "lab"]
        transport = patch("http.client.HTTPConnection")
        self.http = transport.start()
        self.addCleanup(transport.stop)
        self.connection = self.http.return_value

    def cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(list(map(str, args)))
        self.assertEqual(status, code, (out.getvalue(), err.getvalue()))
        return out.getvalue() if code != 2 else err.getvalue()

    def test_known_demo_report_comparison_and_csv(self):
        path = self.root / "demo"
        self.cli("demo", "--suite", "ifeval", "--out", path)
        old, new = path / "reference", path / "regression"
        self.http.assert_not_called()
        manifest, rows = load_run(new)
        self.assertEqual(manifest["evaluation"]["suite"], "dyno-ifeval-smoke-v1")
        self.assertEqual(manifest["kind"], "synthetic")
        self.assertEqual(len(rows), 8)
        self.assertIn("4 losses, 0 gains, 4 shared successes", self.cli("compare", old, new))
        self.assertIn("punctuation:no_comma", self.cli("failures", new))
        page = (path / "report.html").read_text()
        payload = json.loads(
            page.split('<script type="application/json" id="data">')[1].split("</script>")[0]
        )
        self.assertEqual(payload["info"]["scores"]["instruction_strict"]["count"], 12)
        self.assertEqual(payload["info"]["referenceScores"]["instruction_strict"]["count"], 16)
        self.cli("export", path, "--out", path / "table.csv")
        with (path / "table.csv").open(newline="") as file:
            by_model = {row["model"]: row for row in csv.DictReader(file)}
        candidate = by_model["regression"]
        self.assertEqual(candidate["instructions_scored"], "16")
        self.assertEqual(candidate["instructions_passed"], "12")
        self.assertEqual(candidate["strict_rate"], "0.5")
        self.assertEqual(candidate["instruction_strict_rate"], "0.75")
        self.assertEqual(candidate["prompt_loose_rate"], "0.75")
        self.assertEqual(candidate["instruction_loose_rate"], "0.875")
        manifest["evaluation"]["dataset_revision"] = "different"
        (new / "manifest.json").write_text(json.dumps(manifest))
        self.assertFalse(compare(old, new)[0])
        ledger = new / "trials.jsonl"
        rows[0]["instructions"].pop()
        ledger.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertIn(
            "invalid instruction results",
            self.cli("export", new, "--out", path / "bad.csv", code=2),
        )

    def test_grade_constraints_and_variants(self):
        cases, score = ifeval.load("smoke")
        for case in cases:
            for text in ("", "  \n "):
                self.assertTrue(all(not c["strict"] and not c["loose"] for c in score(case, text)))
        self.assertEqual(
            [c["strict"] for c in score(cases[0], "PUMP and Vibration, checked.")], [True, False]
        )
        self.assertEqual(
            [c["strict"] for c in score(cases[1], '"one two three four five"')], [True, False]
        )
        self.assertEqual(
            [c["loose"] for c in score(cases[1], 'Intro\n**"one two"**\nEnd')], [True, True]
        )
        self.assertFalse(score(cases[3], "not json")[0]["strict"])
        self.assertTrue(score(cases[3], '```json\n{"available":true}\n```')[0]["strict"])
        self.assertFalse(score(cases[4], "<< >> [one]")[1]["strict"])
        self.assertTrue(score(cases[5], "WELCOME BACK!")[1]["strict"])

    def test_plain_chat_no_tools_or_answer_leaks(self):
        folder = self.root / "live"
        prompts = {c["prompt"] for c in ifeval.load("smoke")[0]}

        def respond():
            payload = json.loads(self.connection.request.call_args.args[2])
            self.assertEqual(set(payload), {"model", "messages", "max_tokens", "temperature"})
            messages = payload["messages"]
            self.assertEqual(len(messages), 1)
            self.assertEqual(messages[0], {"role": "user", "content": messages[0]["content"]})
            self.assertIn(messages[0]["content"], prompts)
            return completion(
                dict(reply("native", "Pump vibration hidden-value", 1), finish_reason="length")
            )

        self.connection.getresponse.side_effect = respond
        with patch.dict(os.environ, {"IFEVAL_TEST": "hidden-value"}):
            self.cli(
                "run",
                *self.live,
                "--key-env",
                "IFEVAL_TEST",
                "--suite",
                "ifeval",
                "--repeat",
                2,
                "--out",
                folder,
            )
        self.assertEqual(self.connection.request.call_count, 17)
        manifest, rows = load_run(folder)
        self.assertEqual(manifest["inference"]["protocol"], "text")
        self.assertEqual(manifest["evaluation"]["max_turns"], 1)
        self.assertIsNone(manifest["provenance"]["tool_schema_hash"])
        self.assertIn("prompt_format", manifest["evaluation"])
        self.assertTrue(all(r["truncated"] for r in rows))
        summary = json.loads((folder / "summary.json").read_text())
        self.assertEqual(summary["truncated"], 16)
        self.assertEqual(summary["instruction_strict"]["denominator"], 32)
        self.assertEqual(summary["strict"]["denominator"], 16)
        for file in folder.iterdir():
            self.assertNotIn("hidden-value", file.read_text())
        self.assertNotIn('"reference"', (folder / "cases.json").read_text())

    def test_partial_coverage_and_malformed_response(self):
        folder = self.root / "partial"
        self.connection.getresponse.side_effect = [
            TimeoutError(),
            completion(reply("native", ("read_slot", {"slot": 1}), 1)),
            *[completion(dict(reply("native", "", 1), finish_reason=None)) for _ in range(6)],
        ]
        self.cli("run", *self.live, "--workload", "ifeval", "--warmups", 0, "--out", folder, code=1)
        _, rows = load_run(folder)
        self.assertEqual(rows[0]["status"], "infra_error")
        self.assertIn("invalid_text_response", rows[1]["tags"])
        summary = json.loads((folder / "summary.json").read_text())
        self.assertEqual(summary["truncation_unknown"], 7)
        self.assertEqual(summary["instruction_strict"], dict(count=0, denominator=14, value=0))
        self.assertEqual(summary["strict"]["denominator"], 7)
        self.cli("export", folder, "--out", folder / "partial.csv")
        self.assertFalse(compare(folder, folder)[0])

    def test_preflight_and_missing_reference(self):
        path = self.root / "out"
        for extras in (
            ["--mode", "json"],
            ["--rules"],
            ["--suite", "board"],
            ["--interface", "systemone"],
            ["--cases", "ignored.json"],
            ["--split", "holdout"],
            ["--hybrid"],
        ):
            self.cli("run", *self.live, "--workload", "ifeval", *extras, "--out", path, code=2)
        with patch.dict(sys.modules, {"instruction_following_eval": None}):
            self.assertIn(
                "optional Google scorer",
                self.cli(
                    "run",
                    *self.live,
                    "--workload",
                    "ifeval",
                    "--split",
                    "main",
                    "--out",
                    path,
                    code=2,
                ),
            )
        self.assertFalse(path.exists())
        config = self.root / "test.json"
        config.write_text(
            json.dumps(
                dict(
                    url="http://test.invalid",
                    model="model",
                    target="lab",
                    runtime=dict(server="mock"),
                    capabilities=dict(text="unsupported"),
                )
            )
        )
        flags = ["--profiles", self.root, "--profile", "test", "--workload", "ifeval"]
        self.assertIn("unsupported for text", self.cli("plan", *flags, code=1))
        self.cli("run", *flags, "--out", path, code=2)
        self.cli("run", "--config", config, "--workload", "ifeval", "--out", path, code=1)
        self.assertIsNone(
            json.loads((path / "summary.json").read_text())["instruction_strict"]["value"]
        )
        self.http.assert_not_called()
