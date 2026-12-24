"""Resolve deployment settings without opening a connection or reading credentials."""

import math
import platform
import re
from pathlib import Path

from dyno import industrial, lab, technician
from dyno.backends.transport import Chat, SystemOne, api_root

ROOT = Path(__file__).resolve().parent
BOARD_CASES = ROOT / "suites/board_lab/cases.json"
TECHNICIAN_CASES = ROOT / "suites/technician/technician.json"
FIELD_CASES = ROOT / "suites/technician/field-check.json"
SINGLE = (*technician.WORKLOADS, "industrial")
DEFAULTS = dict(
    environment="unknown",
    deployment_target=False,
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
    "capabilities": {k: "unknown" for k in ("native", "json", "decision", "streaming", "text")},
    "model": dict(
        name=None, alias=None, revision=None, artifact_sha256=None, format=None, quantization=None
    ),
    "device": dict(target=None, soc=None, os=None, driver=None, firmware=None, power_profile=None),
    "runtime": dict(
        interface="chat-completions",
        server=None,
        engine=None,
        backend=None,
        packaging=None,
        versions={},
        image_digest=None,
        requested_compute=None,
        observed_compute=None,
        fallback=None,
        evidence_source=None,
        evidence_scope=None,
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


def read_config(path):
    config = lab.strict_json(Path(path).read_text(encoding="utf-8"))
    if type(config) is not dict:
        raise ValueError("expected config object")
    return config


def configure(cli, config):
    opts = DEFAULTS.copy()
    if cli["command"] == "bench":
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
    if opts["environment"] not in ("development", "edge", "unknown"):
        raise ValueError("environment must be development, edge or unknown")
    if type(opts["deployment_target"]) is not bool:
        raise ValueError("deployment_target must be a boolean")
    if opts["deployment_target"] and opts["environment"] != "edge":
        raise ValueError("deployment_target requires environment=edge")
    workload = opts.get("workload", "agent")
    single = workload in SINGLE
    if (single or workload == "ifeval" or opts["command"] == "bench") and "mode" in cli:
        raise ValueError("--mode applies to the agent only")
    if workload == "ifeval":
        opts.setdefault("suite", "ifeval")
        if "cases" in cli or "cases" in config or "max_turns" in cli:
            raise ValueError("IFEval uses a fixed prompt set and one turn")
        if opts["split"] not in ("smoke", "main"):
            raise ValueError("IFEval supports smoke and main")
        if opts["split"] == "main" and not (
            "max_tokens" in cli
            or "max_tokens" in config
            or "max_tokens" in config.get("inference", {})
        ):
            opts["max_tokens"] = 2048
    if workload == "industrial":
        opts.setdefault("suite", "industrial")
        if "cases" not in cli and "cases" not in config:
            opts["cases"] = str(industrial.FILE)
    opts.setdefault("suite", "technician" if single else "board")
    if (opts["suite"] == "industrial") != (workload == "industrial"):
        raise ValueError("industrial requires its own workload and suite")
    if (workload == "ifeval") != (opts["suite"] == "ifeval"):
        raise ValueError("IFEval requires its own text workload and suite")
    if workload in technician.WORKLOADS and opts["suite"] != "technician":
        raise ValueError("classify and extract require the technician suite")
    if opts["suite"] == "technician" and "cases" not in cli and "cases" not in config:
        opts["cases"] = str(TECHNICIAN_CASES)
    if not isinstance(opts["cases"], (str, Path)):
        raise ValueError("invalid cases path")
    if (
        opts["cases"]
        in (
            "cases.json",
            "technician.json",
            "field-check.json",
        )
        and not Path(opts["cases"]).is_file()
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
    if opts.get("rules"):
        if any(k in cli for k in ("config", "interface", "model", "url", "target", "key_env")):
            raise ValueError("the rules baseline runs locally without a deployment config")
        opts.update(model="rules-v1", target=platform.node())
        metadata["runtime"].update(interface="rules", backend="python", packaging="source")
    elif interface not in ("chat-completions", "systemone"):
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
    inf = metadata["inference"]
    if cli["command"] == "bench":
        inf["concurrency"] = opts.get("concurrency", inf["concurrency"])
        if "cache_policy" in opts:
            inf["cache_policy"] = opts["cache_policy"]
        if opts.get("expected_prompt_tokens", 1) < 1:
            raise ValueError("expected prompt count must be positive")
        if opts.get("cold"):
            if cli.get("repeat", 1) != 1 or cli.get("warmups", 0) != 0 or inf["concurrency"] != 1:
                raise ValueError("cold requires one serial request and no warm-up")
            opts.update(repeat=1, warmups=0)
    elif inf["concurrency"] != 1:
        raise ValueError("only serial task execution supported")
    if type(inf["concurrency"]) is not int or not 1 <= inf["concurrency"] <= 32:
        raise ValueError("concurrency must be 1–32")
    opts["concurrency"] = inf["concurrency"]
    if any(
        value not in ("unknown", "supported", "unsupported", "integration_error")
        for value in metadata["capabilities"].values()
    ):
        raise ValueError("invalid capability declaration")
    if not opts.get("rules"):
        api_root(opts["url"])
        if opts["key_env"] is not None and (
            not isinstance(opts["key_env"], str) or not opts["key_env"].strip()
        ):
            raise ValueError("invalid key environment variable name")
    validate_metadata(metadata)
    return opts, metadata


def settings(opts):
    values = {k: opts[k] for k in ("max_tokens", "temperature", "seed") if opts[k] is not None}
    if opts.get("disable_thinking"):
        values["chat_template_kwargs"] = {"enable_thinking": False}
    return values


def validate_metadata(metadata):
    model, runtime = metadata["model"], metadata["runtime"]
    for section, keys in (
        (model, ("name", "revision", "format", "quantization")),
        (
            runtime,
            (
                "server",
                "engine",
                "packaging",
                "requested_compute",
                "observed_compute",
                "evidence_scope",
            ),
        ),
    ):
        for k in keys:
            value = section[k]
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"invalid {k}")
    digest = model["artifact_sha256"]
    if digest is not None and (
        not isinstance(digest, str) or not re.fullmatch("[a-fA-F0-9]{64}", digest)
    ):
        raise ValueError("artifact_sha256 must be 64 hexadecimal characters")
    if not isinstance(runtime["versions"], dict):
        raise ValueError("runtime.versions must be an object")
    if runtime["fallback"] is not None and type(runtime["fallback"]) is not bool:
        raise ValueError("runtime.fallback must be a boolean or null")
    if runtime["evidence_source"] not in (None, "operator", "device_trace"):
        raise ValueError("unknown compute evidence source")
    if runtime["evidence_source"] == "device_trace" and not runtime["evidence_scope"]:
        raise ValueError("device_trace requires an evidence_scope")
    if runtime["observed_compute"] or runtime["fallback"] is not None:
        runtime["evidence_source"] = runtime["evidence_source"] or "operator"


def identifier(value):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", value):
        raise ValueError(
            "use letters, digits, dot, dash or underscore in IDs, starting with a letter or digit"
        )
    return value


def check_workload(opts, meta):
    workload = opts.get("workload", "agent")
    single = workload in SINGLE
    interface = meta["runtime"]["interface"]
    if opts.get("hybrid") and (workload not in ("extract", "industrial") or opts.get("rules")):
        raise ValueError("--hybrid requires --workload extract or industrial and a live model")
    if (
        opts.get("rules")
        or interface == "systemone"
        or ("interface" in opts and workload != "ifeval")
    ) and not single:
        raise ValueError(
            "rules and decision interfaces require --workload classify or extract or industrial"
        )


def capability(opts, meta):
    if opts["command"] == "bench":
        return "streaming"
    if opts.get("workload") == "ifeval":
        return "text"
    if opts.get("workload") in SINGLE:
        return "decision" if meta["runtime"]["interface"] == "systemone" else "text"
    return opts["mode"]


def select(cli):
    """Resolve only local profiles. Selection flags are constraints, never overrides."""
    if any(k in cli for k in ("rules", "config", "url", "interface")):
        raise ValueError("profiles cannot be combined with --rules, --config, --url or --interface")
    profile = cli.get("profile")
    if profile is None and not (cli.get("model") and cli.get("target")):
        raise ValueError("choose --profile or provide --model and --target")
    servers = [s.strip() for s in cli["runtime"].split(",")] if "runtime" in cli else []
    if "" in servers or len(servers) != len(set(servers)):
        raise ValueError("expected distinct nonempty server names in --runtime")
    if cli["command"] != "plan" and len(servers) > 1:
        raise ValueError("choose one runtime per execution")
    directory = Path(cli.get("profiles", "profiles"))
    if not directory.is_dir():
        raise ValueError("profile directory missing, supply --profiles DIR")
    if profile is not None:
        paths = [directory / (identifier(profile) + ".json")]
    else:
        paths = sorted(directory.glob("*.json"))
    overrides = {k: v for k, v in cli.items() if k not in ("target", "model", "runtime", "compute")}
    if cli["command"] == "plan":
        overrides["command"] = "bench" if cli["workload"] == "bench" else "run"
    matches, skipped = [], []
    seen = set()
    for path in paths:
        try:
            identifier(path.stem)
            if not path.is_file():
                raise ValueError("missing profile file")
            opts, meta = configure(overrides, read_config(path))
            runtime = meta["runtime"]
            server = runtime["server"]
            if not server:
                raise ValueError("profile requires runtime.server")
            if servers and server not in servers:
                continue
            seen.add(server)
            for key, value in (
                ("model", meta["model"]["name"] or opts["model"]),
                ("target", opts["target"]),
                ("compute", runtime["requested_compute"]),
            ):
                if key in cli and cli[key] != value:
                    raise ValueError(f"{key} does not match")
            check_workload(opts, meta)
            required = capability(opts, meta)
            if meta["capabilities"].get(required) == "unsupported":
                raise ValueError(f"declared unsupported for {required}")
            opts["profile_id"] = path.stem
            matches.append((opts, meta))
        except (UnicodeError, OSError):
            skipped.append(dict(profile_id=path.stem, reason="unreadable profile"))
        except ValueError as error:
            skipped.append(dict(profile_id=path.stem, reason=str(error)))
    for server in servers:
        if server not in seen:
            skipped.append(dict(server=server, reason="no configured profile"))
    return matches, skipped


def plan(args):
    matches, skipped = select(vars(args))
    entries = []
    for opts, meta in matches:
        runtime = meta["runtime"]
        model = meta["model"]
        wire = dict(model=opts["model"])
        if runtime["interface"] == "chat-completions":
            wire.update(settings(opts))
        missing = [key for key in ("artifact_sha256", "quantization") if not model[key]]
        missing.extend(
            key
            for key in ("observed_compute", "fallback", "evidence_source", "evidence_scope")
            if runtime[key] is None
        )
        required = capability(opts, meta)
        entries.append(
            dict(
                profile_id=opts["profile_id"],
                target=opts["target"],
                environment=opts["environment"],
                deployment_target=opts["deployment_target"],
                artifact={k: v for k, v in model.items() if k != "alias"},
                runtime=runtime,
                capability=required,
                declared=meta["capabilities"].get(required, "unknown"),
                request_fields=wire,
                missing=missing,
            )
        )
        if args.workload == "ifeval":
            entries[-1]["split"] = opts["split"]
    warnings = []
    for key in ("artifact_sha256", "quantization"):
        values = {entry["artifact"][key].lower() for entry in entries if entry["artifact"][key]}
        if len(values) > 1:
            warnings.append(f"Selected profiles differ in {key}. Compare complete deployments.")
    return dict(
        workload=args.workload,
        placement="unverified by Dyno",
        selected=entries,
        skipped=skipped,
        warnings=warnings,
    )


def resolve(args):
    cli = vars(args)
    if "experiment_id" in cli:
        identifier(cli["experiment_id"])
    if any(k in cli for k in ("profiles", "profile", "runtime", "compute")):
        matches, skipped = select(cli)
        if not matches:
            reasons = ", ".join(sorted({item["reason"] for item in skipped}))
            raise ValueError("no matching profile" + (f" ({reasons})" if reasons else ""))
        if len(matches) != 1:
            names = ", ".join(opts["profile_id"] for opts, _ in matches)
            raise ValueError(f"multiple matches, select one with --profile ({names})")
        opts, metadata = matches[0]
    else:
        config = read_config(cli["config"]) if "config" in cli else {}
        opts, metadata = configure(cli, config)
        check_workload(opts, metadata)
    if opts.get("rules"):
        return opts, metadata, technician.Rules()
    adapter = SystemOne if metadata["runtime"]["interface"] == "systemone" else Chat
    backend = adapter(opts["url"], opts["model"], opts["key_env"], opts["timeout"])
    return opts, metadata, backend
