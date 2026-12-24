"""End-to-end profile selection, mocked transports and offline evidence."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno.backends.scripted import reply
from dyno.cli import main
from dyno.report import render
from dyno.results import compare, load_run
from dyno.tests.test_transport import Response, completion, probe_reply, stream


class ProfileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "profiles"
        self.folder.mkdir()
        self.filters = ["--model", "small", "--target", "evk"]
        mock = patch("http.client.HTTPConnection")
        self.http = mock.start()
        self.addCleanup(mock.stop)
        self.conn = self.http.return_value

    def profile(self, name, server="alpha", compute="npu", **overrides):
        config = dict(
            url=f"http://{name}.invalid/v1",
            model=dict(name="small", alias="served", artifact_sha256="a" * 64, quantization="Q4"),
            device=dict(target="evk"),
            runtime=dict(
                server=server, engine="test", versions={"engine": "1.2"}, requested_compute=compute
            ),
        )
        config.update(overrides)
        (self.folder / (name + ".json")).write_text(json.dumps(config))

    def cli(self, command, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        if command == "plan":
            args = ("--json", *args)
        with redirect_stdout(out), redirect_stderr(err):
            rc = main([command, "--profiles", str(self.folder), *map(str, args)])
        self.assertEqual(rc, code, (out.getvalue(), err.getvalue()))
        self.stderr = err.getvalue()
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_plan_needs_no_credentials_and_keeps_filters_off_wire(self):
        self.profile("one", key_env="DYNO_TEST_PRIVATE")
        self.profile("two", "beta")
        self.profile("three", "beta", compute="cpu")
        with patch.dict(os.environ, {}, clear=True):
            plan = self.cli(
                "plan",
                *self.filters,
                "--runtime",
                "beta,alpha,missing",
                "--compute",
                "npu",
                "--seed",
                7,
            )
        self.assertEqual([p["profile_id"] for p in plan["selected"]], ["one", "two"])
        first, second = plan["selected"]
        self.assertEqual(first["request_fields"], second["request_fields"])
        self.assertEqual(
            first["request_fields"], dict(model="served", seed=7, max_tokens=256, temperature=0)
        )
        self.assertEqual(first["artifact"]["artifact_sha256"], "a" * 64)
        self.assertIn("observed_compute", first["missing"])
        self.assertIn("compute does not match", str(plan["skipped"]))
        self.assertIn("missing", str(plan["skipped"]))
        self.assertNotIn("DYNO_TEST_PRIVATE", str(plan))
        self.assertNotIn(".invalid", str(plan))
        self.http.assert_not_called()

    def test_deployment_declarations(self):
        self.profile("edge", environment="edge", deployment_target=True)
        self.profile("lab", environment="development")
        self.profile("legacy")
        self.profile("test", environment="edge")
        self.profile("conflict", environment="development", deployment_target=True)
        self.profile("missing", deployment_target=True)
        self.profile("string", environment="edge", deployment_target="false")
        self.profile("invalid", environment="other")
        plan = self.cli("plan", *self.filters)
        self.assertEqual(
            {p["profile_id"]: p["deployment_target"] for p in plan["selected"]},
            {"edge": True, "lab": False, "legacy": False, "test": False},
        )
        self.assertEqual(len(plan["skipped"]), 4)
        self.http.assert_not_called()

    def test_ambiguous_and_contradictory_profiles(self):
        self.profile("one")
        self.profile("two")
        out = self.root / "out"
        for flags in (
            self.filters,
            [*self.filters, "--runtime", "alpha,beta"],
            ["--profile", "one", "--target", "other"],
            ["--profile", "../one"],
            ["--profile", "one", "--url", "http://else.invalid"],
            ["--profile", "one", "--config", "other"],
            ["--profile", "one", "--model", "served"],
            ["--profile", "one", "--rules", "--workload", "extract"],
        ):
            self.cli("run", *flags, "--out", out, code=2)
        self.http.assert_not_called()
        self.assertFalse(out.exists())

    def test_artifact_differences_and_invalid_files(self):
        self.profile("one")
        self.profile(
            "two",
            "beta",
            model=dict(name="small", alias="other", artifact_sha256="b" * 64, quantization="Q8"),
        )
        self.profile("bad", model=dict(alias="small", artifact_sha256="broken"))
        (self.folder / "duplicate.json").write_text('{"url":"one","url":"two"}')
        plan = self.cli("plan", *self.filters)
        self.assertEqual(len(plan["selected"]), 2)
        self.assertEqual(len(plan["skipped"]), 2)
        self.assertIn("artifact_sha256", str(plan["warnings"]))
        self.assertIn("quantization", str(plan["warnings"]))
        self.http.assert_not_called()

    def test_preflight_workloads(self):
        self.profile("choice", runtime=dict(server="typed", interface="systemone"))
        flags = ["--profile", "choice"]
        self.cli("doctor", *flags, code=2)
        for command in ("run", "bench"):
            self.cli(command, *flags, "--out", self.root / command, code=2)
        plan = self.cli("plan", *flags, code=1)
        self.assertIn("classify or extract", plan["skipped"][0]["reason"])
        plan = self.cli("plan", *flags, "--workload", "extract", "--hybrid")
        self.assertEqual(plan["selected"][0]["request_fields"], {"model": "served"})
        self.profile("chat", capabilities=dict(native="unsupported", streaming="unsupported"))
        self.cli("plan", "--profile", "chat", code=1)
        self.cli("plan", "--profile", "chat", "--mode", "json")
        self.cli("plan", "--profile", "chat", "--workload", "bench", code=1)
        self.cli("bench", "--profile", "chat", "--out", self.root / "bench", code=2)
        self.profile("bad", runtime=dict(server="other", interface="typo"))
        self.cli("run", "--profile", "bad", "--out", self.root / "bad", code=2)
        self.http.assert_not_called()

    def test_same_task_two_endpoints_and_placement(self):
        self.profile("one", compute="cpu")
        self.profile("two", "beta")
        self.conn.getresponse.side_effect = lambda: completion(
            reply("native", '{"action":"temp_c"}', 1)
        )
        paths = [self.root / "a", self.root / "b"]
        requests = []
        for server, profile, path in zip(("alpha", "beta"), ("one", "two"), paths):
            self.conn.reset_mock()
            result = self.cli(
                "run",
                *self.filters,
                "--runtime",
                server,
                "--workload",
                "classify",
                "--seed",
                19,
                "--experiment-id",
                "pair",
                "--out",
                path,
            )
            self.assertEqual(result["scored"], 6)
            self.assertEqual(self.http.call_args.args[0], f"{profile}.invalid")
            requests.append([c.args[2] for c in self.conn.request.call_args_list])
            manifest, _ = load_run(path)
            summary = json.loads((path / "summary.json").read_text())
            for record in (summary, manifest):
                self.assertEqual(record["experiment_id"], "pair")
                self.assertEqual(record["profile_id"], profile)
            self.assertIsNone(manifest["runtime"]["observed_compute"])
            self.assertEqual(manifest["observed"]["unexpected_models"], [])
        self.assertEqual(len(requests[0]), 7)
        self.assertEqual(*requests)
        payload = json.loads(requests[0][0])
        self.assertEqual(set(payload), {"messages", "model", "seed", "temperature", "max_tokens"})
        self.assertEqual(payload["seed"], 19)
        self.assertEqual(payload["model"], "served")
        a, b = (load_run(p)[0] for p in paths)
        self.assertNotEqual(a["run_id"], b["run_id"])
        self.assertNotEqual(a["fingerprint"], b["fingerprint"])
        ok, markdown = compare(*paths)
        self.assertTrue(ok, markdown)
        page = self.root / "pair.html"
        render(paths[1], page, paths[0])
        for report in (markdown, page.read_text()):
            self.assertIn("requested npu", report)
            self.assertIn("requested cpu", report)
            self.assertIn("placement unverified", report)
            self.assertNotIn(".invalid", report)
        # The experiment label cannot waive the pairing contract.
        self.cli(
            "run",
            "--profile",
            "two",
            "--experiment-id",
            "pair",
            "--workload",
            "extract",
            "--out",
            self.root / "extract",
        )
        self.assertFalse(compare(paths[0], self.root / "extract")[0])

    def test_same_profile_grouping_and_returned_model(self):
        self.profile("one", model="requested")
        self.conn.getresponse.side_effect = lambda: probe_reply(
            json.loads(self.conn.request.call_args.args[2])
        )
        result = self.cli("doctor", "--profile", "one")
        self.assertEqual(result["observed"]["unexpected_models"], ["served"])

        def events():
            raw = stream({"completion_tokens": 5}).read()
            return Response(raw.replace(b'{"choices": []', b'{"model":"different","choices": []'))

        self.conn.getresponse.side_effect = events
        records = []
        for name in ("first", "second"):
            path = self.root / name
            self.cli(
                "bench", "--profile", "one", "--experiment-id", name, "--repeat", 1, "--out", path
            )
            self.assertIn("Review returned", self.stderr)
            record, _ = load_run(path)
            records.append(record)
            self.assertEqual(record["observed"]["unexpected_models"], ["different"])
            self.assertEqual(record["inference"]["max_tokens"], 128)
            render(path, path / "report.html")
            self.assertIn("review returned model IDs", (path / "report.html").read_text())
        self.assertEqual(records[0]["fingerprint"], records[1]["fingerprint"])
        self.assertNotEqual(records[0]["run_id"], records[1]["run_id"])

    def test_supplied_placement_evidence(self):
        runtime = dict(
            server="alpha", observed_compute="cpu", requested_compute="npu", fallback=True
        )
        self.profile("one", runtime=runtime)
        plan = self.cli("plan", "--profile", "one")
        self.assertEqual(plan["selected"][0]["runtime"]["evidence_source"], "operator")
        runtime.update(evidence_source="device_trace")
        self.profile("one", runtime=runtime)
        self.cli("plan", "--profile", "one", code=1)
        runtime.update(evidence_scope="decode only")
        self.profile("one", runtime=runtime)
        plan = self.cli("plan", "--profile", "one")
        for key, value in runtime.items():
            self.assertEqual(plan["selected"][0]["runtime"][key], value)
        self.assertIn("unverified", plan["placement"])
