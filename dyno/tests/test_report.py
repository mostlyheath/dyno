import argparse
import base64
import io
import json
import os
import re
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno import runner
from dyno.cli import main
from dyno.report import render
from dyno.tests.test_transport import stream


class ReportTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "view.html"

    def read(self, path):
        html = path.read_text(encoding="utf-8")
        block = html.split('<script type="application/json" id="data">')[1].split("</script>")[0]
        return json.loads(block)

    def rules(self):
        path = self.root / "rules"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(
                main(["run", "--rules", "--workload", "extract", "--out", str(path)]), 0
            )
        return path

    def test_rules_and_output_is_private(self):
        path = self.rules()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["report", str(path), "--out", str(self.out)]), 0)
        data = self.read(self.out)
        self.assertEqual(data["info"]["kind"], "rules")
        self.assertEqual(len(data["rows"]), 6)
        self.assertNotIn("client", data["info"])
        self.assertNotIn("world", data["info"])
        if os.name == "posix":
            self.assertEqual(self.out.stat().st_mode & 0o077, 0)
        with self.assertRaises(FileExistsError):
            render(path, self.out)

    def test_report_embeds_plex_fonts_and_license(self):
        render(self.rules(), self.out)
        html = self.out.read_text(encoding="utf-8")
        self.assertIn("font-src data:", html)
        self.assertIn("SIL OPEN FONT LICENSE Version 1.1", html)
        fonts = re.findall(r'url\("data:font/woff2;base64,([^"]+)"\)', html)
        self.assertEqual(len(set(fonts)), 4)
        for font in fonts:
            self.assertTrue(base64.b64decode(font, validate=True).startswith(b"wOF2"))

    def test_untrusted_output_cannot_close_data_block(self):
        path = self.rules()
        ledger = path / "trials.jsonl"
        rows = [json.loads(line) for line in ledger.read_text().splitlines()]
        value = "</script><script>alert(1)</script>"
        rows[0]["answer"] = value
        ledger.write_text("".join(json.dumps(row) + "\n" for row in rows))
        render(path, self.out)
        self.assertNotIn(value, self.out.read_text(encoding="utf-8"))
        self.assertIn(value, [r["answer"] for r in self.read(self.out)["rows"]])

    def test_demo_pairs_and_rejects_missing_rows(self):
        path = self.root / "demo"
        with redirect_stdout(io.StringIO()):
            runner.demo(argparse.Namespace(out=path, mode="native"))
        rows = self.read(path / "report.html")["rows"]
        self.assertEqual(len(rows), 48)
        self.assertEqual(sum(r["status"] == "fail" for r in rows), 8)
        self.assertTrue(
            all(
                r["previous"]["status"] == "pass"
                and r["previous"]["id"] == r["id"]
                and r["previous"]["repeat"] == r["repeat"]
                for r in rows
            )
        )
        (path / "reference" / "trials.jsonl").write_text("")
        with self.assertRaisesRegex(ValueError, "missing"):
            render(path / "regression", self.out, path / "reference")
        self.assertFalse(self.out.exists())

    @patch("http.client.HTTPConnection")
    def test_bench_report(self, wire):
        wire.return_value.getresponse.side_effect = lambda: stream()
        folder = self.root / "bench"
        opts = argparse.Namespace(
            command="bench",
            url="http://host.invalid/v1",
            target="local",
            model="test",
            repeat=1,
            out=str(folder),
        )
        runner.execute(*runner.resolve(opts))
        render(folder, self.out)
        info = self.read(self.out)["info"]
        self.assertEqual(info["workload"], "bench")
        self.assertEqual(info["prompts"]["stream"], runner.BENCH)
