"""Run the documentation examples in disposable directories without a real endpoint."""

import csv
import io
import json
import os
import re
import shlex
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno.cli import main
from dyno.tests.test_transport import completion

ROOT = Path(__file__).resolve().parents[1]


class DocumentationTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)
        network = patch(
            "socket.create_connection", side_effect=AssertionError("unexpected network access")
        )
        network.start()
        self.addCleanup(network.stop)
        wire = patch("http.client.HTTPConnection")
        self.wire = wire.start()
        self.addCleanup(wire.stop)

    def commands(self, doc):
        for line in doc.splitlines():
            if line.startswith("python3 -m dyno "):
                args = shlex.split(line)[3:]
                if args == ["check"]:
                    continue  # The installed suite runs separately in CI.
                output = io.StringIO()
                with redirect_stdout(output), redirect_stderr(output):
                    code = main(args)
                self.assertEqual(code, 0, (line, output.getvalue()))

    def test_first_experiment(self):
        Path("examples").mkdir()
        shutil.copy(ROOT / "examples/experiment.json", "examples")
        self.commands((ROOT / "docs/README.md").read_text())
        self.wire.assert_not_called()
        study = Path("runs/first-study")
        groups = json.loads((study / "results.json").read_text())["workloads"]
        self.assertEqual(set(groups), {"technician-extract", "technician-classify"})
        for group in groups.values():
            self.assertEqual(group["ranking"], ["rules"])
            self.assertFalse(group["edge_ranking"])
            row = group["results"][0]
            self.assertEqual((row["passed"], row["planned"], row["cases"]), (48, 54, 18))
        self.assertIn("tech-main-18", (study / "extraction.html").read_text(encoding="utf-8"))
        with (study / "history.csv").open() as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 2)

    def test_edge_collection_and_offline_review(self):
        doc = (ROOT / "docs/edge-evaluation.md").read_text()
        profile, study = re.findall(r"```json\n(.*?)\n```", doc, re.S)
        Path("profiles").mkdir()
        Path("private").mkdir()
        Path("profiles/edge-unit.json").write_text(
            profile.replace("replace-with-served-model-id", "served")
        )
        Path("private/edge-study.json").write_text(study)
        prepare, live = doc.split("## 4.")
        collect, offline = live.split("## 5.")
        self.commands(prepare)
        self.wire.assert_not_called()

        def response():
            # The mock resolves both corrections but makes mistakes on direct requests.
            request = json.loads(self.wire.return_value.request.call_args.args[2])
            prompt = request["messages"][-1]["content"]
            decision = (
                dict(action="temp_c", target="D-181")
                if "D-181" in prompt
                else dict(action="led", target="bay 12")
            )
            return completion(
                dict(message=dict(content=json.dumps(decision)), finish_reason="stop")
            )

        self.wire.return_value.getresponse.side_effect = response
        self.commands(collect)
        self.wire.assert_called()
        self.wire.reset_mock()
        shutil.copytree("runs/edge-study", "analysis/runs/edge-study")
        os.chdir("analysis")
        self.commands(offline)
        self.wire.assert_not_called()
        results = json.loads(Path("runs/edge-study/results.json").read_text())
        group = results["workloads"]["technician-extract"]
        self.assertEqual(group["edge_ranking"], ["hybrid-edge-unit"])
        self.assertTrue(Path("runs/edge-study/hybrid.html").is_file())
        self.assertTrue(Path("runs/edge-study/history.csv").is_file())
        data = json.loads(Path("runs/site-simulation/simulation.json").read_text())
        self.assertEqual(data["trials"], 54)
        self.assertFalse(data["deployment_target"])

    def test_adversarial_pilot(self):
        self.commands((ROOT / "docs/datasets.md").read_text())
        frozen = Path("private/pairs/frozen")
        manifest = json.loads((frozen / "manifest.json").read_bytes())
        self.assertEqual(manifest["splits"], {"main": 400, "holdout": 100})
        self.assertEqual(len(manifest["index"]), 500)
        self.assertEqual(len(Path("runs/pairs/trials.jsonl").read_text().splitlines()), 400)
        self.wire.assert_not_called()
