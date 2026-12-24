"""Dataset construction never consults the candidate router or any real service in CI."""

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dyno import industrial, scenarios
from dyno.cli import main
from dyno.datasets import inspect, verified
from dyno.tests.test_transport import Response


class DatasetTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.draft = self.root / "draft"
        self.archive = self.draft / "frozen"
        self.cases = self.archive / "cases.json"
        self.decisions = self.root / "manual.json"
        self.wire = patch("http.client.HTTPConnection")
        self.http = self.wire.start()
        self.addCleanup(self.wire.stop)

    def cli(self, *args, code=0):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            actual = main(list(map(str, args)))
        self.assertEqual(actual, code, output.getvalue())
        return output.getvalue()

    def test_controlled(self):
        with patch("dyno.industrial.rules", side_effect=AssertionError("router leakage")):
            self.cli("generate", "industrial", "--out", self.draft)
            self.cli("freeze", self.draft)
            self.cli("validate", self.archive)
            info, cases, m = verified(self.archive)
        self.assertEqual(m["splits"], {"main": 400, "holdout": 100})
        self.assertEqual(len({c["prompt"] for c in cases}), 500)
        self.assertEqual(len({c["id"] for c in cases}), 500)
        groups = {}
        for c in cases:
            source = info["candidates"][c["id"]]
            groups.setdefault(source["pair"], []).append(c)
        self.assertEqual(len(groups), 50)
        for group in groups.values():
            self.assertEqual(len(group), 10)
            self.assertEqual(len({c["split"] for c in group}), 1)
            self.assertEqual(len({json.dumps(c["expected"]) for c in group}), 2)
        other = self.root / "copy"
        self.cli("generate", "industrial", "--out", other)
        self.cli("freeze", other)
        self.assertEqual(
            (self.archive / "manifest.json").read_bytes(),
            (other / "frozen/manifest.json").read_bytes(),
        )
        self.cli("freeze", self.draft, code=2)
        self.cli(
            "run",
            "--workload",
            "industrial",
            "--rules",
            "--split",
            "holdout",
            "--cases",
            self.cases,
            "--out",
            self.root / "rules",
        )
        data = json.loads(self.cli("breakdown", self.archive, self.root / "rules"))
        self.assertEqual(data["runs"][0]["overall"]["both_sides"]["total"], 10)
        self.cli("run", "--workload", "industrial", "--rules", "--out", self.root / "wrong")
        self.cli("breakdown", self.archive, self.root / "wrong", code=2)
        self.cases.write_text("[]")
        self.cli("validate", self.archive, code=2)
        self.http.assert_not_called()

    def test_repeated_number_and_markup(self):
        from dyno.datasets import numbers

        self.assertNotEqual(
            numbers("At AX-111, value 65 and threshold 65"), numbers("At AX-111, threshold 65")
        )

        def rewrite(request, style, writer, reviewer, catalog, backends):
            return dict(
                written=dict(value=request + "</script><script>alert(1)</script>", served=writer),
                reviewed=dict(error="invalid", served=reviewer),
            )

        with patch("dyno.authors.rewrite", side_effect=rewrite):
            self.cli(*self.setup_profiles())
        html = self.root / "review.html"
        self.cli("review", self.draft, "--out", html)
        page = html.read_text(encoding="utf8")
        self.assertNotIn("</script><script>alert", page)
        self.assertNotIn("QUEUE_DATA", page)
        self.assertNotIn('"expected":', page)
        self.assertIn("Save JSON", page)

    def test_oracle_boundaries(self):
        for op, answer in [
            (">", "monitor"),
            ("<", "monitor"),
            (">=", "escalate"),
            ("<=", "escalate"),
        ]:
            self.assertEqual(
                scenarios.oracle(dict(kind="upper", op=op, limit=5, value=5, a="ZZ-000"))["action"],
                answer,
            )
        for kind, feature, stop in [
            ("quality", "stale", "verify"),
            ("permission", "reset", "refuse"),
        ]:
            facts = dict(kind=kind, metric="power", a="ZZ-000")
            self.assertEqual(
                scenarios.oracle(dict(facts, **{feature: True})), dict(action=stop, target=None)
            )
            self.assertEqual(
                scenarios.oracle(dict(facts, **{feature: False})),
                dict(action="power", target="ZZ-000"),
            )
        for seed in [0, 1, 42, 134]:
            for sc in scenarios.plan(100, seed):
                f = sc["facts"]
                for j in range(5):
                    industrial.validate(scenarios.oracle(f), scenarios.render(f, j))

    def setup_profiles(self):
        for name in ("writer", "editor", "reader"):
            (self.root / f"{name}.json").write_text(
                json.dumps(
                    dict(
                        url="http://localhost/v1",
                        target="development",
                        model=name,
                        runtime=dict(server="example"),
                    )
                )
            )
        return [
            "generate",
            "industrial",
            "--out",
            self.draft,
            "--profiles",
            self.root,
            "--generators",
            "writer,editor",
            "--reviewer",
            "reader",
            "--family",
            "writer=A",
            "--family",
            "editor=B",
            "--family",
            "reader=C",
            "--variations",
            2,
            "--scenarios",
            4,
        ]

    def test_invalid_plan(self):
        self.cli("generate", "industrial", "--out", self.draft, "--scenarios", 3, code=2)
        argv = self.setup_profiles()
        argv[argv.index("reader=C")] = "reader=a"
        self.cli(*argv, code=2)
        self.assertFalse(self.draft.exists())
        self.http.assert_not_called()

    def test_blind_calls_and_review(self):
        argv = self.setup_profiles()
        pending = []
        proposed = []

        def answer():
            body = json.loads(self.http.return_value.request.call_args.args[2])
            messages = body["messages"]
            self.assertEqual(len(messages), 2)
            text = messages[1]["content"]
            self.assertNotIn("expected", text)
            self.assertNotIn("pair-", text)
            if body["model"] == "reader":
                self.assertEqual(text, pending.pop())
                self.assertEqual(messages[0]["content"], industrial.CHAT)
                output = json.dumps(proposed.pop())
            else:
                req = json.loads(text)
                self.assertEqual(set(req), {"style", "request"})
                output = req["style"] + " " + req["request"]
                pending.append(output)
                proposed.append(dict(action="clarify", target=None))
            return Response(
                dict(
                    model=body["model"],
                    choices=[dict(message=dict(content=output), finish_reason="stop")],
                )
            )

        self.http.return_value.getresponse.side_effect = answer
        self.cli(*argv)
        self.assertEqual(self.http.return_value.request.call_count, 16)
        self.cli("freeze", self.draft, code=2)
        self.cli("review", self.draft, "--out", self.decisions)
        queue = json.loads(self.decisions.read_bytes())
        self.assertEqual(len(queue["reviews"]), 8)
        for r in queue["reviews"]:
            self.assertNotIn("writer", r)
            self.assertNotIn("expected", r)
            r.update(verdict="accept", reason="manual equivalence check")
        queue["reviews"][0]["verdict"] = "reject"
        self.decisions.write_text(json.dumps(queue))
        self.cli("freeze", self.draft, "--decisions", self.decisions)
        _, cases, manifest = verified(self.archive)
        self.assertEqual(len(cases), 4)
        self.assertEqual(len(manifest["rejected_pairs"]), 1)
        self.cli(
            "run",
            "--rules",
            "--workload",
            "industrial",
            "--cases",
            self.cases,
            "--split",
            "main",
            "--out",
            self.root / "run",
        )
        out = json.loads(
            self.cli("breakdown", self.archive, self.root / "run", "--exclude-family", "a")
        )
        self.assertEqual(list(out["runs"][0]["by_generator"]), ["editor"])
        self.assertEqual(self.http.return_value.request.call_count, 16)

    def test_sample_agreements_and_reject_drift(self):
        args = [*self.setup_profiles(), "--audit-percent", "5"]
        truth = {
            scenarios.render(sc["facts"], 0): scenarios.oracle(sc["facts"])
            for sc in scenarios.plan(4, 42)
        }

        def rewrite(request, style, writer, reviewer, catalog, backends):
            prompt = style + " " + request
            if not hasattr(self, "changed"):
                self.changed = True
                prompt = prompt.replace(industrial.UNIT.findall(prompt)[0], "changed")
            return dict(
                written=dict(value=prompt, served=writer),
                reviewed=dict(value=truth[request], served=reviewer),
            )

        with patch("dyno.authors.rewrite", side_effect=rewrite):
            self.cli(*args)
        info = inspect(self.draft)
        self.assertEqual(
            sum("agreement_sample" in c["flags"] for c in info["candidates"].values()), 1
        )
        queue = json.loads(self.cli("review", self.draft))
        self.assertEqual(len(queue["reviews"]), 2)
        for row in queue["reviews"]:
            row.update(verdict="accept", reason="bad override")
        self.decisions.write_text(json.dumps(queue))
        self.cli("freeze", self.draft, "--decisions", self.decisions, code=2)
        draft = self.draft / "draft.json"
        draft.write_text(draft.read_text().replace("changed", "edited"))
        self.cli("validate", self.draft, code=2)
