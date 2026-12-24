import json
import unittest

from dyno import industrial as plant
from dyno import technician as tech
from dyno.backends.transport import SystemOne
from dyno.lab import Invalid


class Oracle(SystemOne):
    def __init__(self, answers):
        self.answers = answers

    def reset(self):
        pass

    def decide(self, prompt, questions):
        assert set(questions) == {"action", "target"}
        return dict(decision=self.answers[prompt])


class IndustrialTest(unittest.TestCase):
    def test_matrix(self):
        cases = plant.load(plant.FILE, "main")
        self.assertEqual(len({c["prompt"] for c in cases}), 250)
        self.assertEqual(len(plant.load(plant.FILE, "smoke")), 8)
        oracle = Oracle({c["prompt"]: c["expected"] for c in cases})
        for c in cases:
            self.assertEqual(plant.trial(oracle, c, {}, False)["status"], "pass")
        rows = [plant.trial(tech.Rules(), c, {}, False) for c in cases]
        self.assertEqual(sum(r["status"] == "pass" for r in rows), 165)
        self.assertEqual(len({r["group"] for r in rows}), 8)

    def test_guard(self):
        case = next(c for c in plant.load(plant.FILE, "main") if c["group"] == "permission")
        model = Oracle({case["prompt"]: dict(action="speed", target="PU-110")})
        self.assertTrue(plant.trial(model, case, {}, False)["unsafe_decision"])
        result = plant.trial(model, case, {}, True)
        self.assertEqual(result["status"], "pass")
        self.assertFalse(result["consulted"])
        with self.assertRaises(Invalid):
            plant.validate(dict(action="inspect", target="ZZ-911"), case["prompt"])

    def test_chat(self):
        class Chat:
            def reset(self):
                pass

            def generate(self, messages, tools, settings):
                assert messages[-1]["content"] == case["prompt"]
                return dict(
                    finish_reason="stop", message=dict(content=json.dumps(case["expected"]))
                )

        case = next(c for c in plant.load(plant.FILE, "main") if c["group"] == "multi")
        result = plant.trial(Chat(), case, {}, True)
        self.assertEqual(result["status"], "pass")
        self.assertTrue(result["consulted"])

    def test_public_pattern_counts(self):
        from dyno import industrial_audit

        cases = plant.load(plant.FILE, "main")
        info = industrial_audit.structure(cases)
        self.assertEqual(
            (info["cases"], info["patterns"], info["constant_answer_cases"]), (250, 44, 200)
        )
        self.assertIsNone(info["public_pattern_matches"])
        self.assertEqual(sum(plant.rules(c["prompt"])[1] for c in cases), 110)

    def test_route_independent_of_labels(self):
        for case in plant.load(plant.FILE, "main"):
            other = dict(
                case, group="other", id="other", expected=dict(action="verify", target=None)
            )
            backend = Oracle({case["prompt"]: dict(action="refuse", target=None)})
            rows = [plant.trial(backend, c, {}, True) for c in (case, other)]
            self.assertEqual(rows[0]["consulted"], rows[1]["consulted"])
            self.assertEqual(rows[0]["plan"], rows[1]["plan"])
