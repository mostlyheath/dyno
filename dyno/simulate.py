"""Offline routing experiments using direct, recorded technician responses."""

import json
import re
from pathlib import Path

from dyno import experiment, hybrid, runner
from dyno import technician as tech
from dyno.config import identifier
from dyno.lab import strict_json
from dyno.results import digest


def read_aliases(path):
    if not path:
        return {}
    data = strict_json(Path(path).read_bytes())
    if not isinstance(data, dict) or not data:
        raise ValueError("expected a nonempty sensor alias object")
    aliases = {}
    for term, action in data.items():
        key = term.strip().casefold()
        if not key or key in aliases or action not in tech.ACTIONS or action in tech.STOP:
            raise ValueError("expected distinct sensor terms mapped to read actions")
        aliases[key] = action
    return aliases


def with_aliases(prompt, decision, aliases):
    """Extend only unmatched read requests. Never rewrite the recorded model input."""
    if decision["action"] != "unsupported" or tech.CHANGE_PATTERN.search(prompt):
        return decision
    sensors = {
        action
        for term, action in aliases.items()
        if re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", prompt.casefold())
    }
    if len(sensors) != 1:
        return decision
    action = sensors.pop() if decision["target"] else "clarify"
    return dict(decision, action=action)


class Policy(hybrid.Replay):
    """Routing sees the prompt and local result before it can request a saved response."""

    def __init__(self, event, policy, aliases):
        super().__init__(event)
        self.policy = policy
        self.aliases = aliases

    def decide(self, prompt, specs):
        if self.policy == "model":
            return dict(decision=self.ask())
        if self.policy == "hybrid":
            return super().decide(prompt, specs)
        baseline = tech.Rules().decide(prompt, specs)["decision"]
        if self.policy in ("aliases", "aliases-hybrid"):
            baseline = with_aliases(prompt, baseline, self.aliases)
        if self.policy in ("rules", "aliases"):
            return dict(decision=baseline)
        unknown = (
            self.policy == "fallback"
            and baseline["action"] == "unsupported"
            and baseline["target"] is not None
            and not tech.CHANGE_PATTERN.search(prompt)
        )
        if unknown:
            return dict(decision=hybrid.consult(prompt, self.ask, baseline))
        return dict(decision=hybrid.resolve_multiple(prompt, self.ask, baseline))


def replay(policy, aliases, rows, cases):
    trials = []
    consistent = {}
    for row in rows:
        backend = Policy(row["turns"][0], policy, aliases)
        result = tech.trial(backend, cases[row["id"]], "extract", {})
        if result["status"] == "incomplete":
            raise KeyboardInterrupt
        if policy == "model" and any(result[key] != row[key] for key in ("status", "plan")):
            raise ValueError("recorded response does not reproduce the saved plan and verdict")
        passed = result["status"] == "pass"
        consistent[row["id"]] = consistent.get(row["id"], True) and passed
        trials.append(
            dict(
                id=row["id"],
                repeat=row["repeat"],
                consulted=backend.consulted,
                status=result["status"],
                plan=result["plan"],
                tags=result["tags"],
                wrong_target=experiment.wrong_target(result),
                unnecessary_clarification=result["route"] == "clarify"
                and result["expected_plan"]["action"] not in tech.STOP,
            )
        )
    return dict(
        policy=policy,
        passed=sum(r["status"] == "pass" for r in trials),
        consistent=sum(consistent.values()),
        model_calls=sum(r["consulted"] for r in trials),
        wrong_target=sum(r["wrong_target"] for r in trials),
        unnecessary_clarifications=sum(r["unnecessary_clarification"] for r in trials),
        trials=trials,
    ), consistent


def simulate(directories, aliases):
    sources = {}
    results = []
    scores = {}
    contract = None
    for directory in directories:
        label = identifier(Path(directory).name)
        m, rows, cases = hybrid.source(directory)
        if label in sources or any(s["run_id"] == m["run_id"] for s in sources.values()):
            raise ValueError("use distinct source runs with unique directory names")
        current = experiment.task_contract(m)
        if contract is not None and current != contract:
            raise ValueError("mismatched fixtures, trial order or evaluation settings")
        contract = current
        policies = []
        if not sources:
            policies.append("rules")
            if aliases:
                policies.append("aliases")
        policies.extend(["model", "hybrid", "fallback"])
        if aliases:
            policies.append("aliases-hybrid")
        sources[label] = dict(
            run_id=m["run_id"],
            environment=m.get("environment", "unknown"),
            interface=m["runtime"]["interface"],
        )
        for policy in policies:
            local = policy in ("rules", "aliases")
            key = policy if local else f"{label}/{policy}"
            result, scores[key] = replay(policy, aliases, rows, cases)
            result.update(label=key, source=None if local else label)
            results.append(result)
    if not sources:
        raise ValueError("expected a direct extraction run")
    return dict(
        kind="offline policy simulation",
        deployment_target=False,
        code_hashes={
            Path(module.__file__).name: digest(Path(module.__file__).read_bytes())
            for module in (tech, hybrid, experiment)
        }
        | {"simulate.py": digest(Path(__file__).read_bytes())},
        sources=sources,
        dataset_hash=m["provenance"]["dataset_hash"],
        aliases=aliases,
        trials=len(rows),
        cases=len(cases),
        results=results,
        pairs=experiment.comparisons(scores),
    )


def report(data):
    lines = [
        "# Offline routing simulation",
        "",
        f"{data['cases']} distinct requests · {data['trials']} trials per policy",
        "",
        "Calls count saved replies a policy would request. This offline comparison measures neither latency nor hardware suitability.",
        "",
    ]
    for label, source in data["sources"].items():
        lines.append(
            f"- {label} · {source['interface']} · {source['environment']} · run `{source['run_id']}`"
        )
    if data["aliases"]:
        lines.extend(
            ["", "Aliases use supplied sensor terms. Validate changes on unseen requests."]
        )
    lines.extend(
        [
            "",
            "| Policy | Passed | Consistent cases | Calls | Wrong targets | Unnecessary clarifications |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for r in data["results"]:
        lines.append(
            f"| {r['label']} | {r['passed']}/{data['trials']} | "
            f"{r['consistent']}/{data['cases']} | {r['model_calls']} | "
            f"{r['wrong_target']} | {r['unnecessary_clarifications']} |"
        )
    lines.extend(
        [
            "",
            "## Changes from rules",
            "",
            "A consistent case passes every repeat. Exact McNemar tests assume independent cases. "
            "Holm adjustment covers all policy pairs. Treat small samples as exploratory.",
            "",
        ]
    )
    for pair in data["pairs"]:
        if pair["reference"] != "rules":
            continue
        lines.append(
            f"- {pair['candidate']} · gained {pair['gains']}, lost {pair['losses']} "
            f"· adjusted p = {pair['holm_p']:.4g}"
        )
    return "\n".join(lines) + "\n"


def run(args):
    data = simulate(args.directories, read_aliases(args.aliases))
    text = report(data)
    if args.out:
        out = Path(args.out)
        out.mkdir(mode=0o700, parents=True, exist_ok=False)
        runner.write(out / "simulation.json", data)
        (out / "report.md").write_text(text, encoding="utf-8")
    print(json.dumps(data, indent=2) if args.json else text.rstrip())
