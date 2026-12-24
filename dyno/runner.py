"""Select cases, run serial trials and persist the evidence."""

import json
import platform
import random
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from datetime import datetime, timezone
from pathlib import Path

from dyno import __version__, hybrid, ifeval, industrial, lab, protocol, technician
from dyno.backends.scripted import Scripted
from dyno.backends.transport import doctor
from dyno.config import DEFAULTS, METADATA, ROOT, SINGLE, settings
from dyno.config import TECHNICIAN_CASES as TECHNICIAN_CASES
from dyno.config import resolve as resolve
from dyno.protocol import ServiceError, trial
from dyno.report import render
from dyno.results import (
    agent_summary,
    bench_summary,
    compare,
    configuration,
    digest,
    distribution,
    fingerprint,
    instruction_scores,
    task_summary,
)
from dyno.telemetry.linux import Sensors
from dyno.telemetry.memory import RSS

BENCH = "Write the integers 1 through 500 in order, separated by spaces."


PLANT_WARMUP = dict(
    id="warmup",
    group="warmup",
    prompt="Report the motor speed of ZX-000 in RPM.",
    expected=dict(action="speed", target="ZX-000"),
)


def industrial_cases(opts):
    cases = industrial.load(opts["cases"], opts["split"])
    if opts["warmups"] and any(c["prompt"] == PLANT_WARMUP["prompt"] for c in cases):
        raise ValueError("industrial warm-up overlaps a scored prompt, use zero warmups")
    return cases


def stream_prompt(opts):
    if opts.get("prompt_size", "short") == "short":
        return BENCH
    return (
        "Ignore these sample records.\n"
        + "".join(f"Station {i:03}: load {(i * 13) % 103}, state nominal.\n" for i in range(256))
        + BENCH
    )


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def manifest(opts, metadata, cases, order, synthetic, bench):
    mode = "streaming" if bench else opts["mode"]
    workload = "bench" if bench else opts.get("workload", "agent")
    if workload == "ifeval":
        mode = "text"
    single = workload in SINGLE
    rules = opts.get("rules", False)
    model = dict(metadata["model"], alias=opts["model"])
    device = dict(metadata["device"], target=opts["target"])
    runtime = metadata["runtime"].copy()
    # Leave the original v1 fingerprint unchanged for configurations without new fields.
    if model.get("name") is None:
        model.pop("name", None)
    for key in ("server", "engine", "fallback", "evidence_source", "evidence_scope"):
        if runtime.get(key) is None:
            runtime.pop(key, None)
    if single:
        mode = runtime["interface"] + "-" + workload
        if opts.get("hybrid"):
            mode = "hybrid-" + mode
    if synthetic:
        runtime.update(interface="fixture", backend="scripted", packaging="source")
    inference = dict(metadata["inference"], protocol=mode, parser=mode + "-v1", **settings(opts))
    if single and runtime["interface"] != "chat-completions":
        inference = dict(protocol=mode, parser=mode + "-v1", concurrency=1)
    evaluation = dict(
        repeats=opts["repeat"], warmups=opts["warmups"], request_timeout_s=opts["timeout"]
    )
    if bench:
        evaluation.update(
            prompt=stream_prompt(opts),
            prompt_size=opts.get("prompt_size", "short"),
            start_state="cold-declared"
            if opts.get("cold")
            else "warmed"
            if opts["warmups"]
            else "unknown",
            expected_prompt_tokens=opts.get("expected_prompt_tokens"),
        )
    else:
        evaluation.update(
            suite=lab.SUITE,
            grader=lab.GRADER,
            split=opts["split"],
            budget_ms=opts["budget_ms"],
            max_turns=opts["max_turns"],
            order_seed=opts["order_seed"],
        )
        if opts.get("suite") == "technician":
            evaluation.update(suite=technician.SUITE)
        if single:
            evaluation.update(max_turns=1, grader="technician-v1")
    prov = dict(
        commit=None,
        dataset_hash=digest(cases) if cases else None,
        software_hash=fingerprint(
            {
                p.relative_to(ROOT).as_posix(): digest(p.read_bytes())
                for p in sorted(ROOT.rglob("*.py"))
                if "tests" not in p.relative_to(ROOT).parts
            }
        ),
    )
    if workload == "ifeval":
        contract, hashes = ifeval.contract(opts["split"])
        evaluation.update(contract)
        prov.update(hashes)
    else:
        prov.update(
            grader_hash=fingerprint(
                [digest((ROOT / f).read_bytes()) for f in ("lab.py", "grading.py")]
            ),
            policy_hash=fingerprint(protocol.conversation("", mode)),
            tool_schema_hash=fingerprint(protocol.TOOLS),
            protocol_hash=digest((ROOT / "protocol.py").read_bytes()),
        )
    if opts.get("suite") == "technician" and not bench:
        prov["technician_hash"] = digest((ROOT / "technician.py").read_bytes())
        if single:
            policy = (
                technician.chat_policy(workload)
                if runtime["interface"] == "chat-completions"
                else technician.questions(workload)
            )
            prov.update(
                policy_hash=fingerprint(policy),
                tool_schema_hash=None,
                protocol_hash=prov["technician_hash"],
            )
        else:
            prov["policy_hash"] = fingerprint(protocol.conversation(technician.AGENT_POLICY, mode))
    if workload == "industrial":
        evaluation.update(suite=industrial.SUITE, grader=industrial.SUITE)
        if opts["warmups"]:
            evaluation["warmup_prompt_hash"] = fingerprint(PLANT_WARMUP["prompt"])
        policy = (
            industrial.CHAT if runtime["interface"] == "chat-completions" else industrial.QUESTIONS
        )
        code = digest((ROOT / "industrial.py").read_bytes())
        prov.update(
            grader_hash=code,
            protocol_hash=code,
            policy_hash=fingerprint(policy),
            tool_schema_hash=None,
        )
    m = dict(
        schema_version=1,
        run_id=uuid.uuid4().hex,
        experiment_id=opts.get("experiment_id"),
        profile_id=opts.get("profile_id"),
        environment=opts.get("environment", "unknown"),
        deployment_target=opts.get("deployment_target", False),
        started=now(),
        finished=None,
        complete=False,
        kind="synthetic" if synthetic else "rules" if rules else "live",
        workload=workload,
        model=model,
        device=device,
        runtime=runtime,
        inference=inference,
        evaluation=evaluation,
        order=order,
        provenance=prov,
        client=dict(
            dyno=__version__,
            host=platform.node(),
            os=platform.platform(),
            python=platform.python_version(),
            transport="in-process" if synthetic or rules else opts["url"].split(":")[0],
        ),
        declared=metadata["capabilities"].copy(),
        capabilities={},
        observed=dict(settings_honored=None, served_models=[]),
        warmups=[],
        rss_pid=opts["pid"],
    )
    if synthetic:
        if workload == "ifeval":
            m["declared"]["text"] = "supported"
        else:
            m["declared"].update(native="supported", json="supported")
    if single:
        m["decision_contract"] = policy
        m["declared"][mode] = (
            m["declared"]["decision"] if runtime["interface"] == "systemone" else "unknown"
        )
    if opts.get("hybrid"):
        m["routing_policy"] = (
            "industrial-v1 selective"
            if workload == "industrial"
            else f"rules with {runtime['interface']} on multiple targets"
        )
        prov["routing_hash"] = (
            prov["grader_hash"]
            if workload == "industrial"
            else digest((ROOT / "hybrid.py").read_bytes())
        )
    m["fingerprint"] = fingerprint(configuration(m))
    return m


def stream_trial(backend, opts):
    backend.reset()
    start = time.monotonic()
    try:
        return dict(
            status="ok",
            **backend.stream([dict(role="user", content=stream_prompt(opts))], settings(opts)),
        )
    except ServiceError as exc:
        return dict(
            status="infra_error",
            error=exc.tag,
            duration_s=time.monotonic() - start,
            capability=exc.status,
        )


def execute(opts, metadata, backend):
    synthetic = isinstance(backend, Scripted)
    local = synthetic or isinstance(backend, technician.Rules)
    workload = opts.get("workload", "agent")
    single = workload in SINGLE
    bench = opts["command"] == "bench"
    text = workload == "ifeval"
    if workload == "industrial":
        cases = industrial_cases(opts)
    elif text:
        cases, score = ifeval.load(opts["split"])
    elif bench:
        cases = []
    else:
        cases = [c for c in lab.load_cases(opts["cases"]) if c["split"] == opts["split"]]
    if not bench and not cases:
        raise ValueError("empty split")
    if opts.get("suite") == "technician":
        for case in cases:
            technician.expected_plan(case)
    order = []
    rng = random.Random(opts["order_seed"])
    for i in range(1, opts["repeat"] + 1):
        batch = [dict(id=c["id"], repeat=i) for c in cases]
        rng.shuffle(batch)
        order.extend(batch or [dict(id="stream", repeat=i)])
    data = (json.dumps(cases, indent=2) + "\n").encode() if cases else None
    m = manifest(opts, metadata, data, order, synthetic, bench)

    def safe(obj):
        return obj if local else backend.clean(obj)

    sensors = Sensors(opts.get("telemetry"))
    if sensors.config:
        m["telemetry"] = sensors.config
        m["fingerprint"] = fingerprint(configuration(m))
    path = Path(opts["out"])
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    if data:
        (path / "cases.json").write_bytes(data)

    def save():
        if not local:
            m["observed"].update(backend.observations())
        write(path / "manifest.json", safe(m))

    save()
    rows = []
    lookup = {c["id"]: c for c in cases}
    mode = m["inference"]["protocol"]
    rss = RSS(opts["pid"])

    def run_one(case):
        if bench:
            return stream_trial(backend, opts)
        if text:
            return ifeval.trial(backend, case, settings(opts), score)
        if workload == "industrial":
            return industrial.trial(backend, case, settings(opts), opts.get("hybrid", False))
        if opts.get("hybrid"):
            return hybrid.trial(backend, case, settings(opts))
        if single:
            return technician.trial(backend, case, workload, settings(opts))
        if opts.get("suite") == "technician":
            case = dict(case, prompt=technician.AGENT_POLICY + "\nRequest: " + case["prompt"])
        return trial(backend, case, mode, settings(opts), opts["max_turns"])

    with (path / "trials.jsonl").open("x") as ledger:
        if m["declared"][mode] == "unsupported":
            probe = dict(status="unknown", reason="declared unsupported, probe skipped")
        elif synthetic:
            probe = dict(status="supported", reason="scripted fixture")
        elif bench or single or text:
            probe = dict(status="unknown")
        else:
            probe = doctor(backend, mode, settings(opts))
        m["capabilities"][mode] = probe
        save()
        ineligible = m["declared"][mode] == "unsupported" or probe["status"] == "unsupported"
        if not ineligible:
            for _ in range(opts["warmups"]):
                if workload == "industrial":
                    result = industrial.trial(backend, PLANT_WARMUP, settings(opts), False)
                elif opts.get("hybrid"):
                    # Warm the service even if the first measured case would stay local.
                    result = technician.trial(backend, cases[0], workload, settings(opts))
                    result["consulted"] = True
                else:
                    result = run_one(None if bench else cases[0])
                m["warmups"].append(result)
                if text:
                    probe.update(
                        status="integration_error"
                        if result["status"] == "infra_error"
                        else "supported",
                        reason="unscored text warm-up",
                    )
                if single:
                    probe.update(
                        status="supported"
                        if result.get("plan")
                        else "integration_error"
                        if result["status"] == "infra_error"
                        else "unknown",
                        reason="unscored warm-up",
                    )
                if bench:
                    probe.update(
                        status="supported" if result["status"] == "ok" else result["capability"],
                        reason=result.get("error"),
                    )
                save()
                if probe["status"] == "unsupported":
                    ineligible = True
                    break
        rss.start()
        sensors.start()
        batch_start = time.monotonic()

        def parallel_stream(key):
            client = copy(backend)
            client.observed = set()
            start = now()
            row = stream_trial(client, opts)
            row.update(key, started=start, finished=now())
            return row, client.observed

        try:
            parallel = bench and not ineligible and opts.get("concurrency", 1) > 1
            if parallel:
                with ThreadPoolExecutor(max_workers=opts["concurrency"]) as pool:
                    for row, observed in pool.map(parallel_stream, order):
                        backend.observed.update(observed)
                        ledger.write(json.dumps(safe(row), allow_nan=False) + "\n")
                        ledger.flush()
                        rows.append(row)
                if any(r["status"] == "ok" for r in rows):
                    probe.update(status="supported", reason="completed stream")
            for key in [] if rows else order:
                case = lookup.get(key["id"])
                started = now()
                try:
                    if ineligible:
                        row = dict(
                            status="unsupported",
                            attempted=False,
                            tags=[probe["reason"]],
                            group=case["group"] if case else None,
                        )
                    else:
                        row = run_one(case)
                        if text and row["status"] in ("pass", "fail"):
                            probe.update(status="supported", reason="completed text request")
                        if bench and row["status"] == "ok":
                            probe.update(status="supported", reason="completed stream")
                        elif bench and row.get("capability") == "unsupported":
                            ineligible = True
                            probe.update(status="unsupported", reason=row["error"])
                except KeyboardInterrupt:
                    row = dict(status="incomplete", tags=["interrupted"])
                row.update(key, started=started, finished=now())
                ledger.write(json.dumps(safe(row), allow_nan=False) + "\n")
                ledger.flush()
                rows.append(row)
                if row["status"] == "incomplete":
                    raise KeyboardInterrupt
        finally:
            elapsed = time.monotonic() - batch_start
            energy = sensors.stop()
            memory = rss.stop()
    if bench:
        summary = bench_summary(rows)
        ok = [r for r in rows if r["status"] == "ok"]
        expected = opts.get("expected_prompt_tokens")
        summary.update(
            batch_s=elapsed,
            streams_per_s=len(ok) / elapsed if elapsed and ok else None,
            concurrency=opts.get("concurrency", 1),
            prompt_tokens=distribution(r["usage"]["prompt_tokens"] for r in ok),
            token_check_errors=sum(
                expected is not None and r["usage"]["prompt_tokens"] != expected for r in ok
            ),
            start_state=m["evaluation"]["start_state"],
            prompt_size=m["evaluation"]["prompt_size"],
            cache_policy=m["inference"]["cache_policy"],
        )
    elif text:
        summary = task_summary(cases, opts["repeat"], rows, opts["budget_ms"])
        summary.update(instruction_scores(rows))
    elif workload == "industrial":
        summary = industrial.summary(cases, opts, rows)
    elif single:
        summary = technician.summary(rows, opts["budget_ms"])
        if opts.get("hybrid"):
            summary["model_requests"] = sum(r.get("consulted", False) for r in rows)
    else:
        summary = agent_summary(cases, opts["repeat"], rows, opts["budget_ms"])
    summary.update(
        complete=True,
        kind=m["kind"],
        run_id=m["run_id"],
        rss=memory,
        energy=energy,
        excluded_reason=(
            "synthetic fixture" if synthetic else probe["reason"] if ineligible else None
        ),
        workload=m["workload"],
        timing_scope="local process" if local else "client-observed service latency",
    )
    if sensors.config:
        successes = sum(r["status"] in ("pass", "ok") for r in rows)
        joules = energy["joules"]
        summary["joules_per_success"] = (
            joules / successes
            if successes and joules is not None and all(r.get("attempted", True) for r in rows)
            else None
        )
    summary.update(
        profile_id=m["profile_id"],
        experiment_id=m["experiment_id"],
        environment=m["environment"],
        deployment_target=m["deployment_target"],
    )
    if not local:
        summary.update(backend.observations())
    write(path / "summary.json", safe(summary))
    m.update(complete=True, finished=now())
    save()
    return summary


def demo(args):
    text = getattr(args, "suite", "board") == "ifeval"
    if text and args.mode != "native":
        raise ValueError("--mode applies to the board demo only")
    path = Path(args.out)
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    total = 8 if text else 48
    for name, expected in [("reference", total), ("regression", 4 if text else 40)]:
        opts = dict(
            DEFAULTS,
            mode=args.mode,
            command="demo",
            split="smoke" if text else "main",
            workload="ifeval" if text else "agent",
            repeat=1 if text else 2,
            out=path / name,
            target="local",
            model=name,
        )
        backend = ifeval.Examples if text else Scripted
        summary = execute(opts, METADATA, backend(name == "regression"))
        score = summary["strict"]
        print(f"synthetic {name} {score['count']}/{score['denominator']}")
        if score != dict(count=expected, denominator=total, value=expected / total):
            raise ValueError("unexpected scripted score")
        if text:
            print(
                f"strict instructions {summary['instruction_strict']['count']}/16 · loose prompts {summary['prompt_loose']['count']}/8"
            )
    ok, report = compare(path / "reference", path / "regression")
    if not ok:
        raise ValueError(report)
    report += (
        "\nDyno smoke prompts with scripted answers. Reproduce with "
        "`dyno demo --suite ifeval --out runs/ifeval-replay`.\n"
        if text
        else "\nThe regression stops after bay resolution on each main chain task. "
        "Reproduce with a fresh output directory using "
        f"`dyno demo --mode {args.mode} --out runs/replay`.\n"
    )
    (path / "report.md").write_text(report, encoding="utf-8")
    render(path / "regression", path / "report.html", path / "reference")
    print(path / "report.md")
    print(path / "report.html")
