"""Rebuild a private, flat CSV index from finalized v1 runs."""

import csv
import math
import os
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from dyno.lab import Invalid, require, strict_json
from dyno.results import (
    SCORED,
    bench_summary,
    deployment_scope,
    digest,
    distribution,
    fingerprint,
    instruction_scores,
    load_run,
    rate,
)

LEGACY_FIELDS = (
    "run_id experiment_id profile_id fingerprint started_utc kind "
    "model artifact_sha256 quantization target server engine interface "
    "requested_compute observed_compute evidence_source "
    "workload suite split grader protocol budget_ms repeats "
    "planned attempted scored passed infra_error unsupported strict_rate on_time_passes "
    "task_p50_ms task_p95_ms "
    "streams stream_errors first_visible_n first_visible_p50_ms decode_n decode_p50_tokens_s"
).split()
IFEVAL_FIELDS = (
    LEGACY_FIELDS
    + (
        "instructions_scored instructions_passed instruction_strict_rate "
        "prompt_loose_rate instruction_loose_rate truncated truncation_unknown"
    ).split()
)
FIELDS = IFEVAL_FIELDS + ["environment", "deployment_target"]
ARTIFACTS = {"manifest.json", "trials.jsonl", "summary.json"}


def cell(value):
    if isinstance(value, str):
        require("\0" not in value, "invalid text field")
        value.encode("utf-8")  # Reject malformed Unicode before replacing an existing index.
        if re.search(r"(?i)https?://|\bbearer\s+", value):
            return "[redacted]"
        # CSV quoting alone does not stop spreadsheets evaluating a formula.
        if re.match(r"^[\s\ufeff]*[=+@\-＝＋＠－\t\r\n]", value):
            return "'" + value
    else:
        require(
            value is None or (type(value) in (float, int) and math.isfinite(value)),
            "invalid CSV field",
        )
    return value


def target_label(manifest):
    if manifest["kind"] != "live":
        return "local"
    target = manifest["device"]["target"]
    require(isinstance(target, str) and target.strip(), "missing target")
    host = manifest.get("client", {}).get("host")
    # Standalone configs often used an SSH hostname as the device identifier.
    if (
        not manifest.get("profile_id")
        or target == host
        or not re.fullmatch(r"[A-Za-z0-9_-]+", target)
    ):
        return "device-" + digest(target.encode())[:12]
    return target


def milliseconds(seconds):
    return seconds * 1000 if seconds is not None else None


def check_fields(saved, expected):
    for key, value in expected.items():
        require(
            key in saved and saved[key] == value and type(saved[key]) is not bool,
            f"summary disagrees with trials ({key})",
        )


def task_metrics(summary, trials, budget):
    counts = Counter(t["status"] for t in trials)
    attempts = [t for t in trials if t["status"] != "unsupported"]
    passed = counts["pass"]
    scored = passed + counts["fail"]
    coverage = dict(
        planned=len(trials),
        attempted=len(attempts),
        scored=scored,
        passed=passed,
        infra_error=counts["infra_error"],
        unsupported=counts["unsupported"],
    )
    check_fields(
        summary["coverage"],
        dict(coverage, failed=counts["fail"], incomplete=0, eligible=len(attempts)),
    )
    check_fields(summary["strict"], rate(passed, scored))
    latency = distribution(t["duration_s"] for t in attempts)
    check_fields(summary["attempt_s"], latency)
    on_time = None
    if budget is not None:
        require(type(budget) in (float, int) and budget > 0, "invalid budget")
        on_time = sum(
            t["status"] == "pass" and milliseconds(t["duration_s"]) <= budget for t in attempts
        )
        check_fields(summary["within_budget"], rate(on_time, len(attempts)))
    return dict(
        coverage,
        strict_rate=summary["strict"]["value"],
        on_time_passes=on_time,
        task_p50_ms=milliseconds(latency["p50"]),
        task_p95_ms=milliseconds(latency["p95"]),
    )


def stream_metrics(summary, trials):
    measured = bench_summary(trials)
    check_fields(summary, measured)
    first, decode = measured["first_visible_s"], measured["decode_tokens_s"]
    return dict(
        streams=measured["streams"],
        stream_errors=measured["errors"],
        first_visible_n=first["n"],
        first_visible_p50_ms=milliseconds(first["p50"]),
        decode_n=decode["n"],
        decode_p50_tokens_s=decode["p50"],
    )


def check_trials(path, m, trials, bench):
    repeats = m["evaluation"]["repeats"]
    require(type(repeats) is int and repeats > 0, "invalid repeats")
    if bench:
        ids = {"stream"}
        statuses = {"ok", "infra_error", "unsupported"}
    else:
        data = (path / "cases.json").read_bytes()
        require(digest(data) == m["provenance"]["dataset_hash"], "fixture hash mismatch")
        cases = strict_json(data)
        ids = {case["id"] for case in cases}
        require(len(ids) == len(cases), "duplicate case IDs")
        if m["workload"] == "ifeval":
            instructions = {case["id"]: case["instruction_id_list"] for case in cases}
        statuses = {"pass", "fail", "infra_error", "unsupported"}
    require(
        trials and len(trials) == len(ids) * repeats == len(m["order"]), "missing or extra trials"
    )
    seen = set()
    for planned, trial in zip(m["order"], trials):
        key = trial["id"], trial["repeat"]
        require(
            key == (planned["id"], planned["repeat"])
            and key not in seen
            and key[0] in ids
            and type(key[1]) is int
            and 1 <= key[1] <= repeats,
            "invalid or duplicate trial key",
        )
        seen.add(key)
        status = trial["status"]
        require(status in statuses, "invalid trial status")
        if m["workload"] == "ifeval" and status in SCORED:
            checks = trial["instructions"]
            require(
                [c["id"] for c in checks] == instructions[key[0]]
                and checks
                and all(type(c[k]) is bool for c in checks for k in ("strict", "loose"))
                and (status == "pass") == all(c["strict"] for c in checks)
                and (trial["truncated"] is None or type(trial["truncated"]) is bool),
                "invalid instruction results",
            )
        require(trial.get("attempted", True) is (status != "unsupported"), "invalid attempt flag")
        if status == "unsupported":
            continue
        times = [trial["duration_s"]]
        if status == "ok":
            times.append(trial["first_visible_s"])
            if trial["decode_tokens_s"] is not None:
                times.append(trial["decode_tokens_s"])
        require(all(type(t) in (int, float) and t >= 0 for t in times), "invalid measurement")


def history_row(path, m, summary, trials):
    require(type(m["schema_version"]) is int and m["schema_version"] == 1, "unsupported run schema")
    require(summary["complete"] is True, "incomplete run")
    require(m["run_id"] == summary["run_id"], "manifest and summary run IDs differ")
    require(m["kind"] in ("synthetic", "rules", "live", "sdk"), "unknown run kind")
    require(
        m["workload"]
        in ("agent", "classify", "extract", "industrial", "bench", "ifeval", "custom"),
        "unknown workload",
    )
    require((m["kind"] == "sdk") == (m["workload"] == "custom"), "invalid SDK run")
    for key in ("kind", "workload", "experiment_id", "profile_id"):
        if key in summary:
            require(m.get(key) == summary[key], f"manifest and summary disagree ({key})")
    try:
        started = datetime.fromisoformat(m["started"].replace("Z", "+00:00"))
    except ValueError:
        raise Invalid("invalid start time") from None
    require(started.tzinfo is not None, "missing time zone")
    model, runtime, evaluation = m["model"], m["runtime"], m["evaluation"]
    bench = m["workload"] == "bench"
    check_trials(path, m, trials, bench)
    scope = deployment_scope(m)
    row = dict(
        environment=scope["environment"],
        deployment_target=str(scope["deployment_target"]).lower(),
        run_id=m["run_id"],
        experiment_id=m.get("experiment_id"),
        profile_id=m.get("profile_id"),
        fingerprint=m["fingerprint"],
        started_utc=started.astimezone(timezone.utc).isoformat(timespec="microseconds"),
        kind=m["kind"],
        model=model.get("name") or model["alias"],
        artifact_sha256=model.get("artifact_sha256"),
        quantization=model.get("quantization"),
        target=target_label(m),
        server=runtime.get("server"),
        engine=runtime.get("engine"),
        interface=runtime["interface"],
        requested_compute=runtime.get("requested_compute"),
        observed_compute=runtime.get("observed_compute"),
        evidence_source=runtime.get("evidence_source"),
        workload=m["workload"],
        protocol=m["inference"]["protocol"],
        repeats=evaluation["repeats"],
    )
    if bench:
        row.update(stream_metrics(summary, trials))
    else:
        row.update({key: evaluation.get(key) for key in ("suite", "split", "grader", "budget_ms")})
        row.update(task_metrics(summary, trials, row["budget_ms"]))
        if m["workload"] == "ifeval":
            scores = instruction_scores(trials)
            check_fields(summary, scores)
            row.update(
                instructions_scored=scores["instruction_strict"]["denominator"],
                instructions_passed=scores["instruction_strict"]["count"],
                instruction_strict_rate=scores["instruction_strict"]["value"],
                prompt_loose_rate=scores["prompt_loose"]["value"],
                instruction_loose_rate=scores["instruction_loose"]["value"],
                truncated=scores["truncated"],
                truncation_unknown=scores["truncation_unknown"],
            )
    return {k: cell(v) for k, v in row.items()}


def write_csv(output, rows):
    if output.suffix.lower() != ".csv":
        raise ValueError("choose a .csv output path")
    if output.exists():
        with output.open("rb") as existing:
            headers = [
                ",".join(fields).encode("ascii")
                for fields in (FIELDS, IFEVAL_FIELDS, LEGACY_FIELDS)
            ]
            if existing.readline(len(headers[0]) + 2).rstrip(b"\r\n") not in headers:
                raise ValueError("refusing to replace a file without a Dyno CSV header")
    output.parent.mkdir(parents=True, exist_ok=True)
    file = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=output.parent, delete=False
    )
    temp = Path(file.name)
    try:
        with file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)


def run_folders(root):
    def fail(error):
        raise error

    for path, dirs, files in os.walk(root, onerror=fail):
        dirs.sort()
        if ARTIFACTS.intersection(files):
            yield Path(path)


def collect(directory, warn, enrich=None):
    """Index each distinct run once. Never choose between conflicting copies."""
    root = Path(directory)
    if not root.is_dir():
        raise ValueError("expected a run or directory of runs")
    rows, seen = {}, {}
    skipped = duplicates = 0
    for path in run_folders(root):
        try:
            m, trials = load_run(path)
            require(m["complete"] is True, "incomplete run")
            summary = strict_json((path / "summary.json").read_bytes())
            run_id = m["run_id"]
            require(isinstance(run_id, str) and run_id.strip(), "missing run ID")
            signature = fingerprint([m, summary, trials])
            previous, source = seen.setdefault(run_id, (signature, path))
            if previous != signature:
                raise ValueError(
                    f"conflicting copies of a run in {source.relative_to(root)} and {path.relative_to(root)}"
                )
            row = history_row(path, m, summary, trials)
            if enrich:
                row.update(enrich(m, summary, trials))
        except (
            OSError,
            Invalid,
            UnicodeError,
            KeyError,
            TypeError,
            AttributeError,
            OverflowError,
        ) as error:
            skipped += 1
            reason = str(error) if isinstance(error, Invalid) else "missing or malformed run data"
            warn(f"Skipped {path.relative_to(root)} · {reason}")
            continue
        if run_id in rows:
            duplicates += 1
        rows[run_id] = row
    if not rows:
        raise ValueError("no valid finalized runs, output unchanged")
    ordered = sorted(rows.values(), key=lambda row: (row["started_utc"], row["run_id"]))
    return ordered, skipped, duplicates


def export(directory, output, warn):
    ordered, skipped, duplicates = collect(directory, warn)
    write_csv(Path(output), ordered)
    return len(ordered), skipped, duplicates
