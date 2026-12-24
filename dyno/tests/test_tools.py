import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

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
