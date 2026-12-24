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
