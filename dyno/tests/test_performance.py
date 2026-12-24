import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dyno import runner
from dyno.cli import arguments
from dyno.results import load_run
from dyno.tests.test_transport import stream


class PerformanceTest(unittest.TestCase):
    def opts(self, folder, *args):
        return runner.resolve(
            arguments(
                [
                    "bench",
                    "--out",
                    str(folder),
                    "--url",
                    "http://localhost/v1",
                    "--model",
                    "test",
                    "--target",
                    "board",
                    *args,
                ]
            )
        )

    @patch("http.client.HTTPConnection")
    def test_loaded(self, http):
        http.return_value.getresponse.side_effect = lambda: stream(
            dict(prompt_tokens=999, completion_tokens=4)
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bench"
            result = runner.execute(
                *self.opts(
                    path,
                    "--prompt-size",
                    "long",
                    "--concurrency",
                    "3",
                    "--repeat",
                    "6",
                    "--expected-prompt-tokens",
                    "1000",
                    "--disable-thinking",
                    "--cache-policy",
                    "disabled",
                )
            )
            m, rows = load_run(path)
            self.assertEqual([r["repeat"] for r in rows], list(range(1, 7)))
            self.assertEqual(m["inference"]["concurrency"], 3)
            self.assertFalse(m["inference"]["chat_template_kwargs"]["enable_thinking"])
            self.assertIn("Station 255", m["evaluation"]["prompt"])
            self.assertEqual(result["prompt_tokens"]["p50"], 999)
            self.assertEqual(result["cache_policy"], "disabled")
            self.assertGreater(result["streams_per_s"], 0)
            self.assertEqual(result["token_check_errors"], 6)

    @patch("http.client.HTTPConnection")
    def test_cold(self, http):
        http.return_value.getresponse.side_effect = lambda: stream()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bench"
            result = runner.execute(*self.opts(path, "--cold"))
            m, rows = load_run(path)
            self.assertEqual(result["streams"], 1)
            self.assertEqual(m["warmups"], [])
            self.assertEqual(rows[0]["decode_unavailable"], "missing_usage")
            self.assertEqual(result["start_state"], "cold-declared")
            with self.assertRaises(ValueError):
                self.opts(path, "--cold", "--repeat", "2")
