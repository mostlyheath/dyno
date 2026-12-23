"""Source distribution checks, separate from the installed offline self-test."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReleaseTest(unittest.TestCase):
    def test_offline_profile_example(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        command = next(line for line in readme.splitlines() if " -m dyno plan " in line)
        result = subprocess.run(
            [sys.executable, "-S", *command.split()[1:]],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        for phrase in ("2 selected", "iq9-geniex", "iq9-llama", "placement unverified", "Missing"):
            self.assertIn(phrase, result.stdout)
        self.assertNotIn("127.0.0.1", result.stdout)

    def test_documented_custom_case(self):
        doc = (ROOT / "docs/creating-evals.md").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as d:
            fixture = Path(d) / "private/fan.json"
            fixture.parent.mkdir()
            fixture.write_text(doc.split("```json\n")[1].split("```")[0], encoding="utf-8")
            command = next(line for line in doc.splitlines() if " --rules " in line)
            subprocess.run(
                [sys.executable, "-S", str(ROOT / "run.py"), *command.split()[3:]],
                cwd=d,
                check=True,
                capture_output=True,
            )
            trial = json.loads((Path(d) / "runs/fan-rules/trials.jsonl").read_text())
            self.assertEqual((trial["status"], trial["answer"]), ("pass", "2280"))
            self.assertEqual(trial["evidence"], ["resolve", "fan_rpm"])

    def test_relative_documentation_links(self):
        for path in [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md"), *ROOT.glob("examples/*.md")]:
            for link in re.findall(r"\]\(([^)]+)\)", path.read_text(encoding="utf-8")):
                if "://" not in link and not link.startswith("#"):
                    self.assertTrue((path.parent / link.split("#")[0]).exists(), (path, link))

    def test_example_configs(self):
        from dyno.cli import arguments
        from dyno.runner import resolve

        for path in ROOT.glob("examples/*.example.json"):
            args = arguments(
                ["run", "--config", str(path), "--workload", "extract", "--out", "unused"]
            )
            opts, _, _ = resolve(args)
            self.assertEqual(opts["target"], "local-test")
            self.assertTrue(opts["url"].startswith("http://127.0.0.1:"))

    def test_source_launcher_offline(self):
        with tempfile.TemporaryDirectory() as d:

            def launch(*args):
                return subprocess.run(
                    [sys.executable, "-S", str(ROOT / "run.py"), *args],
                    cwd=d,
                    capture_output=True,
                    check=True,
                    text=True,
                ).stdout

            self.assertEqual(launch("--version").strip(), "dyno 0.1.0")
            for mode in ("json", "native"):
                launch("demo", "--mode", mode, "--out", mode)
                output = launch("compare", mode + "/reference", mode + "/regression")
                self.assertIn("8 losses, 0 gains, 40 shared successes", output)
                self.assertEqual(
                    launch("failures", mode + "/regression").count("missing_evidence"), 8
                )
            launch(
                "run",
                "--workload",
                "extract",
                "--rules",
                "--split",
                "holdout",
                "--cases",
                "field-check.json",
                "--out",
                "offline",
            )
            summary = json.loads((Path(d) / "offline" / "summary.json").read_text())
            self.assertEqual(summary["coverage"]["scored"], 16)
