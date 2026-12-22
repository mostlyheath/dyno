"""Select cases, run serial trials and persist the evidence."""

import json
import math
import platform
import random
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dyno import __version__, hybrid, lab, protocol, technician
from dyno.backends.scripted import Scripted
from dyno.backends.transport import Chat, SystemOne, doctor
from dyno.protocol import ServiceError, trial
from dyno.report import render
from dyno.results import agent_summary, bench_summary, compare, configuration, digest, fingerprint
from dyno.telemetry.memory import RSS

ROOT = Path(__file__).resolve().parent
BOARD_CASES = ROOT / "suites/board_lab/cases.json"
TECHNICIAN_CASES = ROOT / "suites/technician/technician.json"
FIELD_CASES = ROOT / "suites/technician/field-check.json"
BENCH = "Write the integers 1 through 500 in order, separated by spaces."
DEFAULTS = dict(
    mode="native",
    timeout=90.0,
    budget_ms=None,
    max_turns=6,
    split="smoke",
    temperature=0.0,
    max_tokens=256,
    warmups=1,
    order_seed=100,
    seed=None,
    repeat=1,
    key_env=None,
    pid=None,
    cases=str(BOARD_CASES),
)
METADATA = {
    "capabilities": {k: "unknown" for k in ("native", "json", "decision", "streaming")},
    "model": dict(alias=None, revision=None, artifact_sha256=None, format=None, quantization=None),
    "device": dict(target=None, soc=None, os=None, driver=None, firmware=None, power_profile=None),
    "runtime": dict(
        interface="chat-completions",
        backend=None,
        packaging=None,
        versions={},
        image_digest=None,
        requested_compute=None,
        observed_compute=None,
    ),
    "inference": dict(
        template_hash=None,
        tokenizer=None,
        thinking=None,
        context=None,
        cache_policy=None,
        concurrency=1,
    ),
}
ALIASES = dict(protocol="mode", repeats="repeat", request_timeout_s="timeout")
EVAL_KEYS = {"repeat", "split", "warmups", "max_turns", "order_seed", "timeout", "budget_ms"}


def resolve(args):
    cli = vars(args).copy()
    config = lab.strict_json(Path(cli["config"]).read_text()) if "config" in cli else {}
    if type(config) is not dict:
        raise ValueError("expected config object")
    opts = DEFAULTS.copy()
    if args.command == "bench":
        opts.update(repeat=10, max_tokens=128)
    metadata = {k: v.copy() for k, v in METADATA.items()}
    for section, data in config.items():
        if section == "model" and isinstance(data, str):
            opts["model"] = data
        elif section in metadata or section == "evaluation":
            if type(data) is not dict:
                raise ValueError("expected metadata object")
            for k, value in data.items():
                key = ALIASES.get(k, k)
                if (
                    section == "evaluation"
                    and key in EVAL_KEYS
                    or section == "inference"
                    and key in ("temperature", "max_tokens", "mode", "seed")
                ):
                    opts[key] = value
                elif section == "model" and key == "alias":
                    opts["model"] = value
                elif section == "device" and key == "target":
                    opts["target"] = value
                elif key in metadata.get(section, {}):
                    metadata[section][key] = value
                else:
                    raise ValueError("unknown metadata setting")
        elif section in DEFAULTS or section in ("url", "target"):
            opts[section] = data
        else:
            raise ValueError("unknown config setting")
    opts.update(cli)
    workload = opts.get("workload", "agent")
    single = workload in technician.WORKLOADS
    opts.setdefault("suite", "technician" if single else "board")
    if single and opts["suite"] != "technician":
        raise ValueError("classify and extract require the technician suite")
    if opts["suite"] == "technician" and "cases" not in cli and "cases" not in config:
        opts["cases"] = str(TECHNICIAN_CASES)
    if not Path(opts["cases"]).is_file() and opts["cases"] in (
        "cases.json",
        "technician.json",
        "field-check.json",
    ):
        opts["cases"] = str(
            {
                "cases.json": BOARD_CASES,
                "technician.json": TECHNICIAN_CASES,
                "field-check.json": FIELD_CASES,
            }[opts["cases"]]
        )
    if "interface" in cli:
        metadata["runtime"]["interface"] = cli["interface"]
    interface = metadata["runtime"]["interface"]
    if opts.get("hybrid") and (
        workload != "extract" or interface != "systemone" or opts.get("rules")
    ):
        raise ValueError("--hybrid requires --workload extract and the systemone interface")
    if (opts.get("rules") or interface == "systemone" or "interface" in cli) and not single:
        raise ValueError("rules and decision interfaces require --workload classify or extract")
    if single and "mode" in cli:
        raise ValueError("--mode applies to the agent only")
    if opts.get("rules"):
        if any(k in cli for k in ("config", "interface", "model", "url", "target", "key_env")):
            raise ValueError("the rules baseline runs locally without a deployment config")
        opts.update(model="rules-v1", target=platform.node())
        metadata["runtime"].update(interface="rules", backend="python", packaging="source")
    elif single and interface not in ("chat-completions", "systemone"):
        raise ValueError("choose --interface chat-completions or systemone")
    for k in ("model", "url", "target"):
        if k == "url" and opts.get("rules"):
            continue
        if not isinstance(opts.get(k), str) or not opts[k].strip():
            raise ValueError("missing --" + k)
    for k in ("repeat", "max_tokens", "max_turns", "warmups", "order_seed", "pid", "seed"):
        value = opts[k]
        if value is None and k in ("pid", "seed"):
            continue
        if (
            type(value) is not int
            or (k == "warmups" and value < 0)
            or (k not in ("warmups", "order_seed", "seed") and value < 1)
        ):
            raise ValueError("invalid " + k)
    for k in ("temperature", "budget_ms", "timeout"):
        v = opts[k]
        if v is None and k == "budget_ms":
            continue
        if (
            type(v) not in (int, float)
            or not math.isfinite(v)
            or v < 0
            or (v == 0 and k != "temperature")
        ):
            raise ValueError("invalid " + k)
        opts[k] = float(v)
    if opts["mode"] not in ("native", "json") or opts["split"] not in lab.SPLITS:
        raise ValueError("invalid mode or split")
    if metadata["inference"]["concurrency"] != 1:
        raise ValueError("only serial execution supported")
    if any(
        value not in ("unknown", "supported", "unsupported", "integration_error")
        for value in metadata["capabilities"].values()
    ):
        raise ValueError("invalid capability declaration")
    if opts.get("rules"):
        return opts, metadata, technician.Rules()
    adapter = SystemOne if interface == "systemone" else Chat
    backend = adapter(opts["url"], opts["model"], opts["key_env"], opts["timeout"])
    return opts, metadata, backend


def now():
    return datetime.now(timezone.utc).isoformat()


def write(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)


def settings(opts):
    return {k: opts[k] for k in ("max_tokens", "temperature", "seed") if opts[k] is not None}


def manifest(opts, metadata, cases, order, synthetic, bench):
    mode = "streaming" if bench else opts["mode"]
    workload = "bench" if bench else opts.get("workload", "agent")
    single = workload in technician.WORKLOADS
    rules = opts.get("rules", False)
    model = dict(metadata["model"], alias=opts["model"])
    device = dict(metadata["device"], target=opts["target"])
    runtime = metadata["runtime"].copy()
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
        evaluation.update(prompt=BENCH)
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
    m = dict(
        schema_version=1,
        run_id=uuid.uuid4().hex,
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
        m["declared"].update(native="supported", json="supported")
    if single:
        m["decision_contract"] = policy
        m["declared"][mode] = (
            m["declared"]["decision"] if runtime["interface"] == "systemone" else "unknown"
        )
    if opts.get("hybrid"):
        m["routing_policy"] = "rules with System One on multiple targets"
        prov["routing_hash"] = digest((ROOT / "hybrid.py").read_bytes())
    m["fingerprint"] = fingerprint(configuration(m))
    return m


def stream_trial(backend, opts):
    backend.reset()
    start = time.monotonic()
    try:
        return dict(
            status="ok", **backend.stream([dict(role="user", content=BENCH)], settings(opts))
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
    single = workload in technician.WORKLOADS
    bench = opts["command"] == "bench"
    cases = (
        [] if bench else [c for c in lab.load_cases(opts["cases"]) if c["split"] == opts["split"]]
    )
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

    path = Path(opts["out"])
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    if data:
        (path / "cases.json").write_bytes(data)

    def save():
        write(path / "manifest.json", safe(m))

    save()
    rows = []
    lookup = {c["id"]: c for c in cases}
    mode = m["inference"]["protocol"]
    rss = RSS(opts["pid"])

    def run_one(case):
        if bench:
            return stream_trial(backend, opts)
        if opts.get("hybrid"):
            return hybrid.trial(backend, case)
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
        elif bench or single:
            probe = dict(status="unknown")
        else:
            probe = doctor(backend, mode, settings(opts))
        m["capabilities"][mode] = probe
        save()
        ineligible = m["declared"][mode] == "unsupported" or probe["status"] == "unsupported"
        if not ineligible:
            for _ in range(opts["warmups"]):
                if opts.get("hybrid"):
                    # Warm the service even if the first measured case would stay local.
                    result = technician.trial(backend, cases[0], workload, {})
                    result["consulted"] = True
                else:
                    result = run_one(None if bench else cases[0])
                m["warmups"].append(result)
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
        try:
            for key in order:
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
            memory = rss.stop()
    if bench:
        summary = bench_summary(rows)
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
        energy=dict(joules=None, scope=None, reason="no energy collector"),
        excluded_reason=(
            "synthetic fixture" if synthetic else probe["reason"] if ineligible else None
        ),
        workload=m["workload"],
        timing_scope="local process" if local else "client-observed service latency",
    )
    if not local:
        m["observed"]["served_models"] = sorted(backend.observed)
    write(path / "summary.json", safe(summary))
    m.update(complete=True, finished=now())
    save()
    return summary


def demo(args):
    path = Path(args.out)
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, expected in [("reference", 48), ("regression", 40)]:
        opts = dict(
            DEFAULTS,
            mode=args.mode,
            command="demo",
            split="main",
            repeat=2,
            out=path / name,
            target="local",
            model=name,
        )
        summary = execute(opts, METADATA, Scripted(name == "regression"))
        score = summary["strict"]
        print(f"synthetic {name} {score['count']}/{score['denominator']}")
        if score != dict(count=expected, denominator=48, value=expected / 48):
            raise ValueError("unexpected scripted score")
    ok, report = compare(path / "reference", path / "regression")
    if not ok:
        raise ValueError(report)
    report += (
        "\nThe regression stops after bay resolution on each main chain task. "
        "Reproduce with a fresh output directory using "
        f"`dyno demo --mode {args.mode} --out runs/replay`.\n"
    )
    (path / "report.md").write_text(report, encoding="utf-8")
    render(path / "regression", path / "report.html", path / "reference")
    print(path / "report.md")
    print(path / "report.html")
