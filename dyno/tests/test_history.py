"""Round trips through the CLI, real run files and mocked services."""

import csv
import io
import json
import os
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno.backends.scripted import reply
from dyno.cli import main
from dyno.history import FIELDS, LEGACY_FIELDS, cell
from dyno.tests.test_transport import completion, stream


class HistoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.runs = self.root / "runs"
        self.csv = self.runs / "history.csv"

    def cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main(list(map(str, args)))
        self.assertEqual(status, code, (out.getvalue(), err.getvalue()))
        self.stdout, self.stderr = out.getvalue(), err.getvalue()

    def export(self, code=0, folder=None):
        self.cli("export", folder or self.runs, "--out", self.csv, code=code)
        if code != 2:
            with self.csv.open(encoding="utf-8", newline="") as file:
                reader = csv.DictReader(file)
                self.assertEqual(reader.fieldnames, FIELDS)
                return list(reader)

    def rules(self):
        path = self.runs / "rules"
        self.cli(
            "run",
            "--rules",
            "--workload",
            "extract",
            "--split",
            "main",
            "--budget-ms",
            100000,
            "--out",
            path,
        )
        return path

    def test_demo_and_rules_stable_history(self):
        self.cli("demo", "--out", self.runs / "demo")
        path = self.rules()
        self.csv.write_text(",".join(LEGACY_FIELDS) + "\n")
        rows = self.export()
        self.assertEqual(len(LEGACY_FIELDS), 39)
        self.assertEqual(len(FIELDS), 48)
        self.assertTrue(all(r["deployment_target"] == "false" for r in rows))
        self.csv.write_text(",".join(FIELDS[:46]) + "\n")
        self.assertEqual(self.export(), rows)
        self.assertTrue(all(r["instructions_scored"] == "" for r in rows))
        self.assertEqual([r["kind"] for r in rows], ["synthetic", "synthetic", "rules"])
        self.assertEqual([r["passed"] for r in rows], ["48", "40", "16"])
        self.assertEqual([r["scored"] for r in rows], ["48", "48", "18"])
        self.assertEqual([r["on_time_passes"] for r in rows], ["", "", "16"])
        for row in rows:
            self.assertEqual(row["target"], "local")
            self.assertEqual(row["streams"], "")
            self.assertAlmostEqual(
                float(row["strict_rate"]), int(row["passed"]) / int(row["scored"])
            )
        latency = json.loads((path / "summary.json").read_text())["attempt_s"]
        for key in ("p50", "p95"):
            self.assertEqual(float(rows[-1][f"task_{key}_ms"]), latency[key] * 1000)
        if os.name == "posix":
            self.assertEqual(self.csv.stat().st_mode & 0o077, 0)
        original = self.csv.read_bytes()
        shutil.copytree(path, self.runs / "duplicate")
        self.export()
        self.assertIn("1 duplicates", self.stdout)
        self.assertEqual(original, self.csv.read_bytes())
        self.assertEqual(self.export(folder=path), [rows[-1]])

    @patch("http.client.HTTPConnection")
    def test_profile_experiment_and_stream_samples(self, http):
        profiles = self.root / "profiles"
        profiles.mkdir()
        for name in ("alpha", "beta"):
            config = dict(
                url="http://private.invalid/v1",
                model=dict(name='model, "small"', alias="private-alias", artifact_sha256="a" * 64),
                target="iq9",
                runtime=dict(server=name, engine="engine", requested_compute="npu"),
            )
            (profiles / (name + ".json")).write_text(json.dumps(config))
            flags = [
                "--profiles",
                profiles,
                "--profile",
                name,
                "--experiment-id",
                "test",
                "--warmups",
                0,
            ]
            http.return_value.getresponse.side_effect = lambda: completion(
                reply("native", "private output", 1)
            )
            self.cli("run", *flags, "--workload", "classify", "--out", self.runs / name / "quality")
            http.return_value.getresponse.side_effect = [
                stream(),
                stream({"completion_tokens": 5}) if name == "alpha" else stream(),
                TimeoutError(),
            ]
            self.cli("bench", *flags, "--repeat", 3, "--out", self.runs / name / "speed", code=1)
        rows = self.export()
        self.assertEqual(len({r["run_id"] for r in rows}), 4)
        for row in rows:
            self.assertEqual(row["model"], 'model, "small"')
            self.assertEqual(row["profile_id"], row["server"])
            self.assertEqual(row["experiment_id"], "test")
            self.assertEqual(row["target"], "iq9")
            self.assertEqual(row["requested_compute"], "npu")
            self.assertEqual(row["observed_compute"], "")
            if row["workload"] == "classify":
                self.assertEqual(float(row["strict_rate"]), 0)
                self.assertEqual(row["scored"], "6")
                self.assertEqual(row["first_visible_n"], "")
                continue
            self.assertEqual(row["strict_rate"], "")
            self.assertEqual(row["attempted"], "")
            self.assertEqual(row["task_p50_ms"], "")
            self.assertEqual(row["streams"], "3")
            self.assertEqual(row["stream_errors"], "1")
            self.assertEqual(row["first_visible_n"], "2")
            result = json.loads((self.runs / row["profile_id"] / "speed/summary.json").read_text())
            self.assertEqual(
                float(row["first_visible_p50_ms"]), result["first_visible_s"]["p50"] * 1000
            )
            if row["server"] == "alpha":
                self.assertEqual(row["decode_n"], "1")
                self.assertEqual(
                    float(row["decode_p50_tokens_s"]), result["decode_tokens_s"]["p50"]
                )
            else:
                self.assertEqual(row["decode_n"], "0")
                self.assertEqual(row["decode_p50_tokens_s"], "")
        for hidden in ("private.invalid", "private output", "Write the integers", "private-alias"):
            self.assertNotIn(hidden, self.csv.read_text())

    @patch("http.client.HTTPConnection")
    def test_empty_denominators_and_formula_prefixes(self, http):
        flags = [
            "--url",
            "http://private.invalid/v1",
            "--model",
            " =1+1",
            "--target",
            "private-host",
        ]
        http.return_value.getresponse.side_effect = TimeoutError()
        self.cli("run", *flags, "--out", self.runs / "outage", code=1)
        config = self.root / "unsupported.json"
        config.write_text('{"capabilities":{"native":"unsupported"}}')
        self.cli("run", *flags, "--config", config, "--out", self.runs / "unsupported", code=1)
        outage, unsupported = self.export()
        self.assertEqual(outage["infra_error"], "6")
        self.assertEqual(outage["attempted"], "6")
        self.assertTrue(outage["task_p50_ms"])
        self.assertEqual(unsupported["unsupported"], "6")
        self.assertEqual(unsupported["attempted"], "0")
        self.assertEqual(unsupported["task_p50_ms"], "")
        for row in (outage, unsupported):
            self.assertEqual(row["model"], "' =1+1")
            self.assertEqual(row["scored"], "0")
            self.assertEqual(row["strict_rate"], "")
            self.assertTrue(row["target"].startswith("device-"))
        self.assertEqual(outage["target"], unsupported["target"])
        self.assertNotIn("private-host", self.csv.read_text())
        for raw in ("=cmd", "+1", "  -2", "@foo", "\tformula", "\nunsafe", "\runsafe", "\ufeff=1"):
            self.assertEqual(cell(raw), "'" + raw)
        for secret in ("Bearer private-key", "https://private.invalid/v1"):
            self.assertEqual(cell(secret), "[redacted]")

    def test_skips_invalid_runs_and_handles_older_v1(self):
        path = self.rules()
        for file in ("manifest.json", "summary.json"):
            obj = json.loads((path / file).read_text())
            del obj["experiment_id"], obj["profile_id"]
            if file == "summary.json":
                del obj["workload"]
            (path / file).write_text(json.dumps(obj))
        for key in ("incomplete", "wrong-id", "wrong-count", "wrong-trials", "invalid-json"):
            bad = shutil.copytree(path, self.runs / key)
            manifest = json.loads((bad / "manifest.json").read_text())
            summary = json.loads((bad / "summary.json").read_text())
            manifest["run_id"] = summary["run_id"] = key
            if key == "incomplete":
                manifest["complete"] = False
            if key == "wrong-id":
                summary["run_id"] = "other"
            if key == "wrong-count":
                summary["coverage"]["passed"] = 0
            if key == "wrong-trials":
                ledger = bad / "trials.jsonl"
                lines = ledger.read_text().splitlines()
                lines[1] = lines[0]
                ledger.write_text("\n".join(lines))
            (bad / "manifest.json").write_text(json.dumps(manifest))
            (bad / "summary.json").write_text("{" if key == "invalid-json" else json.dumps(summary))
        rows = self.export(code=1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["experiment_id"], "")
        self.assertEqual(rows[0]["profile_id"], "")
        self.assertEqual(self.stderr.count("Skipped"), 5)
        self.assertIn("incomplete run", self.stderr)
        self.assertIn("run IDs differ", self.stderr)
        self.assertIn("disagrees with trials", self.stderr)
        self.assertIn("duplicate trial key", self.stderr)

    def test_conflicting_copies_and_invalid_export_preserve_previous_file(self):
        path = self.rules()
        self.export()
        original = self.csv.read_bytes()
        other = shutil.copytree(path, self.runs / "other")
        ledger = other / "trials.jsonl"
        lines = ledger.read_text().splitlines()
        lines[0] = json.dumps(dict(json.loads(lines[0]), answer="different"))
        ledger.write_text("\n".join(lines))
        self.export(code=2)
        self.assertIn("conflicting copies", self.stderr)
        self.assertEqual(self.csv.read_bytes(), original)
        empty = self.root / "empty"
        empty.mkdir()
        self.export(code=2, folder=empty)
        self.assertEqual(self.csv.read_bytes(), original)
        self.csv.write_text("a,b,c\n")
        self.export(code=2, folder=path)
        self.assertEqual(self.csv.read_text(), "a,b,c\n")
