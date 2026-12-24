"""Stateless, opt-in writing and interpretation via trusted Dyno profiles."""

import json
from argparse import Namespace

from dyno import config, industrial
from dyno.backends.transport import SystemOne
from dyno.lab import Invalid, require
from dyno.protocol import ServiceError
from dyno.technician import chat_decision

WRITER = (
    "Rewrite this fictional plant request in the requested style. Return only one request, "
    "without commentary, markdown or an answer. Preserve ALL unit IDs exactly, all numeric "
    "values as digits, units, negations, comparisons, conditions, ordering of corrections "
    "and ambiguity. A reading and an equal threshold must both be stated. "
    "Return one short standalone instruction. Do not repeat these directions or the input JSON. "
    "Never name the winner, evaluate a condition, supply a decision or invent facts."
)


def clients(args):
    writers = args.generators.split(",") if args.generators else []
    require(
        bool(writers) == bool(args.reviewer), "supply generators and a separate reviewer together"
    )
    families = {}
    for item in args.family:
        profile, name = item.split("=", 1)
        require(profile not in families, "duplicate family declaration")
        families[profile] = config.identifier(name.casefold())
    names = writers + ([args.reviewer] if writers else [])
    require(
        len(names) == len(set(names)) and set(families) == set(names),
        "provide one --family PROFILE=NAME for each distinct author and reviewer",
    )
    require(set(args.disable_thinking_for) <= set(names), "unknown thinking override")
    require(len(writers) <= args.variations, "use at least one variation per generator")
    catalog = {}
    backends = {}
    for name in names:
        opts, metadata, backend = config.resolve(
            Namespace(command="run", workload="industrial", profiles=args.profiles, profile=name)
        )
        decision = isinstance(backend, SystemOne)
        require(not decision or name == args.reviewer, "writers require chat profiles")
        if name in args.disable_thinking_for:
            require(not decision, "thinking override requires chat")
            opts["disable_thinking"] = True
        model = backend.clean(opts["model"])
        require(
            name != "controlled" and model == opts["model"] and model, "invalid generation identity"
        )
        catalog[name] = dict(
            family=families[name],
            model=model,
            revision=backend.clean(metadata["model"].get("revision")),
            artifact_sha256=metadata["model"].get("artifact_sha256"),
            interface=metadata["runtime"]["interface"],
            settings={} if decision else config.settings(opts),
        )
        backends[name] = backend
    check_roles(writers, args.reviewer, catalog)
    return writers, catalog, backends


def check_roles(writers, reviewer, catalog):
    require(
        len(set(writers)) == len(writers)
        and reviewer not in writers
        and bool(writers) == bool(reviewer)
        and set(catalog) == set(writers + ([reviewer] if reviewer else [])),
        "invalid author roles",
    )
    for name in writers:
        a, b = catalog[name], catalog[reviewer]
        require(
            a["interface"] == "chat-completions"
            and a["family"].casefold() != b["family"].casefold()
            and a["model"].casefold() != b["model"].casefold()
            and not (
                a["artifact_sha256"]
                and b["artifact_sha256"]
                and a["artifact_sha256"].lower() == b["artifact_sha256"].lower()
            ),
            "reviewer must use a different model family and artifact",
        )


def request(backend, spec, prompt, style=None):
    backend.reset()
    backend.observed.clear()
    try:
        if isinstance(backend, SystemOne):
            event = backend.decide(prompt, industrial.QUESTIONS)
            value = event["decision"]
        else:
            event = backend.generate(
                [
                    dict(role="system", content=WRITER if style else industrial.CHAT),
                    dict(
                        role="user",
                        content=json.dumps(dict(style=style, request=prompt)) if style else prompt,
                    ),
                ],
                None,
                spec["settings"],
            )
            if style:
                require(event["finish_reason"] == "stop", "writer_truncated")
                text = event["message"].get("content")
                require(isinstance(text, str) and 0 < len(text.strip()) <= 2000, "writer_content")
                value = text.strip()
            else:
                value = chat_decision(event)
        require(backend.observed == {spec["model"]}, "unexpected_served_model")
        if not style:
            industrial.validate(value, prompt)
        return dict(value=value, served=spec["model"])
    except (Invalid, ServiceError) as exc:
        return dict(
            error=exc.tag if isinstance(exc, ServiceError) else str(exc),
            served=sorted(backend.observed),
        )


def rewrite(scenario, style, writer, reviewer, catalog, backends):
    written = request(backends[writer], catalog[writer], scenario, style)
    reviewed = None
    if "value" in written:
        reviewed = request(backends[reviewer], catalog[reviewer], written["value"])
    return dict(written=written, reviewed=reviewed)
