import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from zipfile import ZipFile

from dyno.cli import main


class ToolTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rules = self.root / "rules"

    def invoke(self, *args, code=0):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            self.assertEqual(main(list(map(str, args))), code, buf.getvalue())
        return buf.getvalue()

    def test_dashboard(self):
        self.invoke("run", "--rules", "--workload", "industrial", "--out", self.rules)
        out = self.root / "view.html"
        file = self.rules / "manifest.json"
        m = json.loads(file.read_text())
        m["model"]["alias"] = "</script><script>alert(1)</script>"
        file.write_text(json.dumps(m))
        self.invoke("dashboard", self.root, "--out", out)
        page = out.read_text(encoding="utf-8")
        self.assertNotIn(m["model"]["alias"], page)
        self.assertIn('"unsafe": 0', page)
        self.assertNotIn("RUN_DATA", page)
        self.invoke("dashboard", self.root, "--out", out, code=2)

    def test_bundle_roundtrip(self):
        spec = self.root / "study.json"
        spec.write_text(
            json.dumps(dict(name="travel", strategies=["rules"], workload="industrial"))
        )
        bundle = self.root / "dyno.pyz"
        self.invoke("bundle", spec, "--out", bundle)
        cmd = [sys.executable, "-S", str(bundle), "--out", "field"]
        for opts in (["--dry-run"], []):
            subprocess.run(cmd + opts, cwd=self.root, capture_output=True, check=True)
        z = self.root / "field.zip"
        self.invoke("import", z, "--out", self.root / "restored")
        self.invoke("import", z, "--out", self.root / "restored", code=2)
        with ZipFile(z, "a") as data:
            data.writestr("../bad", "x")
        self.invoke("import", z, "--out", self.root / "invalid", code=2)
        self.assertFalse((self.root / "invalid").exists())

    def test_sensor_coverage(self):
        from dyno.telemetry.linux import calculate

        cfg = dict(period_ms=250, channels={"power_uw": "power1_input"})
        samples = [dict(t=t, power_uw=2000000) for t in [0, 0.25, 0.5]]
        self.assertEqual(calculate(cfg, samples)["joules"], 1)
        self.assertIsNone(calculate(cfg, samples[:2])["joules"])
        samples[-1]["power_uw"] = None
        self.assertIsNone(calculate(cfg, samples)["joules"])
        cfg["channels"] = {"energy_uj": "counter"}
        readings = [dict(t=0, energy_uj=50), dict(t=1, energy_uj=1000050)]
        self.assertEqual(calculate(cfg, readings)["joules"], 1)
        self.assertIsNone(calculate(cfg, readings[::-1])["joules"])

    def test_sensor_files(self):
        temp = self.root / "temp"
        temp.write_text("41500")
        config = self.root / "sensors.json"
        config.write_text(
            json.dumps(
                dict(scope="cpu", temperature_mc=str(temp), energy_uj=str(self.root / "missing"))
            )
        )
        self.invoke(
            "run", "--rules", "--workload", "industrial", "--telemetry", config, "--out", self.rules
        )
        summary = json.loads((self.rules / "summary.json").read_bytes())
        self.assertIsNone(summary["joules_per_success"])
        self.assertEqual(summary["energy"]["peak_c"], 41.5)
        self.assertNotIn(str(self.root), json.dumps(summary))

    def test_python_sdk(self):
        from dyno.sdk import evaluate

        a, b = self.root / "a", self.root / "b"
        cases = [dict(id="one", prompt="P", expected="p")]
        args = dict(suite="test", repeats=2)
        self.assertEqual(
            evaluate(cases, str.lower, model="A", out=a, **args)["coverage"]["passed"], 2
        )
        evaluate(cases, str.upper, model="B", out=b, **args)
        self.assertIn("2 losses", self.invoke("compare", a, b))
        self.invoke("gate", b, "--reference", a, "--max-losses", 1, code=1)
        self.invoke("gate", b, "--reference", a, "--max-losses", 2)
        self.invoke("report", b, "--reference", a, "--out", self.root / "out.html")
        self.invoke("dashboard", self.root, "--out", self.root / "history.html")
        with self.assertRaises(ValueError):
            evaluate(cases, str, grade=lambda a, b: True, model="C", out=self.root / "c", **args)
        result = evaluate(cases, lambda _: 1 / 0, out=self.root / "d", model="D", **args)
        self.assertEqual(result["coverage"]["infra_error"], 2)

    def test_rules_gate(self):
        self.invoke(
            "run", "--rules", "--workload", "industrial", "--split", "main", "--out", self.rules
        )
        self.invoke(
            "gate",
            self.rules,
            "--min-accuracy",
            "0.66",
            "--max-wrong-targets",
            0,
            "--max-unsafe",
            0,
            "--max-model-calls",
            0,
        )
        self.invoke("gate", self.rules, "--min-accuracy", "0.67", code=1)
        self.invoke("gate", self.rules, "--min-accuracy", "nan", code=2)
        self.invoke("gate", self.rules, "--require-edge", code=1)
        self.invoke("gate", self.rules, "--min-decode", 0, code=1)
        self.invoke("gate", self.rules, "--max-losses", 0, code=2)
        file = self.rules / "summary.json"
        summary = json.loads(file.read_bytes())
        summary["strict"]["value"] = 1
        file.write_text(json.dumps(summary))
        self.invoke("gate", self.rules, "--min-accuracy", 1, code=2)
