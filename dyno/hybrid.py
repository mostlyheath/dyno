"""Selective extraction with a live decision service or offline response replay."""

from collections import Counter
from pathlib import Path

from dyno import technician as tech
from dyno.lab import Invalid, load_cases
from dyno.results import indexed, load_run


def choose(prompt, ask):
    """Use local rules first. Escalate multiple candidates and abstain on unusable replies."""
    baseline = tech.Rules().decide(prompt, tech.questions("extract"))["decision"]
    return resolve_multiple(prompt, ask, baseline)


def resolve_multiple(prompt, ask, baseline):
    if baseline["action"] != "clarify" or len(tech.TARGET_PATTERN.findall(prompt)) < 2:
        return baseline
    return consult(prompt, ask, baseline)


def consult(prompt, ask, baseline):
    """Accept only a grounded proposal, keeping the local decision on invalid output."""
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
        return tech.chat_decision(self.event)

    def decide(self, prompt, specs):
        return dict(decision=choose(prompt, self.ask))


class Live(tech.Rules):
    def __init__(self, service, settings):
        self.settings = settings
        self.service = service
        self.consulted = False

    def reset(self):
        self.service.reset()
        self.consulted = False

    def decide(self, prompt, specs):
        evidence = {}

        def ask():
            self.consulted = True
            decision = tech.predict(self.service, prompt, "extract", self.settings, evidence)
            evidence["model_decision"] = decision
            evidence.pop("decision", None)
            return decision

        return dict(decision=choose(prompt, ask), **evidence)


def trial(service, case, settings=None):
    routed = Live(service, settings or {})
    row = tech.trial(routed, case, "extract", {})
    row["consulted"] = routed.consulted
    return row


def source(directory):
    m, rows = load_run(directory)
    if (
        m["workload"] != "extract"
        or m["kind"] != "live"
        or m.get("routing_policy")
        or m["runtime"]["interface"] not in ("systemone", "chat-completions")
        or m["evaluation"]["suite"] != tech.SUITE
    ):
        raise ValueError("expected a live technician extraction run")
    indexed(directory, m, rows)
    for key, row in zip(m["order"], rows):
        if (row["id"], row["repeat"]) != (key["id"], key["repeat"]):
            raise ValueError("trial ledger does not follow the planned order")
        turns = row.get("turns")
        if not isinstance(turns, list) or len(turns) != 1 or not isinstance(turns[0], dict):
            raise ValueError("expected one recorded model response per trial")
        event = turns[0]
        if "consulted" in row or "model_decision" in event:
            raise ValueError("expected direct model responses, found routing evidence")
        if m["runtime"]["interface"] == "systemone":
            if "decision" not in event:
                raise ValueError("missing recorded decision")
        elif (
            "decision" in event
            or not isinstance(event.get("message"), dict)
            or "finish_reason" not in event
        ):
            raise ValueError("missing recorded chat response")
    cases = {c["id"]: c for c in load_cases(Path(directory) / "cases.json")}
    return m, rows, cases


def evaluate(directory):
    m, rows, cases = source(directory)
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
