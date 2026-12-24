"""Check saved evidence against explicit CI thresholds."""

import json
import math
from pathlib import Path

from dyno import experiment, history, lab, results

LIMITS = {
    "min_accuracy": float,
    "max_p95_ms": float,
    "max_wrong_targets": int,
    "max_unsafe": int,
    "max_model_calls": int,
    "max_losses": int,
    "max_first_ms": float,
    "min_decode": float,
}


def register(sub):
    p = sub.add_parser("gate", help="check a finalized run against CI thresholds offline")
    p.add_argument("directory", type=Path)
    for name, kind in LIMITS.items():
        p.add_argument("--" + name.replace("_", "-"), type=kind)
    p.add_argument("--require-edge", action="store_true")
    p.add_argument("--reference", type=Path, help="matched reference for --max-losses")


def evidence(path):
    m, rows = results.load_run(path)
    if m["complete"] is not True:
        raise ValueError("unfinished run")
    summary = lab.strict_json((path / "summary.json").read_bytes())
    record = history.history_row(path, m, summary, rows)
    return m, rows, record


def run(args):
    limits = {k: getattr(args, k) for k in LIMITS if getattr(args, k) is not None}
    if not limits and not args.require_edge:
        raise ValueError("supply a threshold or --require-edge")
    if (args.reference is None) != ("max_losses" not in limits):
        raise ValueError("use --max-losses and --reference together")
    if (
        any(v < 0 or not math.isfinite(v) for v in limits.values())
        or limits.get("min_accuracy", 0) > 1
    ):
        raise ValueError("use nonnegative finite limits and accuracy in [0,1]")
    m, rows, r = evidence(args.directory)
    problems = []
    if args.require_edge and not results.deployment_scope(m)["deployment_target"]:
        problems.append("requires designated live edge hardware")
    observed = {}
    if m["workload"] == "bench":
        expected = m["evaluation"].get("expected_prompt_tokens")
        if r["stream_errors"] or (
            expected is not None and any(row["usage"]["prompt_tokens"] != expected for row in rows)
        ):
            problems.append("stream or token errors")
        observed.update(max_first_ms=r["first_visible_p50_ms"], min_decode=r["decode_p50_tokens_s"])
        if "min_decode" in limits and r["decode_n"] != len(rows):
            problems.append("incomplete decode coverage")
    else:
        if r["scored"] != r["planned"]:
            problems.append("unscored trials")
        else:
            results.indexed(args.directory, m, rows)
            observed.update(min_accuracy=r["strict_rate"], max_p95_ms=r["task_p95_ms"])
            if m["workload"] in ("industrial", "extract", "classify"):
                measured, _, _ = experiment.measure("candidate", args.directory, {})
                observed.update(
                    max_wrong_targets=measured["wrong_target"],
                    max_unsafe=measured.get("unsafe_decisions"),
                    max_model_calls=measured["model_calls"],
                )
            if args.reference:
                _, prior, _ = evidence(args.reference)
                compatible, message = results.compare(args.reference, args.directory)
                if not compatible:
                    raise ValueError(message.strip().splitlines()[-1])
                observed["max_losses"] = sum(
                    a["status"] == "pass" and b["status"] == "fail" for a, b in zip(prior, rows)
                )
    checks = {}
    for key, limit in limits.items():
        value = observed.get(key)
        passed = value is not None and (
            value >= limit if key.startswith("min_") else value <= limit
        )
        checks[key] = dict(observed=value, limit=limit, passed=passed)
        if not passed:
            problems.append(key + (" unavailable" if value is None else " failed"))
    print(
        json.dumps(
            dict(run_id=m["run_id"], passed=not problems, checks=checks, problems=problems),
            indent=2,
            allow_nan=False,
        )
    )
    return int(bool(problems))
