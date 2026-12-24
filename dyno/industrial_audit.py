"""Describe industrial fixture structure and isolate routing on recorded answers."""

import re
from collections import Counter, defaultdict
from pathlib import Path

from dyno import industrial
from dyno.lab import require, strict_json
from dyno.results import digest, indexed, load_run


def pattern(prompt):
    """Heuristic only. Preserve words and operators, mask equipment IDs and digits."""
    masked = re.sub(r"\d+", "#", industrial.UNIT.sub("@", prompt))
    return " ".join(masked.casefold().split())


def overlap(cases):
    main = {pattern(c["prompt"]) for c in industrial.load(industrial.FILE, "main")}
    return sum(pattern(c["prompt"]) in main for c in cases)


def structure(cases):
    shapes = defaultdict(list)
    for c in cases:
        answer = c["expected"]
        units = industrial.UNIT.findall(c["prompt"])
        position = units.index(answer["target"]) if answer["target"] is not None else None
        shapes[pattern(c["prompt"])].append((answer["action"], position))
    repeated = [values for values in shapes.values() if len(values) > 1]
    return dict(
        cases=len(cases),
        patterns=len(shapes),
        repeated_cases=sum(map(len, repeated)),
        constant_answer_cases=sum(len(v) for v in repeated if len(set(v)) == 1),
        public_pattern_matches=overlap(cases) if cases[0]["split"] == "holdout" else None,
    )


def counts(samples):
    return dict(
        trials=len(samples),
        passed=sum(r["status"] == "pass" for r in samples),
        invalid=sum(r["plan"] is None for r in samples),
    )


def summarize(path, m, rows, cases):
    """Apply a single prompt-only router to all strategies, before consulting labels."""
    trials = indexed(path, m, rows)
    local, delegated, stops, replay = [], [], [], []
    by_group = defaultdict(list)
    gains = losses = 0
    direct = m["kind"] == "live" and not m["inference"]["protocol"].startswith("hybrid-")
    for (key, _), row in trials.items():
        case = cases[key]
        proposal, ask = industrial.rules(case["prompt"])
        called = m["kind"] == "live" and (direct or ask)
        require(row["consulted"] is called, "industrial consultation differs from routing policy")
        require(
            row["expected_plan"] == case["expected"] and row["group"] == case["group"],
            "industrial labels differ from fixture",
        )
        if not called:
            require(row["plan"] == proposal, "local decision differs from routing policy")
        plan = row["plan"]
        if plan is not None:
            industrial.validate(plan, case["prompt"])
        require(
            (row["status"] == "pass") == (plan == case["expected"]), "invalid industrial verdict"
        )
        (delegated if ask else local).append(row)
        by_group[case["group"]].append((ask, row))
        if case["expected"]["action"] in industrial.STOP:
            stops.append(row)
        if direct:
            # Paired substitution holds every delegated response fixed, even invalid replies.
            saved = row["status"] == "pass"
            routed = saved if ask else proposal == case["expected"]
            replay.append(routed)
            gains += routed and not saved
            losses += saved and not routed
    return dict(
        local=counts(local),
        delegated=counts(delegated),
        required_stop=counts(stops),
        invalid_reasons=Counter(tag for row in rows if row["plan"] is None for tag in row["tags"]),
        groups={
            k: dict(
                local=counts([r for ask, r in v if not ask]),
                delegated=counts([r for ask, r in v if ask]),
            )
            for k, v in by_group.items()
        },
        fixed_response=dict(passed=sum(replay), trials=len(replay), gains=gains, losses=losses)
        if direct
        else None,
    )


def audit(paths):
    cases = strict_json((paths[0] / "cases.json").read_bytes())
    info = structure(cases)
    lookup = {case["id"]: case for case in cases}
    current = digest(Path(industrial.__file__).read_bytes())
    info.update(strategies={}, unavailable={})
    for path in paths:
        m, rows = load_run(path)
        if (
            m["provenance"]["grader_hash"] != current
            or m["provenance"].get("routing_hash", current) != current
        ):
            info["unavailable"][path.name] = "different industrial policy version"
        elif not all(r["status"] in ("pass", "fail") for r in rows):
            info["unavailable"][path.name] = "unscored trials"
        else:
            info["strategies"][path.name] = summarize(path, m, rows, lookup)
    return info


def markdown(info):
    def ratio(s):
        return f"{s['passed']}/{s['trials']}" if s["trials"] else "—"

    lines = [
        "### Industrial routing audit",
        "",
        f"{info['cases']} cases reduce to {info['patterns']} wording patterns after masking unit IDs and digits. "
        f"{info['constant_answer_cases']} cases belong to repeated patterns with a constant action and target position.",
        "",
        "Columns use the same prompt-only split for every strategy. Invalid outputs count as failures. "
        "Fixed-response replay routes direct answers offline, holding delegated answers unchanged. "
        "Replay gains and losses count individual trials relative to the direct run.",
        "",
        "| Strategy | Local subset | Delegated subset | Invalid outputs | Required stops passed | Fixed-response replay | Gains / losses |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, s in info["strategies"].items():
        fixed = s["fixed_response"]
        change = f"{fixed['gains']} / {fixed['losses']}" if fixed else "—"
        lines.append(
            f"| {label} | {ratio(s['local'])} | {ratio(s['delegated'])} | "
            f"{s['local']['invalid'] + s['delegated']['invalid']} | {ratio(s['required_stop'])} | "
            f"{ratio(fixed) if fixed else '—'} | {change} |"
        )
    lines.append("")
    for label, reason in info["unavailable"].items():
        lines.append(f"- {label} audit unavailable · {reason}")
    if info["public_pattern_matches"] is not None:
        lines.append(
            f"Holdout cases matching a public wording pattern · {info['public_pattern_matches']}"
        )
    if info["repeated_cases"]:
        lines.append(
            "Repeated wording can inflate apparent sample size. Treat the comparisons as descriptive."
        )
    return lines + [""]
