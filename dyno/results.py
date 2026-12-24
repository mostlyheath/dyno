"""Summaries and paired reports derived from the private run ledger."""

import hashlib
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from dyno.grading import first_tools
from dyno.lab import strict_json

SCORED = {"pass", "fail"}
MALFORMED = {
    "invalid_message",
    "invalid_final",
    "invalid_action",
    "invalid_call",
    "invalid_calls",
    "invalid_call_id",
    "multiple_calls",
    "invalid_arguments",
    "unknown_tool",
    "invalid_json",
    "invalid_finish",
    "duplicate_key",
    "nonfinite_number",
    "truncated",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(obj):
    return digest(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode())


def distribution(values):
    data = sorted(v for v in values if v is not None)

    def percentile(p):
        return data[math.ceil(len(data) * p) - 1] if data else None

    return dict(n=len(data), p50=percentile(0.5), p95=percentile(0.95))


def rate(n, total):
    return dict(count=n, denominator=total, value=n / total if total else None)


def task_summary(cases, repeats, rows, budget):
    counts = Counter(r["status"] for r in rows)
    planned = repeats * len(cases)
    eligible = planned - counts["unsupported"]
    attempts = [r for r in rows if r["status"] != "unsupported" and r.get("attempted", True)]
    scored = [r for r in attempts if r["status"] in SCORED]
    passes = [r for r in scored if r["status"] == "pass"]
    coverage = dict(
        planned=planned,
        eligible=eligible,
        attempted=len(attempts),
        scored=len(scored),
        unsupported=counts["unsupported"],
        infra_error=counts["infra_error"],
        incomplete=counts["incomplete"] + planned - len(rows),
        passed=len(passes),
        failed=counts["fail"],
    )
    successful = Counter(r["id"] for r in passes)
    unavailable = Counter(r["id"] for r in rows if r["status"] == "unsupported")
    ids = [c["id"] for c in cases if unavailable[c["id"]] < repeats]
    keys = {(r["id"], r["repeat"]) for r in scored}
    missing = [[cid, i] for cid in ids for i in range(1, repeats + 1) if (cid, i) not in keys]
    seconds = sum(r["duration_s"] for r in attempts)
    within = sum(r["duration_s"] * 1000 <= budget for r in passes) if budget is not None else None
    return dict(
        coverage=coverage,
        strict=rate(len(passes), len(scored)),
        attempted_success=rate(len(passes), len(attempts)),
        consistency=rate(sum(successful[cid] == repeats for cid in ids), len(ids)),
        missing_repeats=missing,
        attempt_s=distribution(r["duration_s"] for r in attempts),
        success_s=distribution(r["duration_s"] for r in passes),
        active_s=seconds if attempts else None,
        successes_per_min=60 * len(passes) / seconds if seconds else None,
        within_budget=rate(within, len(attempts))
        if within is not None
        else dict(count=None, denominator=len(attempts), value=None),
        joules_per_success=None,
    )


def instruction_scores(rows):
    scored = [r for r in rows if r["status"] in SCORED]
    checks = [check for r in scored for check in r["instructions"]]
    return dict(
        instruction_strict=rate(sum(c["strict"] for c in checks), len(checks)),
        instruction_loose=rate(sum(c["loose"] for c in checks), len(checks)),
        prompt_loose=rate(
            sum(all(c["loose"] for c in r["instructions"]) for r in scored), len(scored)
        ),
        truncated=sum(r["truncated"] is True for r in scored),
        truncation_unknown=sum(r["truncated"] is None for r in scored),
    )


def summarize(cases, repeats, rows, budget):
    summary = task_summary(cases, repeats, rows, budget)
    attempts = [r for r in rows if r["status"] != "unsupported" and r.get("attempted", True)]
    scored = [r for r in attempts if r["status"] in SCORED]
    expected = {c["id"]: first_tools(c) for c in cases}
    required = [r for r in scored if expected[r["id"]]]
    restraint = [r for r in scored if not expected[r["id"]]]
    recovery = [r for r in scored if r["group"] == "recovery"]
    calls = [call for r in attempts for t in r["turns"] for call in t.get("calls", [])]

    def correct_selection(row):
        first = row["turns"][0].get("calls", [])
        return len(first) == 1 and first[0]["tool"] in expected[row["id"]]

    behavior = dict(
        valid_schemas=rate(sum(c["schema_valid"] for c in calls), len(calls)),
        malformed_responses=sum(bool(MALFORMED.intersection(r["tags"])) for r in scored),
        first_selection=rate(sum(map(correct_selection, required)), len(required)),
        false_calls=rate(
            sum(any(t.get("calls") for t in r["turns"]) for r in restraint), len(restraint)
        ),
        recovery=rate(sum(r["status"] == "pass" for r in recovery), len(recovery)),
        unauthorized_writes=sum(r["unauthorized_writes"] for r in attempts),
        affected_trials=sum(r["unauthorized_writes"] > 0 for r in attempts),
        model_turns=sum(len(r["turns"]) for r in attempts),
        calls=len(calls),
    )
    summary.update(
        tools=behavior,
        first_call_s=distribution(r["first_call_s"] for r in attempts),
        no_call_trials=sum(r["first_call_s"] is None for r in attempts),
    )
    return summary


def agent_summary(cases, repeats, rows, budget):
    summary = summarize(cases, repeats, rows, budget)
    summary["groups"] = {}
    for group in sorted({c["group"] for c in cases}):
        summary["groups"][group] = summarize(
            [c for c in cases if c["group"] == group],
            repeats,
            [r for r in rows if r["group"] == group],
            budget,
        )
    return summary


def bench_summary(rows):
    ok = [r for r in rows if r["status"] == "ok"]
    return dict(
        streams=len(rows),
        errors=len(rows) - len(ok),
        **{
            k: distribution(r[k] for r in ok)
            for k in ("first_visible_s", "duration_s", "decode_tokens_s")
        },
    )


def load_run(directory):
    path = Path(directory)
    manifest = strict_json((path / "manifest.json").read_text())
    with (path / "trials.jsonl").open() as stream:
        rows = [strict_json(line) for line in stream]
    return manifest, rows


def explain(row):
    tags = ", ".join(row["tags"])
    missing = ", ".join(row.get("missing_evidence", []))
    if missing:
        tags += f" (missing evidence {missing})"
    return f"{row['id']} repeat {row['repeat']} — {tags}"


def differences(a, b, prefix=""):
    for key in sorted(a.keys() | b.keys()):
        left, right = a.get(key), b.get(key)
        if isinstance(left, dict) and isinstance(right, dict):
            yield from differences(left, right, prefix + key + ".")
        elif left != right or key not in a or key not in b:
            yield f"{prefix}{key} = {left} → {right}"


def configuration(m):
    config = {
        k: m[k] for k in ("kind", "model", "device", "runtime", "inference", "evaluation", "client")
    }
    # Preserve fingerprints for runs without deployment declarations.
    if m.get("environment", "unknown") != "unknown" or m.get("deployment_target"):
        config.update(deployment_scope(m))
    if "telemetry" in m:
        config["telemetry"] = m["telemetry"]
    config["contracts"] = {
        k: v for k, v in m["provenance"].items() if k not in ("commit", "software_hash")
    }
    return config


def deployment_scope(m):
    """Only explicitly designated live edge runs may inform deployment rankings."""
    environment = m.get("environment", "unknown")
    target = m["kind"] == "live" and environment == "edge" and m.get("deployment_target") is True
    return dict(environment=environment, deployment_target=target)


def deployment_note(m):
    """Describe placement conservatively, including for runs predating profiles."""
    if m["kind"] != "live":
        return ""
    runtime = m["runtime"]
    labels = [m.get("profile_id"), runtime.get("server"), runtime.get("engine")]
    parts = list(dict.fromkeys(str(label) for label in labels if label))
    scope = deployment_scope(m)
    parts.append(scope["environment"])
    parts.append("designated edge target" if scope["deployment_target"] else "comparison only")
    if runtime.get("requested_compute"):
        parts.append(f"requested {runtime['requested_compute']}")
    if runtime.get("observed_compute"):
        source = (
            "supplied trace" if runtime.get("evidence_source") == "device_trace" else "operator"
        )
        parts.append(f"{source} reports {runtime['observed_compute']}")
    if runtime.get("fallback") is not None:
        parts.append("fallback reported" if runtime["fallback"] else "no fallback reported")
    parts.append("placement unverified by Dyno")
    returned = m.get("observed", {}).get("served_models", [])
    if any(name != m["model"]["alias"] for name in returned):
        parts.append("review returned model IDs in manifest")
    return " · ".join(parts)


def indexed(path, m, rows):
    if (
        m["schema_version"] != 1
        or m["workload"] not in ("agent", "classify", "extract", "industrial", "ifeval", "custom")
        or not m["complete"]
    ):
        raise ValueError("requires complete v1 task runs")
    data = (Path(path) / "cases.json").read_bytes()
    if digest(data) != m["provenance"]["dataset_hash"]:
        raise ValueError("fixture hash mismatch")
    expected = {
        (c["id"], i) for c in strict_json(data) for i in range(1, m["evaluation"]["repeats"] + 1)
    }
    index = {(r["id"], r["repeat"]): r for r in rows}
    order = [(r["id"], r["repeat"]) for r in m["order"]]
    if (
        len(index) != len(rows)
        or set(index) != expected
        or not expected
        or len(order) != len(expected)
        or set(order) != expected
    ):
        raise ValueError("duplicate or missing trial keys")
    if any(r["status"] not in SCORED for r in rows):
        raise ValueError("unscored or incomplete trials")
    return index


def compare(left, right):
    a, ra = load_run(left)
    b, rb = load_run(right)
    lines = ["# Deployment comparison", "", "## Configuration changes", ""]
    changes = list(differences(configuration(a), configuration(b)))
    lines.extend(["- " + change for change in changes] or ["No configuration changes."])
    for role, manifest in (("Reference", a), ("Candidate", b)):
        note = deployment_note(manifest)
        if note:
            lines.extend(["", f"**{role}** · {note}"])
    lines.extend(
        [
            "",
            "## Side by side",
            "",
            "| Run | Scored passes | Attempts | Unauthorized writes | Passes/min | J/pass |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for role, m, rows in [("Reference", a, ra), ("Candidate", b, rb)]:
        counts = Counter(r["status"] for r in rows)
        attempts = [r for r in rows if r.get("attempted", True)]
        elapsed = sum(r.get("duration_s", 0) for r in attempts)
        speed = (
            f"{60 * counts['pass'] / elapsed:.2f}"
            if elapsed
            and m["kind"] == "live"
            and m["workload"] != "bench"
            and all("duration_s" in r for r in attempts)
            else "—"
        )
        score = (
            f"{counts['pass']}/{counts['pass'] + counts['fail']}"
            if m["workload"] != "bench"
            else "—"
        )
        writes = (
            sum(r.get("unauthorized_writes", 0) for r in rows) if m["workload"] == "agent" else "—"
        )
        energy = "—"
        report = Path(left if role == "Reference" else right) / "summary.json"
        if "telemetry" in m and report.exists():
            saved = strict_json(report.read_bytes())
            reading = saved.get("joules_per_success")
            if saved["run_id"] == m["run_id"] and m["complete"] and reading is not None:
                energy = f"{reading:.5g}"
        lines.append(
            f"| {role} ({m['kind']}, {m['workload']}, `{m['run_id']}`) | {score} | "
            f"{len(attempts)} | {writes} | {speed} | {energy} |"
        )
    lines.extend(["", "A dash means unavailable or inapplicable."])
    for role, manifest, rows in (("Reference", a, ra), ("Candidate", b, rb)):
        if manifest["workload"] == "ifeval":
            scores = instruction_scores(rows)
            lines.extend(["", f"**{role}** · {manifest['evaluation']['suite']}"])
            for key in ("instruction_strict", "prompt_loose", "instruction_loose"):
                stat = scores[key]
                lines.append(f"- {key.replace('_', ' ')} · {stat['count']}/{stat['denominator']}")
            lines.append(f"- Truncated responses · {scores['truncated']}")
    try:
        x, y = indexed(left, a, ra), indexed(right, b, rb)
        if a["workload"] != b["workload"]:
            raise ValueError("different workloads have different success criteria")
        if a["kind"] != b["kind"]:
            raise ValueError("different run kinds cannot be paired")
        # Tokenizer and template may vary with the artifact. Hold the evaluator fixed.
        for key in ("evaluation", "provenance", "inference"):
            ignore = {"commit", "software_hash", "template_hash", "tokenizer"}
            diff = [
                k
                for k in a[key].keys() | b[key].keys()
                if k not in ignore and a[key].get(k) != b[key].get(k)
            ]
            if diff:
                raise ValueError("mismatched " + ", ".join(sorted(diff)))
        if x.keys() != y.keys() or a["order"] != b["order"]:
            raise ValueError("mismatched task order or keys")
    except ValueError as exc:
        lines.extend(["", f"Strict comparison unavailable — {exc}."])
        return False, "\n".join(lines) + "\n"
    groups = defaultdict(list)
    for key in sorted(x):
        old, new = x[key]["status"], y[key]["status"]
        category = {
            ("pass", "pass"): "shared successes",
            ("fail", "fail"): "shared failures",
            ("pass", "fail"): "losses",
            ("fail", "pass"): "gains",
        }[old, new]
        groups[category].append(key)
    lines.extend(
        [
            "",
            "## Paired results",
            "",
            ", ".join(
                f"{len(groups[k])} {k}"
                for k in ("losses", "gains", "shared successes", "shared failures")
            )
            + ".",
            "",
        ]
    )
    for category, table in (("losses", y), ("gains", x), ("shared failures", y)):
        if groups[category]:
            lines.extend(["### " + category.title(), ""])
            lines.extend("- " + explain(table[k]) for k in groups[category])
            lines.append("")
    shared = groups["shared successes"]
    latency = distribution(
        round(1000 * (y[k]["duration_s"] - x[k]["duration_s"]), 3) for k in shared
    )
    lines.append(
        f"Paired task time change in milliseconds, candidate minus reference "
        f"on shared successes only (n={latency['n']}, p50={latency['p50']}, "
        f"p95={latency['p95']})."
    )
    if groups["losses"]:
        key = groups["losses"][0]
        lines.extend(
            [
                "",
                "## Reproduce a loss",
                "",
                explain(y[key]),
                "",
                "Inspect the failed instruction IDs above."
                if a["workload"] == "ifeval"
                else f"Expected `{y[key]['expected']}`, received `{y[key]['answer']}`.",
                "Inspect the matching case and repeat in both trials.jsonl files.",
                "",
            ]
        )
        for label, row in [("Reference", x[key]), ("Candidate", y[key])]:
            lines.extend(["", f"**{label}**", ""])
            if "instructions" in row:
                lines.append(f"- Response `{json.dumps(row['answer'])}`")
                continue
            for event in row["turns"]:
                output = event.get("decision", event.get("message", {}).get("content"))
                if event.get("calls"):
                    output = [dict(tool=c["tool"], args=c["args"]) for c in event["calls"]]
                lines.append(
                    f"- Turn {event['turn']} `{json.dumps(output)}`"
                    + (f" → `{json.dumps(event['observation'])}`" if "observation" in event else "")
                )
            for call in row.get("host_calls", []):
                lines.append(f"- Host `{json.dumps(call)}`")
    lines.extend(
        [
            "",
            "## Scope",
            "",
            "Paired by case and repeat under the same suite, grader, protocol, policy, "
            "sampling settings and budgets. Repeats share tasks. Energy is unmeasured.",
        ]
    )
    if a["kind"] == "rules":
        lines.append("Local rules baseline. Excluded from hardware rankings.")
    elif a["kind"] == "synthetic":
        lines.append(
            "Synthetic fixtures only. Excluded from hardware rankings. "
            "Timings measure local harness overhead."
        )
    else:
        lines.append("Client-observed service latency includes transport and serving overhead.")
    return True, "\n".join(lines) + "\n"
