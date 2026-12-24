"""Serial strategy experiments. Keep each workload and its statistics separate."""

import json
import math
from argparse import Namespace
from itertools import combinations
from pathlib import Path

from dyno import config, ifeval, industrial, industrial_audit, lab, runner, technician
from dyno.results import deployment_scope, distribution, indexed, load_run

WORKLOADS = {
    "industrial": "industrial",
    "technician-extract": "extract",
    "technician-classify": "classify",
    "board-agent": "agent",
    "ifeval": "ifeval",
}
FIELDS = {
    "name",
    "models",
    "strategies",
    "workload",
    "workloads",
    "repeats",
    "split",
    "requirements",
    "warmups",
    "order_seed",
    "cases",
}
LIMITS = {"accuracy_min", "p95_latency_ms", "wrong_target_max"}


def read(path):
    data = Path(path).read_text(encoding="utf-8")
    if Path(path).suffix.lower() not in (".yaml", ".yml"):
        return lab.strict_json(data)
    try:
        import yaml
    except ImportError:
        raise ValueError("Install dyno-evals[yaml] for YAML or use JSON") from None

    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            mapping = super().construct_mapping(node, deep)
            if len(mapping) != len(node.value):
                raise ValueError("duplicate YAML key")
            return mapping

    try:
        return yaml.load(data, Loader=Loader)
    except yaml.YAMLError:
        raise ValueError("invalid experiment YAML") from None


def validate(spec):
    if not isinstance(spec, dict) or spec.keys() - FIELDS:
        raise ValueError("expected an experiment object with known fields")
    config.identifier(spec["name"])
    if ("workload" in spec) == ("workloads" in spec):
        raise ValueError("provide workload or workloads")
    workloads = spec.get("workloads", [spec.get("workload")])
    strategies = spec["strategies"]
    models = spec.get("models", [])
    for values, allowed in ((workloads, WORKLOADS), (strategies, {"rules", "model", "hybrid"})):
        if (
            not isinstance(values, list)
            or not values
            or len(set(values)) != len(values)
            or any(v not in allowed for v in values)
        ):
            raise ValueError(f"expected a distinct list from {sorted(allowed)}")
    if not isinstance(models, list) or len(set(models)) != len(models):
        raise ValueError("expected distinct profile IDs in models")
    for model in models:
        config.identifier(model)
    if bool(models) != bool(set(strategies) - {"rules"}):
        raise ValueError("supply models only and always for model or hybrid strategies")
    limits = spec.get("requirements", {})
    if not isinstance(limits, dict) or limits.keys() - LIMITS:
        raise ValueError("unknown experiment requirements")
    for key, v in limits.items():
        if (
            type(v) not in (float, int)
            or not math.isfinite(v)
            or v < 0
            or (key == "accuracy_min" and v > 1)
            or (
                key == "wrong_target_max"
                and (
                    type(v) is not int or not set(workloads) <= {"technician-extract", "industrial"}
                )
            )
        ):
            raise ValueError(f"invalid or inapplicable {key}")
    return workloads


def prepare(spec, workloads, profiles, out, dry):
    jobs = {}
    for name in workloads:
        workload = WORKLOADS[name]
        common = dict(
            command="run",
            workload=workload,
            experiment_id=spec["name"],
            split=spec.get("split", "main"),
            repeat=spec.get("repeats", 1),
            warmups=spec.get("warmups", 1),
            order_seed=spec.get("order_seed", 100),
        )
        if workload != "ifeval":
            default = config.BOARD_CASES if workload == "agent" else config.TECHNICIAN_CASES
            if workload == "industrial":
                default = industrial.FILE
            common["cases"] = spec.get("cases", str(default))
        elif "cases" in spec:
            raise ValueError("IFEval requires its fixed prompt set")
        jobs[name] = {}
        for strategy in spec["strategies"]:
            if strategy == "rules" and workload not in config.SINGLE:
                raise ValueError("rules require a technician or industrial workload")
            for model in [None] if strategy == "rules" else spec["models"]:
                label = f"{strategy}-{model}" if model else "rules"
                cli = dict(common, out=str(out / name / label))
                if model:
                    cli.update(profile=model, profiles=profiles, hybrid=strategy == "hybrid")
                else:
                    cli.update(rules=True)
                if dry and model:
                    matches, skipped = config.select(cli)
                    if not matches:
                        raise ValueError(f"{label}: {skipped[0]['reason']}")
                    job = (*matches[0], None)
                else:
                    job = config.resolve(Namespace(**cli))
                jobs[name][label] = job
        for key in ("timeout", "budget_ms", "max_turns"):
            if key == "max_turns" and workload != "agent":
                continue
            if len({opts[key] for opts, _, _ in jobs[name].values()}) > 1:
                raise ValueError(f"mismatched {key} across profiles for {name}")
        if workload == "ifeval":
            if not dry:
                ifeval.load(common["split"])
        else:
            opts = next(iter(jobs[name].values()))[0]
            if workload == "industrial":
                cases = runner.industrial_cases(opts)
                if dry and opts["split"] == "holdout":
                    print(
                        "Holdout cases matching public industrial wording patterns ·",
                        industrial_audit.overlap(cases),
                        "of",
                        len(cases),
                    )
                continue
            cases = [c for c in lab.load_cases(opts["cases"]) if c["split"] == opts["split"]]
            if not cases:
                raise ValueError(f"empty split for {name}")
            if workload in technician.WORKLOADS:
                for case in cases:
                    technician.expected_plan(case)
    return jobs


def wilson(k, n):
    z = 1.959963984540054
    center = k + z * z / 2
    half = z * math.sqrt(k * (n - k) / n + z * z / 4)
    return [
        0 if not k else (center - half) / (n + z * z),
        1 if k == n else (center + half) / (n + z * z),
    ]


def paired(left, right):
    """Exact two-sided McNemar on cases passing every repeat."""
    if left.keys() != right.keys():
        raise ValueError("unmatched cases")
    loss = sum(left[k] and not right[k] for k in left)
    gain = sum(right[k] and not left[k] for k in left)
    n = gain + loss
    tail = sum(math.comb(n, i) for i in range(min(loss, gain) + 1))
    return dict(losses=loss, gains=gain, p=min(1, 2 * tail / (1 << n)))


def comparisons(scores):
    pairs = [
        dict(reference=a, candidate=b, **paired(scores[a], scores[b]))
        for a, b in combinations(scores, 2)
    ]
    adjusted = 0
    for i, item in enumerate(sorted(pairs, key=lambda x: x["p"])):
        adjusted = max(adjusted, min(1, (len(pairs) - i) * item["p"]))
        item["holm_p"] = adjusted
    return pairs


def wrong_target(row):
    """Include attempts on ambiguous requests and simultaneous route/target errors."""
    plan = row["plan"] or {}
    return any(
        key in plan and plan[key] != row["expected_plan"].get(key) for key in ("bay", "board")
    )


def task_contract(m):
    return (
        m["workload"],
        m["provenance"]["dataset_hash"],
        m["order"],
        m["evaluation"],
        m["provenance"].get("technician_hash"),
        m["provenance"].get("grader_hash"),
    )


def measure(label, path, limits):
    m, rows = load_run(path)
    if m["kind"] not in ("live", "rules") or m["workload"] == "bench":
        raise ValueError("strategy analysis requires live or rules task runs")
    result = dict(
        **deployment_scope(m),
        workload=m["workload"],
        label=label,
        run_id=m["run_id"],
        planned=len(m["order"]),
        scored=sum(r["status"] in ("pass", "fail") for r in rows),
        passed=sum(r["status"] == "pass" for r in rows),
        eligible=False,
        reasons=[],
    )
    contract = task_contract(m)
    if not m["complete"]:
        raise ValueError("unfinished run")
    if result["scored"] != result["planned"]:
        result["reasons"].append("unscored trials")
        return result, None, contract
    trials = indexed(path, m, rows)
    consistent = {}
    for (case, _), row in trials.items():
        consistent[case] = consistent.get(case, True) and row["status"] == "pass"
    k, n = sum(consistent.values()), len(consistent)
    calls = None
    if m["workload"] in config.SINGLE:
        calls = sum(r.get("consulted", m["kind"] == "live") for r in rows)
    wrong = None
    if m["workload"] == "industrial":
        wrong = sum("wrong_target" in r["tags"] for r in rows)
        result.update(
            unsafe_decisions=sum(r["unsafe_decision"] for r in rows),
            unnecessary_escalations=sum(r["unnecessary_escalation"] for r in rows),
        )
    if m["workload"] == "extract":
        wrong = sum(wrong_target(r) for r in rows)
    result.update(
        accuracy=result["passed"] / len(rows),
        consistent=k,
        cases=n,
        consistency_ci95=wilson(k, n),
        wrong_target=wrong,
        model_calls=calls,
        p95_latency_ms=distribution(1000 * r["duration_s"] for r in rows)["p95"],
    )
    if result["accuracy"] < limits.get("accuracy_min", 0):
        result["reasons"].append("accuracy_min")
    if result["p95_latency_ms"] > limits.get("p95_latency_ms", math.inf):
        result["reasons"].append("p95_latency_ms")
    if "wrong_target_max" in limits and wrong > limits["wrong_target_max"]:
        result["reasons"].append("wrong_target_max")
    result["eligible"] = not result["reasons"]
    return result, consistent, contract


def analyze(paths, limits):
    paths = list(paths)
    scores, results, contract = {}, [], None
    seen = set()
    for path in paths:
        label = config.identifier(path.name)
        if any(r["label"] == label for r in results):
            raise ValueError("use distinct run directory names")
        result, cases, current = measure(label, path, limits)
        if result["run_id"] in seen:
            raise ValueError("duplicate run")
        seen.add(result["run_id"])
        results.append(result)
        if contract is not None and contract != current:
            raise ValueError("experiment fixture, order or evaluation mismatch")
        contract = current
        if cases is not None:
            scores[label] = cases
    ranked = sorted(
        (r for r in results if r["eligible"]),
        key=lambda r: (-r["accuracy"], r["p95_latency_ms"], r["label"]),
    )
    group = dict(
        results=results,
        ranking=[r["label"] for r in ranked],
        edge_ranking=[r["label"] for r in ranked if r["deployment_target"]],
        pairs=comparisons(scores),
    )
    if results and results[0]["workload"] == "industrial":
        info = industrial_audit.audit(paths)
        group["routing_audit"] = info
        if info["repeated_cases"]:
            for result in results:
                if "consistency_ci95" in result:
                    result["consistency_ci95"] = None
            for pair in group["pairs"]:
                pair.update(p=None, holm_p=None)
    return group


def report(data):
    lines = [
        "# " + data["name"],
        "",
        "Requirements · "
        + (", ".join(f"{k} = {v}" for k, v in data["requirements"].items()) or "none"),
        "",
        "Strategies can differ in model, protocol and inference settings. See the run manifests for details.",
        "Ranked by strict accuracy, then lower p95 across all trials. Local rules time excludes transport.",
        "Consistency counts cases passing every repeat. Intervals where shown are 95% Wilson intervals for consistency.",
        "Paired gains and losses compare consistent cases across whole strategies. "
        "Reported exact McNemar p-values use Holm adjustment within each workload. "
        "These estimates assume independent cases. Small synthetic suites are exploratory.",
        "",
    ]
    for name, group in data["workloads"].items():
        lines.extend(
            [
                "## " + name,
                "",
                "**Edge deployment candidates** · " + (", ".join(group["edge_ranking"]) or "none"),
                "",
                "Strategy comparison across all environments · "
                + (", ".join(group["ranking"]) or "none"),
                "",
                "| Strategy | Environment | Passed / scored / planned | Accuracy | p95 ms | Model calls | Wrong target | Consistent cases | Excluded for |",
                "|---|---|---|---|---|---|---|---|---|",
            ]
        )
        for r in group["results"]:
            role = "target" if r["deployment_target"] else "comparison only"
            metrics = "— | — | — | — | —"
            if "accuracy" in r:
                interval = ""
                if r["consistency_ci95"]:
                    lo, hi = r["consistency_ci95"]
                    interval = f" ({lo:.1%}–{hi:.1%})"
                calls = r["model_calls"] if r["model_calls"] is not None else "—"
                wrong = r["wrong_target"] if r["wrong_target"] is not None else "—"
                metrics = (
                    f"{r['accuracy']:.2%} | {r['p95_latency_ms']:.3f} | {calls} | {wrong} | "
                    f"{r['consistent']}/{r['cases']}{interval}"
                )
            lines.append(
                f"| {r['label']} | {r['environment']} ({role}) | {r['passed']}/{r['scored']}/{r['planned']} | {metrics} | {', '.join(r['reasons']) or '—'} |"
            )
        lines.append("")
        if "routing_audit" in group:
            lines.extend(industrial_audit.markdown(group["routing_audit"]))
        for p in group["pairs"]:
            significance = f", adjusted p = {p['holm_p']:.4g}" if p["holm_p"] is not None else ""
            lines.append(
                f"- {p['candidate']} vs {p['reference']} · {p['gains']} gains, {p['losses']} losses{significance}"
            )
        lines.append("")
    return "\n".join(lines)


def saved(args):
    group = analyze([Path(d) for d in args.directories], {})
    name = group["results"][0]["workload"]
    data = dict(name="Recorded strategies", requirements={}, workloads={name: group})
    print(json.dumps(data, indent=2, allow_nan=False) if args.json else report(data))
    return int(any(r["scored"] != r["planned"] for r in group["results"]))


def run(args):
    spec = read(args.file)
    workloads = validate(spec)
    out = Path(args.out or "runs/" + spec["name"])
    jobs = prepare(spec, workloads, args.profiles, out, args.dry_run)
    if getattr(args, "telemetry", None):
        for group in jobs.values():
            for opts, _, _ in group.values():
                opts["telemetry"] = args.telemetry
        runner.Sensors(args.telemetry)
    if args.dry_run:
        for name, group in jobs.items():
            for label, (opts, _, _) in group.items():
                role = "designated edge target" if opts["deployment_target"] else "comparison only"
                print(name, "·", label, "·", opts["environment"], "·", role)
        return 0
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    runner.write(out / "experiment.json", spec)
    data = dict(name=spec["name"], requirements=spec.get("requirements", {}), workloads={})
    ok = True
    for name, group in jobs.items():
        for label, job in group.items():
            print(name, "·", label, flush=True)
            summary = runner.execute(*job)
            if summary.get("unexpected_models"):
                print("Review returned model IDs in", job[0]["out"])
        result = analyze([out / name / label for label in group], data["requirements"])
        data["workloads"][name] = result
        if not result["ranking"] or any(r["scored"] != r["planned"] for r in result["results"]):
            ok = False
    runner.write(out / "results.json", data)
    text = report(data)
    (out / "report.md").write_text(text, encoding="utf-8")
    print(text)
    return 0 if ok else 1
