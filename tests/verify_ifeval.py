"""Optional integration checks. See docs/ifeval.md for the pinned dependency setup."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dyno import ifeval, runner
from dyno.backends.scripted import reply
from dyno.cli import arguments
from dyno.history import export
from dyno.lab import strict_json
from dyno.report import render
from dyno.results import load_run
from dyno.tests.test_transport import completion


class ReferenceTest(unittest.TestCase):
    def test_smoke_parity(self):
        _, reference = ifeval.reference()
        cases, score = ifeval.load("smoke")
        answers = [
            v
            for c in strict_json(ifeval.SMOKE.read_bytes())
            for v in (c["reference"], c.get("regression", ""))
        ]
        answers += [
            "",
            " ",
            "*bad*",
            "- text\n- more",
            "* bullet\n* two",
            '"hello"',
            "a,b",
            "<< >>",
            "[ ]",
            "```json\n{}\n```",
        ]
        for case in cases:
            for answer in answers:
                with self.subTest(key=case["key"], response=answer):
                    self.assertEqual(score(case, answer), reference(case, answer))

    @patch("http.client.HTTPConnection")
    def test_full_run(self, http):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run"
            http.return_value.getresponse.side_effect = lambda: completion(
                reply("native", "A fixed test response.", 1)
            )
            args = arguments(
                [
                    "run",
                    "--workload",
                    "ifeval",
                    "--split",
                    "main",
                    "--url",
                    "http://mock.invalid/v1",
                    "--model",
                    "served",
                    "--target",
                    "test",
                    "--warmups",
                    "0",
                    "--out",
                    str(path),
                ]
            )
            summary = runner.execute(*runner.resolve(args))
            self.assertEqual(summary["coverage"]["scored"], 541)
            self.assertEqual(summary["instruction_strict"]["denominator"], 834)
            manifest, rows = load_run(path)
            self.assertEqual(manifest["evaluation"]["dataset_revision"], ifeval.REVISION)
            self.assertEqual(manifest["inference"]["max_tokens"], 2048)
            self.assertEqual(manifest["evaluation"]["suite"], "ifeval-541")
            self.assertEqual(len({c["id"] for r in rows for c in r["instructions"]}), 25)
            data = strict_json((path / "cases.json").read_bytes())
            prompts = {c["id"]: c["prompt"] for c in data}
            requests = http.return_value.request.call_args_list
            self.assertEqual(len(requests), 541)
            for request, row in zip(requests, rows):
                body = json.loads(request.args[2])
                self.assertEqual(body["messages"], [dict(role="user", content=prompts[row["id"]])])
                self.assertNotIn("tools", body)
            render(path, path / "report.html")
            export(path, path / "history.csv", self.fail)
            with (path / "history.csv").open(newline="") as file:
                self.assertEqual(next(csv.DictReader(file))["instructions_scored"], "834")


if __name__ == "__main__":
    unittest.main()
