"""A lightweight evaluation harness for AI on the edge."""

import argparse
import json
import os
import sys
import unittest

from dyno import (
    __version__,
    bundle,
    dashboard,
    datasets,
    experiment,
    gate,
    history,
    hybrid,
    lab,
    simulate,
    technician,
)
from dyno.backends.transport import doctor
from dyno.config import ROOT, plan, resolve, settings
from dyno.report import render
from dyno.results import compare, explain, load_run
from dyno.runner import demo, execute

HELP = {
    "plan": "match deployment profiles offline without contacting a server",
    "doctor": "probe one Chat Completions tool protocol with a disposable read",
    "run": "evaluate requests with a live endpoint or local rules",
    "bench": "measure serial or concurrent text streams",
    "config": "local deployment JSON, overridden by explicit flags",
    "url": "approved API root including /v1",
    "model": "model name for profile selection, otherwise served model ID",
    "target": "inference machine label",
    "key_env": "name of the variable containing the bearer token",
    "mode": "native (default) or json",
    "timeout": "transport timeout in seconds (90)",
    "temperature": "sampling temperature (0)",
    "seed": "optional sampling seed sent to the server",
    "max_tokens": "output cap per turn (agent and smoke 256, IFEval main 2048, stream 128)",
    "repeat": "measured repetitions (agent 1, stream 10)",
    "pid": "sample RSS for this one local PID every 250 ms",
    "warmups": "unscored trials before measurement (1)",
}


def arguments(argv):
    parser = argparse.ArgumentParser(prog="dyno", description=__doc__)
    parser.add_argument("--version", action="version", version=f"dyno {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    gate.register(sub)
    datasets.register(sub)
    sub.add_parser("check", help="run all offline tests")
    analysis = sub.add_parser("analyze", help="compare saved strategies on matched tasks offline")
    analysis.add_argument("directories", nargs="+", help="run directories with distinct names")
    analysis.add_argument("--json", action="store_true", help="print machine-readable results")
    for name, desc in (
        ("bundle", "build a Python experiment archive"),
        ("import", "validate a private result archive"),
    ):
        portable = sub.add_parser(name, help=desc)
        portable.add_argument("file")
        portable.add_argument("--out", required=True)
    matrix = sub.add_parser("experiment", help="run and rank a JSON or YAML experiment matrix")
    matrix.add_argument("file")
    matrix.add_argument("--telemetry", help="local Linux sensor configuration JSON")
    matrix.add_argument("--out", help="fresh directory (default runs/NAME)")
    matrix.add_argument("--profiles", default="profiles", help="trusted deployment profiles")
    matrix.add_argument("--dry-run", action="store_true", help="check the matrix offline")
    demo = sub.add_parser("demo", help="run the known synthetic regression")
    demo.add_argument("--out", required=True)
    demo.add_argument("--suite", choices=("board", "ifeval"), default="board")
    demo.add_argument("--mode", choices=("native", "json"), default="native")
    dash = sub.add_parser("dashboard", help="explore saved runs in a standalone HTML dashboard")
    dash.add_argument("directory")
    dash.add_argument("--out", required=True)
    export = sub.add_parser("export", help="rebuild a CSV history from finalized runs offline")
    export.add_argument("directory", help="one run or a directory to search recursively")
    export.add_argument("--out", required=True, help="CSV file to create or refresh")
    view = sub.add_parser("report", help="build a self-contained interactive HTML report")
    view.add_argument("directory", help="run directory to inspect")
    view.add_argument("--reference", help="optional compatible run for paired results")
    view.add_argument("--out", required=True, help="new HTML file")
    sub.add_parser("failures", help="inspect unsuccessful trials").add_argument("directory")
    sub.add_parser("replay", help="evaluate a hybrid policy from recorded decisions").add_argument(
        "directory"
    )
    sim = sub.add_parser(
        "simulate", help="compare routing policies on saved extraction responses offline"
    )
    sim.add_argument("directories", nargs="+", help="matched direct model extraction runs")
    sim.add_argument("--aliases", help="JSON mapping from extra sensor terms to read actions")
    sim.add_argument("--json", action="store_true", help="include per-trial results as JSON")
    sim.add_argument("--out", help="fresh directory for Markdown and JSON reports")
    pair = sub.add_parser("compare", help="print a paired Markdown report")
    pair.add_argument("reference")
    pair.add_argument("candidate")
    for command in ("plan", "doctor", "run", "bench"):
        p = sub.add_parser(command, argument_default=argparse.SUPPRESS, help=HELP[command])
        p.add_argument("--profiles", help="trusted directory of JSON profiles (default profiles/)")
        p.add_argument("--profile", help="select a profile by filename without .json")
        p.add_argument("--runtime", help="server name (comma-separated names for plan)")
        p.add_argument("--compute", help="match requested compute, e.g. npu")
        if command == "plan":
            p.add_argument("--json", action="store_true", help="print the full plan as JSON")
        for key in ("model", "target"):
            p.add_argument("--" + key.replace("_", "-"), help=HELP[key])
        if command != "plan":
            for key in ("config", "url", "key_env"):
                p.add_argument("--" + key.replace("_", "-"), help=HELP[key])
        if command != "bench":
            p.add_argument("--mode", choices=("native", "json"), help=HELP["mode"])
        for key in ("timeout", "temperature", "seed", "max_tokens"):
            p.add_argument(
                "--" + key.replace("_", "-"),
                help=HELP[key],
                type=float if key in ("timeout", "temperature") else int,
            )
        if command == "bench":
            p.add_argument(
                "--prompt-size", choices=("short", "long"), help="stream workload length"
            )
            p.add_argument(
                "--disable-thinking",
                action="store_true",
                help="ask a compatible chat template to disable thinking",
            )
            p.add_argument("--concurrency", type=int, help="parallel streams (1–32)")
            p.add_argument("--cache-policy", help="operator-declared server cache settings")
            p.add_argument(
                "--cold", action="store_true", help="one first request after manual restart"
            )
            p.add_argument(
                "--expected-prompt-tokens", type=int, help="require this reported prompt count"
            )
        if command in ("run", "bench"):
            p.add_argument("--telemetry", help="local Linux sensor configuration JSON")
            p.add_argument("--experiment-id", help="group related results under this label")
            p.add_argument("--out", required=True, help="fresh private run directory")
            for key in ("repeat", "pid", "warmups"):
                p.add_argument("--" + key, type=int, help=HELP[key])
        if command in ("run", "plan"):
            p.add_argument(
                "--workload",
                choices=("agent", "ifeval", "industrial", *technician.WORKLOADS)
                + (("bench",) if command == "plan" else ()),
                help="workload to check (default agent)",
            )
            p.add_argument(
                "--hybrid",
                action="store_true",
                help="route selected extraction or industrial decisions to a model",
            )
            p.add_argument("--split", choices=lab.SPLITS, help="case split (smoke)")
        if command == "run":
            p.add_argument(
                "--suite",
                choices=("board", "technician", "ifeval"),
                help="defaults to the suite for the selected workload",
            )
            p.add_argument(
                "--rules", action="store_true", help="offline keyword and target baseline"
            )
            p.add_argument(
                "--interface",
                choices=("chat-completions", "systemone"),
                help="API for one-turn workloads (IFEval requires chat-completions)",
            )
            p.add_argument("--budget-ms", type=float, help="optional task scoring deadline")
            p.add_argument("--cases", help="fixture JSON (cases.json)")
            p.add_argument("--order-seed", type=int, help="task shuffle seed (100)")
            p.add_argument("--max-turns", type=int, help="turn limit including final answer (6)")
    args = parser.parse_args(argv)
    if args.command in ("plan", "run") and not hasattr(args, "workload"):
        args.workload = "ifeval" if getattr(args, "suite", None) == "ifeval" else "agent"
    return args


def print_plan(result):
    selected = result["selected"]
    print(
        f"Offline plan · {result['workload']} · {len(selected)} selected · placement {result['placement']}"
    )
    for item in selected:
        runtime, artifact = item["runtime"], item["artifact"]
        name = artifact["name"] or item["request_fields"]["model"]
        print(f"\n{item['profile_id']} · {name} on {item['target']}")
        role = "designated edge target" if item["deployment_target"] else "comparison only"
        print(f"  Environment · {item['environment']} · {role}")
        if result["workload"] == "ifeval":
            print(
                "  IFEval main · 541 prompts · optional scorer checked at run time"
                if item["split"] == "main"
                else "  Dyno smoke · 8 original instruction-following prompts"
            )
        print(
            f"  {runtime['interface']} → {runtime['server']} → {runtime['engine'] or 'unknown engine'}"
            f" · requested compute {runtime['requested_compute'] or 'unknown'}"
        )
        print(
            f"  {item['capability']} support {item['declared']} · request fields {json.dumps(item['request_fields'])}"
        )
        for label, data, keys in (
            ("Artifact", artifact, ("format", "revision", "quantization", "artifact_sha256")),
            ("Versions", runtime["versions"], ("server", "engine")),
            (
                "Placement",
                runtime,
                ("observed_compute", "fallback", "evidence_source", "evidence_scope"),
            ),
        ):
            details = [f"{key}={data[key]}" for key in keys if data.get(key) is not None]
            if details:
                print(f"  {label} · " + ", ".join(details))
        if item["missing"]:
            print("  Missing · " + ", ".join(item["missing"]))
    for item in result["skipped"]:
        print(f"Skipped {item.get('profile_id') or item['server']} · {item['reason']}")
    for warning in result["warnings"]:
        print(warning)


def dispatch(args):
    if hasattr(args, "handler"):
        return args.handler(args)
    if args.command == "gate":
        return gate.run(args)
    if args.command == "bundle":
        return bundle.build(args)
    if args.command == "import":
        return bundle.restore(args)
    if args.command == "analyze":
        return experiment.saved(args)
    if args.command == "experiment":
        return experiment.run(args)
    if args.command == "check":
        suite = unittest.defaultTestLoader.discover(
            str(ROOT / "tests"), top_level_dir=str(ROOT.parent)
        )
        return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
    if args.command == "plan":
        result = plan(args)
        if getattr(args, "json", False):
            print(json.dumps(result, indent=2))
        else:
            print_plan(result)
        return 0 if result["selected"] else 1
    if args.command == "demo":
        demo(args)
    elif args.command == "dashboard":
        return dashboard.render(args.directory, args.out, lambda x: print(x, file=sys.stderr))
    elif args.command == "export":
        count, skipped, duplicates = history.export(
            args.directory, args.out, lambda message: print(message, file=sys.stderr)
        )
        print(f"{args.out} · {count} runs · {duplicates} duplicates · {skipped} skipped")
        return 1 if skipped else 0
    elif args.command == "report":
        render(args.directory, args.out, args.reference)
        print(args.out)
    elif args.command == "replay":
        print(json.dumps(hybrid.evaluate(args.directory), indent=2))
    elif args.command == "simulate":
        simulate.run(args)
    elif args.command == "compare":
        ok, report = compare(args.reference, args.candidate)
        print(report, end="")
        return 0 if ok else 2
    elif args.command == "failures":
        m, rows = load_run(args.directory)
        if not m["complete"]:
            print("Incomplete run")
        for row in rows:
            if row["status"] not in ("pass", "ok"):
                print(explain(row) if "tags" in row else row["error"])
    else:
        opts, metadata, backend = resolve(args)
        if args.command == "doctor":
            result = doctor(backend, opts["mode"], settings(opts))
            declared = metadata["capabilities"][opts["mode"]]
            print(
                json.dumps(
                    backend.clean(
                        dict(
                            mode=opts["mode"],
                            target=opts["target"],
                            model=opts["model"],
                            profile_id=opts.get("profile_id"),
                            observed=backend.observations(),
                            declared=declared,
                            probe=result,
                            settings=settings(opts),
                            timeout=opts["timeout"],
                        )
                    ),
                    indent=2,
                )
            )
            return 0 if result["status"] == "supported" and declared != "unsupported" else 1
        result = execute(opts, metadata, backend)
        if result.get("unexpected_models"):
            print(
                "Review returned model IDs in manifest.json. They differ from the requested alias.",
                file=sys.stderr,
            )
        if result["workload"] == "ifeval":
            print(
                json.dumps(
                    {
                        k: result[k]
                        for k in (
                            "coverage",
                            "strict",
                            "instruction_strict",
                            "prompt_loose",
                            "instruction_loose",
                            "truncated",
                            "truncation_unknown",
                        )
                    },
                    indent=2,
                )
            )
        else:
            print(json.dumps(result.get("coverage", result), indent=2))
        coverage = result.get("coverage", {})
        if (
            result.get("token_check_errors")
            or result.get("errors")
            or coverage.get("infra_error")
            or coverage.get("unsupported")
        ):
            return 1
    return 0


def main(argv=None):
    previous = os.umask(0o077)
    try:
        return dispatch(arguments(argv))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    finally:
        os.umask(previous)
