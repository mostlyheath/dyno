"""Selective extraction with a live decision service or offline response replay."""

from collections import Counter
from pathlib import Path

from dyno import technician as tech
from dyno.lab import Invalid, load_cases, strict_json
from dyno.results import indexed, load_run


def choose(prompt, ask):
    """Use local rules first. Escalate multiple candidates and abstain on unusable replies."""
    baseline = tech.Rules().decide(prompt, tech.questions("extract"))["decision"]
    if baseline["action"] != "clarify" or len(tech.TARGET_PATTERN.findall(prompt)) < 2:
        return baseline
    try:
        proposal = ask()
        tech.normalize(proposal, "extract", prompt)
        return proposal
    except Invalid:
        return baseline


class Replay(tech.Rules):
    def __init__(self, event):
        self.event = event
        self.consulted = False

    def ask(self):
        self.consulted = True
        if "decision" in self.event:
            return self.event["decision"]
        if self.event.get("finish_reason") != "stop" or self.event["message"].get("tool_calls"):
            raise Invalid("invalid_response")
        return strict_json(self.event["message"].get("content"))

    def decide(self, prompt, specs):
        return dict(decision=choose(prompt, self.ask))


class Live(tech.Rules):
    def __init__(self, service):
        self.service = service
        self.consulted = False

    def reset(self):
        self.service.reset()
        self.consulted = False

    def decide(self, prompt, specs):
        evidence = {}

        def ask():
            self.consulted = True
            response = self.service.decide(prompt, specs)
            evidence["model_decision"] = response["decision"]
            evidence["server_ms"] = response["server_ms"]
            evidence["usage"] = response["usage"]
            return response["decision"]

        return dict(decision=choose(prompt, ask), **evidence)


def trial(service, case):
    routed = Live(service)
    row = tech.trial(routed, case, "extract", {})
    row["consulted"] = routed.consulted
    return row


def evaluate(directory):
    m, rows = load_run(directory)
    if (
        m["workload"] != "extract"
        or m["kind"] != "live"
        or m.get("routing_policy")
        or m["evaluation"]["suite"] != tech.SUITE
    ):
        raise ValueError("expected a live technician extraction run")
    indexed(directory, m, rows)
    cases = {c["id"]: c for c in load_cases(Path(directory) / "cases.json")}
    counts = Counter()
    results = []
    for row in rows:
        case = cases[row["id"]]
        backend = Replay(row["turns"][0])
        rules = tech.trial(tech.Rules(), case, "extract", {})
        combined = tech.trial(backend, case, "extract", {})
        statuses = dict(rules=rules["status"], model=row["status"], combined=combined["status"])
        counts.update(k for k, v in statuses.items() if v == "pass")
        results.append(
            dict(
                id=case["id"],
                repeat=row["repeat"],
                consulted=backend.consulted,
                **statuses,
                selected=combined["plan"],
                failure_tags=combined["tags"],
            )
        )
    return dict(
        kind="offline replay",
        source=m["run_id"],
        trials=len(rows),
        passes={k: counts[k] for k in ("rules", "model", "combined")},
        consultations=sum(r["consulted"] for r in results),
        rows=results,
    )
