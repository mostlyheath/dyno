import argparse
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno import runner as run
from dyno.backends.scripted import Scripted, reply
from dyno.results import compare, load_run
from dyno.telemetry.memory import RSS
from dyno.tests.test_transport import Response, completion, probe_reply, stream


class RunTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "out"

    def options(self, **values):
        args = dict(
            command="run",
            url="http://host.invalid/v1",
            target="target",
            model="test",
            out=str(self.path),
        )
        args.update(values)
        return run.resolve(argparse.Namespace(**args))

    def demo(self, mode="native"):
        with redirect_stdout(io.StringIO()):
            run.demo(argparse.Namespace(mode=mode, out=str(self.path)))
        return self.path / "reference", self.path / "regression"

    def test_demo_and_non_overwrite(self):
        left, right = self.demo("json")
        m, rows = load_run(right)
        self.assertEqual(m["kind"], "synthetic")
        self.assertTrue(m["complete"])
        self.assertEqual(m["order"], [dict(id=r["id"], repeat=r["repeat"]) for r in rows])
        self.assertEqual(len(rows), 48)
        losses = [r for r in rows if r["status"] == "fail"]
        self.assertEqual(len(losses), 8)
        self.assertTrue(all(r["missing_evidence"] and r["group"] == "chain" for r in losses))
        self.assertIn(
            "8 losses, 0 gains, 40 shared successes", (self.path / "report.md").read_text()
        )
        summary = json.loads((right / "summary.json").read_text())
        self.assertEqual(summary["consistency"]["count"], 20)
        self.assertEqual(summary["groups"]["chain"]["strict"]["value"], 0)
        self.assertIsNone(summary["groups"]["restraint"]["first_call_s"]["p50"])
        self.assertIsNone(summary["rss"]["peak"])
        self.assertIsNone(summary["joules_per_success"])
        self.assertIn("8 gains", compare(right, left)[1])
        self.assertEqual(right.stat().st_mode & 0o077, 0)
        with self.assertRaises(FileExistsError):
            self.demo()

    def test_refuse_incomparable_runs(self):
        left, right = self.demo()
        manifest, rows = load_run(right)
        for key, value in [
            ("complete", False),
            ("kind", "live"),
            ("workload", "bench"),
            ("evaluation", dict(manifest["evaluation"], budget_ms=500)),
            ("evaluation", dict(manifest["evaluation"], grader="other")),
            ("evaluation", dict(manifest["evaluation"], suite="v2")),
            ("inference", dict(manifest["inference"], temperature=1)),
            ("inference", dict(manifest["inference"], protocol="json")),
            ("provenance", dict(manifest["provenance"], policy_hash="changed")),
            ("provenance", dict(manifest["provenance"], tool_schema_hash="changed")),
        ]:
            run.write(right / "manifest.json", {**manifest, key: value})
            ok, report = compare(left, right)
            self.assertFalse(ok)
            self.assertIn("Side by side", report)
        run.write(right / "manifest.json", manifest)
        for invalid in (
            rows[:-1],
            rows + rows[:1],
            [dict(rows[0], status="infra_error")] + rows[1:],
        ):
            (right / "trials.jsonl").write_text("".join(json.dumps(r) + "\n" for r in invalid))
            self.assertFalse(compare(left, right)[0])

    def test_fingerprint_and_config(self):
        config = self.root / "config.json"
        config.write_text(
            json.dumps(
                dict(
                    model=dict(alias="original", quantization="Q4"),
                    inference=dict(protocol="json", temperature=0.5),
                    evaluation=dict(repeats=3, budget_ms=100),
                    runtime=dict(backend="mock"),
                )
            )
        )
        opts, meta, _ = self.options(config=str(config), repeat=1, temperature=0)
        self.assertEqual(opts["model"], "test")
        self.assertEqual(opts["mode"], "json")
        self.assertEqual(opts["temperature"], 0)
        self.assertEqual(opts["repeat"], 1)
        self.assertEqual(meta["model"]["quantization"], "Q4")
        a = run.manifest(opts, meta, None, [], False, False)
        b = run.manifest(opts, meta, None, [], False, False)
        self.assertNotEqual(a["run_id"], b["run_id"])
        self.assertEqual(a["fingerprint"], b["fingerprint"])
        opts["target"] = "other"
        self.assertNotEqual(
            a["fingerprint"], run.manifest(opts, meta, None, [], False, False)["fingerprint"]
        )

    @patch("http.client.HTTPConnection")
    def test_live_workflow_with_mock(self, connection):
        def respond():
            self.assertTrue((self.path / "manifest.json").exists())
            payload = json.loads(connection.return_value.request.call_args.args[2])
            if payload["tools"][0]["function"]["name"] == "read_slot":
                return probe_reply(payload)
            return completion(Scripted().generate(payload["messages"], payload["tools"], {}))

        connection.return_value.getresponse.side_effect = respond
        result = run.execute(*self.options(budget_ms=10000))
        self.assertEqual(result["within_budget"]["count"], 6)
        m, rows = load_run(self.path)
        self.assertEqual(len(rows), 6)
        self.assertEqual(len(m["warmups"]), 1)
        self.assertEqual(m["capabilities"]["native"]["status"], "supported")
        self.assertEqual(m["observed"]["served_models"], ["served"])
        for path in self.path.iterdir():
            self.assertNotIn("host.invalid", path.read_text())

    @patch("http.client.HTTPConnection")
    def test_declared_unsupported(self, connection):
        config = self.root / "config.json"
        config.write_text('{"capabilities":{"native":"unsupported"}}')
        result = run.execute(*self.options(config=str(config)))
        self.assertEqual(result["coverage"]["unsupported"], 6)
        connection.assert_not_called()
        m, rows = load_run(self.path)
        self.assertEqual(m["capabilities"]["native"]["status"], "unknown")
        self.assertTrue(all(not r["attempted"] for r in rows))

    @patch("http.client.HTTPConnection")
    def test_redaction_in_artifacts(self, connection):
        key = "secret-mock-value"

        def respond():
            msg = reply("native", f"Bearer {key} http://host.invalid/v1", 1)
            msg["message"]["reasoning_content"] = "never record this"
            return completion(msg)

        connection.return_value.getresponse.side_effect = respond
        with patch.dict(os.environ, {"TEST_KEY": key}):
            result = run.execute(*self.options(key_env="TEST_KEY"))
        self.assertEqual(result["coverage"]["failed"], 6)
        self.assertEqual(
            connection.return_value.request.call_args.args[3]["Authorization"], "Bearer " + key
        )
        for path in self.path.iterdir():
            for private in [key, "host.invalid", "never record this", "Authorization"]:
                self.assertNotIn(private, path.read_text())

    @patch("http.client.HTTPConnection")
    def test_unsupported(self, connection):
        connection.return_value.getresponse.return_value = Response(
            {"error": "tools not supported"}, 400
        )
        result = run.execute(*self.options())
        self.assertEqual(result["coverage"]["unsupported"], 6)
        self.assertEqual(result["coverage"]["attempted"], 0)
        self.assertIsNone(result["strict"]["value"])
        self.assertIsNone(result["consistency"]["value"])
        self.assertEqual(connection.return_value.request.call_count, 1)

    @patch("http.client.HTTPConnection")
    def test_transport_failure(self, connection):
        connection.return_value.getresponse.side_effect = ConnectionError("hidden details")
        result = run.execute(*self.options())
        self.assertEqual(result["coverage"]["infra_error"], 6)
        self.assertIsNone(result["strict"]["value"])
        self.assertEqual(result["attempted_success"]["value"], 0)
        self.assertFalse(compare(self.path, self.path)[0])

    @patch("http.client.HTTPConnection")
    def test_bench(self, connection):
        connection.return_value.getresponse.side_effect = lambda: stream()
        summary = run.execute(*self.options(command="bench"))
        self.assertEqual(summary["streams"], 10)
        self.assertNotIn("strict", summary)
        self.assertEqual(connection.return_value.request.call_count, 11)
        payload = json.loads(connection.return_value.request.call_args.args[2])
        self.assertEqual(payload["max_tokens"], 128)
        self.assertEqual(payload["messages"][0]["content"], run.BENCH)
        self.assertFalse(compare(self.path, self.path)[0])

    def test_interrupt_preserves_ledger(self):
        backend = Scripted()
        opts = dict(
            run.DEFAULTS, command="demo", out=self.path, model="test", target="local", warmups=0
        )
        opts["order_seed"] = 0
        opts["cases"] = self.root / "cases.json"
        opts["cases"].write_text(json.dumps([run.lab.load_cases(run.DEFAULTS["cases"])[0]]))
        call = reply("native", ("read_metric", dict(board="D-959", metric="temp_c")), 1)
        with patch.object(backend, "generate", side_effect=[call, KeyboardInterrupt]):
            with self.assertRaises(KeyboardInterrupt):
                run.execute(opts, run.METADATA, backend)
        m, rows = load_run(self.path)
        self.assertFalse(m["complete"])
        self.assertEqual(rows[0]["status"], "incomplete")
        self.assertEqual(rows[0]["turns"][0]["observation"], {"temp_c": 65})
        self.assertFalse((self.path / "summary.json").exists())

    def test_rss(self):
        with patch("dyno.telemetry.memory.rss_bytes", return_value=1024):
            sampler = RSS(os.getpid())
            sampler.start()
            self.assertEqual(sampler.stop()["peak"], 1024)
        with patch("dyno.telemetry.memory.rss_bytes", side_effect=OSError):
            sampler = RSS(os.getpid())
            sampler.start()
            result = sampler.stop()
            self.assertIsNone(result["peak"])
            self.assertTrue(result["reason"])
