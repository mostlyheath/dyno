"""A lightweight evaluation harness for AI on the edge."""

import argparse
import json
import os
import sys
import unittest

from dyno import __version__, hybrid, lab, technician
from dyno.backends.transport import doctor
from dyno.report import render
from dyno.results import compare, explain, load_run
from dyno.runner import ROOT, demo, execute, resolve, settings

HELP = {
    "doctor": "probe one Chat Completions tool protocol with a disposable read",
    "run": "evaluate requests with a live endpoint or local rules",
    "bench": "measure one stream at a time, separately from agent scores",
    "config": "local deployment JSON, overridden by explicit flags",
    "url": "approved API root including /v1",
    "model": "served model ID",
    "target": "inference machine label",
    "key_env": "name of the variable containing the bearer token",
    "mode": "native (default) or json",
    "timeout": "transport timeout in seconds (90)",
    "temperature": "sampling temperature (0)",
    "seed": "optional sampling seed sent to the server",
    "max_tokens": "output cap per turn (agent 256, stream 128)",
    "repeat": "measured repetitions (agent 1, stream 10)",
    "pid": "sample RSS for this one local PID every 250 ms",
    "warmups": "unscored trials before measurement (1)",
}


def arguments(argv):
    parser = argparse.ArgumentParser(prog="dyno", description=__doc__)
    parser.add_argument("--version", action="version", version=f"dyno {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="run all offline tests")
    demo = sub.add_parser("demo", help="run the known synthetic regression")
    demo.add_argument("--out", required=True)
    demo.add_argument("--mode", choices=("native", "json"), default="native")
    view = sub.add_parser("report", help="build a self-contained interactive HTML report")
    view.add_argument("directory", help="run directory to inspect")
    view.add_argument("--reference", help="optional compatible run for paired results")
    view.add_argument("--out", required=True, help="new HTML file")
    sub.add_parser("failures", help="inspect unsuccessful trials").add_argument("directory")
    sub.add_parser("replay", help="evaluate a hybrid policy from recorded decisions").add_argument(
        "directory"
    )
    pair = sub.add_parser("compare", help="print a paired Markdown report")
    pair.add_argument("reference")
    pair.add_argument("candidate")
    for command in ("doctor", "run", "bench"):
        p = sub.add_parser(command, argument_default=argparse.SUPPRESS, help=HELP[command])
        for key in ("config", "url", "model", "target", "key_env"):
            p.add_argument("--" + key.replace("_", "-"), help=HELP[key])
        if command != "bench":
            p.add_argument("--mode", choices=("native", "json"), help=HELP["mode"])
        for key in ("timeout", "temperature", "seed", "max_tokens"):
            p.add_argument(
                "--" + key.replace("_", "-"),
                help=HELP[key],
                type=float if key in ("timeout", "temperature") else int,
            )
        if command != "doctor":
            p.add_argument("--out", required=True, help="fresh private run directory")
            for key in ("repeat", "pid", "warmups"):
                p.add_argument("--" + key, type=int, help=HELP[key])
        if command == "run":
            p.add_argument(
                "--workload",
                choices=("agent", *technician.WORKLOADS),
                default="agent",
                help="agent (default), classify an intent or extract a request",
            )
            p.add_argument(
                "--suite",
                choices=("board", "technician"),
                help="defaults to board for agent, technician for classify and extract",
            )
            p.add_argument(
                "--rules", action="store_true", help="offline keyword and target baseline"
            )
            p.add_argument(
                "--hybrid",
                action="store_true",
                help="consult System One on multiple targets during extraction",
            )
            p.add_argument(
                "--interface",
                choices=("chat-completions", "systemone"),
                help="API for classify and extract (default chat-completions)",
            )
            p.add_argument("--budget-ms", type=float, help="optional task scoring deadline")
            p.add_argument("--cases", help="fixture JSON (cases.json)")
            p.add_argument("--split", choices=lab.SPLITS, help="case split (smoke)")
            p.add_argument("--order-seed", type=int, help="task shuffle seed (100)")
            p.add_argument("--max-turns", type=int, help="turn limit including final answer (6)")
    return parser.parse_args(argv)


def dispatch(args):
    if args.command == "check":
        suite = unittest.defaultTestLoader.discover(
            str(ROOT / "tests"), top_level_dir=str(ROOT.parent)
        )
        return int(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
    if args.command == "demo":
        demo(args)
    elif args.command == "report":
        render(args.directory, args.out, args.reference)
        print(args.out)
    elif args.command == "replay":
        print(json.dumps(hybrid.evaluate(args.directory), indent=2))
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
        print(json.dumps(result.get("coverage", result), indent=2))
        coverage = result.get("coverage", {})
        if result.get("errors") or coverage.get("infra_error") or coverage.get("unsupported"):
            return 1
    return 0


def main(argv=None):
    previous = os.umask(0o077)
    try:
        return dispatch(arguments(argv))
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    finally:
        os.umask(previous)
