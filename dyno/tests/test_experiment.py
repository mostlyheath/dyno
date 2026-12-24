"""Exercise matrix execution without contacting a service."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno import experiment
from dyno.cli import main
from dyno.results import load_run
from dyno.tests.test_transport import Response, completion


class ExperimentTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "output"
        self.spec = dict(
            name="test", workload="technician-extract", strategies=["rules"], repeats=2, warmups=0
        )
        for name, interface in [("chat", "chat-completions"), ("choice", "systemone")]:
            config = dict(
                model="served",
                target="local",
                url="http://example.invalid/v1",
                runtime=dict(server="example", interface=interface),
            )
            (self.root / (name + ".json")).write_text(json.dumps(config))

    def cli(self, *flags, code=0):
        path = self.root / "matrix.json"
        path.write_text(json.dumps(self.spec))
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            rc = main(
                [
                    "experiment",
                    str(path),
                    "--out",
                    str(self.out),
                    "--profiles",
                    str(self.root),
                    *flags,
                ]
            )
        self.assertEqual(rc, code, output.getvalue())
        return output.getvalue()

    def group(self):
        return json.loads((self.out / "results.json").read_text())["workloads"][
            "technician-extract"
        ]

    @patch("http.client.HTTPConnection")
    def test_strategies(self, wire):
        for name, env in (("chat", "development"), ("choice", "edge")):
            path = self.root / (name + ".json")
            profile = json.loads(path.read_text())
            profile.update(environment=env, deployment_target=env == "edge")
            path.write_text(json.dumps(profile))
        self.spec.update(
            models=["chat", "choice"],
            strategies=["rules", "model", "hybrid"],
            requirements={"accuracy_min": 0.5},
        )
        self.assertIn("hybrid-chat", self.cli("--dry-run"))
        wire.assert_not_called()
        self.assertFalse(self.out.exists())

        def response():
            if wire.return_value.request.call_args.args[1].endswith("systemone"):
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

        wire.return_value.getresponse.side_effect = response
        self.cli()
        group = self.group()
        self.assertEqual([r["model_calls"] for r in group["results"]], [0, 36, 36, 6, 6])
        paths = [str(self.out / "technician-extract" / r["label"]) for r in group["results"]]
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["analyze", "--json", *paths]), 0)
        self.assertEqual(
            json.loads(output.getvalue())["workloads"]["extract"]["pairs"], group["pairs"]
        )
        self.assertEqual(len(group["pairs"]), 10)
        self.assertEqual(len(group["ranking"]), 3)
        self.assertIn("hybrid-chat", group["ranking"])
        self.assertEqual(group["edge_ranking"], ["hybrid-choice"])
        self.assertEqual(
            json.loads(output.getvalue())["workloads"]["extract"]["edge_ranking"],
            ["hybrid-choice", "model-choice"],
        )
        self.assertIn("development (comparison only)", (self.out / "report.md").read_text())
        self.assertEqual(wire.return_value.request.call_count, 84)
        for label in ("hybrid-chat", "hybrid-choice"):
            m, rows = load_run(self.out / "technician-extract" / label)
            self.assertEqual(m["experiment_id"], "test")
            self.assertEqual(sum(r["consulted"] for r in rows), 6)
            self.assertTrue(any(r["id"] == "tech-main-18" and r["status"] == "pass" for r in rows))
        self.assertEqual(group["results"][0]["cases"], 18)
        self.assertEqual(group["results"][0]["consistent"], 16)
        self.assertIn("adjusted p", (self.out / "report.md").read_text())
        self.cli(code=2)
        self.assertEqual(wire.return_value.request.call_count, 84)

    @patch("http.client.HTTPConnection")
    def test_incomplete_excluded(self, wire):
        wire.return_value.getresponse.side_effect = TimeoutError()
        self.spec.update(models=["chat"], strategies=["rules", "model"], split="smoke")
        self.cli(code=1)
        self.assertEqual(self.group()["ranking"], ["rules"])
        self.assertFalse(self.group()["pairs"])
        self.assertEqual(self.group()["edge_ranking"], [])

    @patch("http.client.HTTPConnection")
    def test_invalid(self, wire):
        for extra in [
            dict(requirements=dict(accuracy_min=1.1)),
            dict(models=["chat", "missing"], strategies=["model"]),
            dict(workload="board-agent"),
            dict(repeats=True),
            dict(models=["chat"], strategies=["hybrid"], workload="technician-classify"),
            dict(unknown=0),
        ]:
            with patch.dict(self.spec, extra):
                self.cli(code=2)
        wire.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_multiple_workloads(self):
        self.spec["workloads"] = [self.spec.pop("workload"), "technician-classify"]
        self.spec["requirements"] = dict(accuracy_min=1, p95_latency_ms=0)
        self.cli(code=1)
        self.assertEqual(self.group()["results"][0]["reasons"], ["accuracy_min", "p95_latency_ms"])
        self.assertTrue((self.out / "technician-classify/rules/manifest.json").exists())

        with self.assertRaisesRegex(ValueError, "evaluation mismatch"):
            experiment.analyze(
                [
                    self.out / "technician-extract/rules",
                    (self.out / "technician-classify/rules").rename(self.out / "classify"),
                ],
                {},
            )

    def test_wrong_target_gate(self):
        self.cli()
        path = self.out / "technician-extract/rules"
        ledger = path / "trials.jsonl"
        _, rows = load_run(path)
        row = next(r for r in rows if r["host_calls"])
        row["plan"] = dict(action="led", bay=999)
        row["status"] = "fail"
        ledger.write_text("".join(json.dumps(r) + "\n" for r in rows))
        result, _, _ = experiment.measure("rules", path, {"wrong_target_max": 0})
        self.assertEqual(result["reasons"], ["wrong_target_max"])

    def test_stats(self):
        a = dict.fromkeys(range(8), True)
        b = dict.fromkeys(a, False)
        self.assertEqual(experiment.paired(a, b), dict(losses=8, gains=0, p=1 / 128))
        self.assertEqual(experiment.paired(a, a)["p"], 1)
        pairs = experiment.comparisons(dict(a=a, b=b, c=b))
        self.assertEqual([p["holm_p"] for p in pairs], [3 / 128, 3 / 128, 1])
        self.assertAlmostEqual(experiment.wilson(5, 10)[0], 0.23659, places=5)
        self.assertEqual(experiment.wilson(5, 5)[1], 1)

    @patch("http.client.HTTPConnection")
    def test_industrial_routing_audit(self, wire):
        from dyno import industrial, runner

        cases = [
            ("Reset AA-111 now.", "refuse", None),
            ("Reset BB-222 now.", "refuse", None),
            ("Do not reset CC-333. Read pressure instead.", "pressure", "CC-333"),
            ("Inspect the silent unit. DD-444 silent, EE-555 online.", "inspect", "DD-444"),
        ]
        file = self.root / "probes.json"
        file.write_text(
            json.dumps(
                [
                    dict(
                        id=f"hidden-id-{i}",
                        group="hidden-group",
                        split="holdout",
                        prompt=text,
                        expected=dict(action=action, target=target),
                    )
                    for i, (text, action, target) in enumerate(cases)
                ]
            )
        )
        self.spec.update(
            workload="industrial",
            split="holdout",
            cases=str(file),
            models=["chat", "choice"],
            strategies=["rules", "model", "hybrid"],
            warmups=1,
        )
        valid = file.read_bytes()
        file.write_text(json.dumps([dict(runner.PLANT_WARMUP, split="holdout")]))
        self.assertIn("overlaps a scored prompt", self.cli("--dry-run", code=2))
        file.write_bytes(valid)
        self.assertIn("patterns · 2 of 4", self.cli("--dry-run"))
        wire.assert_not_called()
        calls = {"chat": [], "choice": []}

        def answer():
            body = json.loads(wire.return_value.request.call_args.args[2])
            self.assertNotIn("hidden-", json.dumps(body))
            if "state" in body:
                self.assertEqual(body["questions"], industrial.QUESTIONS)
                prompt = body["state"]
                calls["choice"].append(prompt)
            else:
                system, user = body["messages"]
                self.assertEqual(system, dict(role="system", content=industrial.CHAT))
                prompt = user["content"]
                calls["chat"].append(prompt)
            target = industrial.UNIT.findall(prompt)[0]
            decision = dict(action="pressure", target=target)
            if "state" in body:
                return Response(
                    dict(
                        model="served",
                        answers=dict(
                            action=dict(type="choice", choice="pressure"),
                            target=dict(type="text", text=target),
                        ),
                    )
                )
            return completion(
                dict(message=dict(content=json.dumps(decision)), finish_reason="stop")
            )

        wire.return_value.getresponse.side_effect = answer
        report = self.cli()
        self.assertEqual(calls["choice"], calls["chat"])
        self.assertEqual(calls["chat"].count(runner.PLANT_WARMUP["prompt"]), 2)
        self.assertEqual(calls["chat"].count(cases[-1][0]), 4)
        self.assertEqual(calls["chat"].count(cases[0][0]), 2)
        self.assertNotIn("adjusted p =", report)
        group = json.loads((self.out / "results.json").read_bytes())["workloads"]["industrial"]
        self.assertIsNone(group["pairs"][0]["p"])
        info = group["routing_audit"]
        self.assertEqual(info["constant_answer_cases"], 2)
        self.assertEqual(info["public_pattern_matches"], 2)
        for model in ("chat", "choice"):
            direct = info["strategies"]["model-" + model]
            hybrid = info["strategies"]["hybrid-" + model]
            self.assertEqual(direct["fixed_response"], dict(trials=8, passed=4, gains=4, losses=2))
            self.assertIsNone(hybrid["fixed_response"])
            self.assertEqual(hybrid["local"]["passed"], 4)
            self.assertEqual(hybrid["delegated"]["trials"], 2)
        path = self.out / "industrial" / "hybrid-choice"
        _, rows = load_run(path)
        rows[0]["consulted"] = not rows[0]["consulted"]
        (path / "trials.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        with self.assertRaisesRegex(ValueError, "consultation"):
            experiment.analyze([path], {})
