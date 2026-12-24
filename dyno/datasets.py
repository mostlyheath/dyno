"""Build, review and verify synthetic industrial datasets outside candidate evaluation."""

import json
import math
import re
from collections import Counter
from pathlib import Path

from dyno import __version__, authors, industrial, scenarios
from dyno.lab import require, strict_json
from dyno.results import digest, fingerprint, indexed, load_run
from dyno.runner import write


def register(sub):
    p = sub.add_parser(
        "generate", help="create a controlled industrial draft, optionally with live rewrites"
    )
    p.add_argument("suite", choices=["industrial"])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--scenarios", type=int, default=100)
    p.add_argument("--variations", type=int, default=5)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--generators", help="comma-separated live chat profile IDs")
    p.add_argument("--reviewer", help="independent chat or decision profile")
    p.add_argument("--profiles", default="profiles")
    p.add_argument("--family", action="append", default=[], metavar="PROFILE=NAME")
    p.add_argument("--disable-thinking-for", action="append", default=[], metavar="PROFILE")
    p.add_argument(
        "--audit-percent",
        type=int,
        default=100,
        help="percentage of live agreements to audit (default 100)",
    )
    p.set_defaults(handler=generate)
    for name, func, desc in (
        ("validate", validate, "check draft or frozen data offline"),
        ("review", review, "export a blind manual review queue"),
        ("freeze", freeze, "seal reviewed cases and provenance"),
        ("breakdown", breakdown, "score matched frozen runs by author and pair"),
    ):
        q = sub.add_parser(name, help=desc)
        q.add_argument("directory", type=Path)
        q.set_defaults(handler=func)
        if name in ("review", "freeze"):
            q.add_argument("--out", type=Path)
        if name == "freeze":
            q.add_argument("--decisions", type=Path)
        if name == "breakdown":
            q.add_argument("runs", type=Path, nargs="+")
            q.add_argument("--exclude-family", action="append", default=[])


def read(path):
    return strict_json(path.read_bytes())


def slots(spec):
    n = spec["variations"]
    require(type(n) is int and 1 <= n <= len(scenarios.STYLES), "variations must be 1 to 5")
    require(
        type(spec["audit_percent"]) is int and 1 <= spec["audit_percent"] <= 100,
        "audit percentage must be 1 to 100",
    )
    writers = spec["generators"] or ["controlled"]
    for i, sc in enumerate(scenarios.plan(spec["scenarios"], spec["seed"])):
        for j in range(n):
            yield sc, j, writers[(i // 2 + j) % len(writers)]


def generate(args):
    writers, catalog, backends = authors.clients(args)
    spec = dict(
        version=scenarios.VERSION,
        dyno=__version__,
        scenarios=args.scenarios,
        variations=args.variations,
        seed=args.seed,
        audit_percent=args.audit_percent,
        generators=writers,
        reviewer=args.reviewer,
        catalog=catalog,
        engine={
            p.name: digest(p.read_bytes())
            for p in (Path(scenarios.__file__), Path(authors.__file__), Path(__file__))
        },
        instructions=dict(
            writer=authors.WRITER, chat=industrial.CHAT, decision=industrial.QUESTIONS
        ),
    )
    jobs = list(slots(spec))
    root = args.out
    root.mkdir(parents=True, exist_ok=False, mode=0o700)
    rows = []
    with (root / "progress.jsonl").open("x", encoding="utf8") as ledger:
        for sc, j, writer in jobs:
            row = dict(id=scenarios.case_id(sc, j), writer=writer)
            if writers:
                row.update(
                    authors.rewrite(
                        scenarios.render(sc["facts"], 0),
                        scenarios.STYLES[j],
                        writer,
                        args.reviewer,
                        catalog,
                        backends,
                    )
                )
            rows.append(row)
            ledger.write(json.dumps(row) + "\n")
            ledger.flush()
    data = dict(spec=spec, observations=rows)
    write(root / "draft.json", dict(data, checksum=fingerprint(data)))
    return describe(inspect(root))


def numbers(text):
    # The measured reading can equal the threshold. Keep both occurrences.
    return Counter(re.findall(r"\d+(?:\.\d+)?", industrial.UNIT.sub("", text)))


def inspect(root):
    draft = read(root / "draft.json")
    checksum = draft.pop("checksum")
    require(checksum == fingerprint(draft), "draft checksum mismatch")
    s = draft["spec"]
    require(s["version"] == scenarios.VERSION, "unsupported dataset version")
    require(
        s["engine"]["scenarios.py"] == digest(Path(scenarios.__file__).read_bytes()),
        "scenario implementation changed, use the original version",
    )
    authors.check_roles(s["generators"], s["reviewer"], s["catalog"])
    rows = draft["observations"]
    candidates = {}
    texts = Counter()
    jobs = list(slots(s))
    require(len(rows) == len(jobs), "missing or extra observations")
    for (sc, j, writer), row in zip(jobs, rows):
        key = scenarios.case_id(sc, j)
        require(
            key not in candidates and row["id"] == key and writer == row["writer"],
            "unexpected observation",
        )
        facts = sc["facts"]
        answer = scenarios.oracle(facts)
        source = scenarios.render(facts, j)
        industrial.validate(answer, source)
        flags = []
        if writer == "controlled":
            prompt = source
        else:
            source = scenarios.render(facts, 0)
            prompt = row["written"].get("value", "")
            if not prompt:
                flags.append("writer_error")
            elif set(industrial.UNIT.findall(prompt)) != set(industrial.UNIT.findall(source)):
                flags.append("changed_units")
            elif numbers(source) != numbers(prompt):
                flags.append("changed_numbers")
            if prompt and prompt.casefold() == source.casefold():
                flags.append("unchanged")
            if len(prompt) > max(320, 3 * len(source)) or any(
                t in prompt for t in ("```", "<think>", '"request":')
            ):
                flags.append("extra_content")
            check = row["reviewed"] or {}
            if "value" not in check:
                flags.append("review_error")
            elif check["value"] != answer:
                flags.append("disagreement")
        norm = " ".join(prompt.casefold().split())
        texts[norm] += 1
        candidates[key] = dict(
            case=dict(
                id=key, split=sc["split"], group=facts["kind"], prompt=prompt, expected=answer
            ),
            scenario=sc["id"],
            pair=sc["pair"],
            facts=facts,
            style=scenarios.STYLES[j],
            writer=writer,
            source=source,
            norm=norm,
            flags=flags,
        )
    agreements = []
    for key, c in candidates.items():
        if texts[c["norm"]] > 1:
            c["flags"].append("duplicate")
        if not c["flags"] and c["writer"] != "controlled":
            agreements.append(key)
    agreements.sort(key=lambda key: fingerprint([s["seed"], "audit", key]))
    for key in agreements[: math.ceil(len(agreements) * s["audit_percent"] / 100)]:
        candidates[key]["flags"].append("agreement_sample")
    return dict(
        checksum=checksum, spec=s, candidates=candidates, draft=dict(draft, checksum=checksum)
    )


def describe(info):
    cases = list(info["candidates"].values())
    print(
        json.dumps(
            dict(
                checksum=info["checksum"],
                cases=len(cases),
                splits=Counter(c["case"]["split"] for c in cases),
                pending=sum(bool(c["flags"]) for c in cases),
                flags=Counter(tag for c in cases for tag in c["flags"]),
            ),
            indent=2,
        )
    )
    return 0


def acceptable(candidate):
    return set(candidate["flags"]) <= {
        "agreement_sample",
        "disagreement",
        "review_error",
        "unchanged",
        "extra_content",
    }


def review(args):
    info = inspect(args.directory)
    queue = [
        dict(
            id=key,
            source=c["source"],
            prompt=c["case"]["prompt"],
            allowed=["accept", "reject"] if acceptable(c) else ["reject"],
            verdict=None,
            reason="",
        )
        for key, c in info["candidates"].items()
        if c["flags"]
    ]
    data = dict(checksum=info["checksum"], reviews=sorted(queue, key=lambda row: row["id"]))
    if args.out:
        if args.out.suffix.lower() == ".html":
            from dyno.report import _font_css

            template = Path(__file__).with_name("review.html").read_text(encoding="utf8")
            text = template.replace("/* FONTS */", _font_css()).replace(
                "QUEUE_DATA", json.dumps(data).replace("<", r"\u003c")
            )
        else:
            text = json.dumps(data, indent=2)
        with args.out.open("x", encoding="utf8") as f:
            f.write(text)
        print(args.out, "·", len(queue), "reviews")
    else:
        print(json.dumps(data, indent=2))
    return 0


def materialize(info, decisions):
    candidates = info["candidates"]
    require(decisions["checksum"] == info["checksum"], "decisions belong to another draft")
    pending = {k for k, c in candidates.items() if c["flags"]}
    rejected = set()
    for row in decisions["reviews"]:
        key = row["id"]
        require(key in pending, "duplicate or unsolicited review")
        pending.remove(key)
        c = candidates[key]
        require(
            row["prompt"] == c["case"]["prompt"] and row["source"] == c["source"],
            "review text changed",
        )
        require(
            row["verdict"] in ("accept", "reject")
            and isinstance(row["reason"], str)
            and row["reason"].strip(),
            "each review needs accept or reject and a reason",
        )
        if row["verdict"] == "reject":
            rejected.add(c["pair"])
        else:
            require(
                acceptable(c),
                "cannot accept missing, duplicate or structurally changed text",
            )
    require(not pending, f"{len(pending)} manual reviews pending")
    cases = [c["case"] for c in candidates.values() if c["pair"] not in rejected]
    require(cases, "no complete contrast pairs remain")
    return cases, sorted(rejected)


def seal(info, decisions):
    cases, rejected = materialize(info, decisions)
    spec = info["spec"]
    excluded = set(rejected)
    manifest = dict(
        spec=spec,
        draft_checksum=info["checksum"],
        decisions_checksum=fingerprint(decisions),
        cases_checksum=fingerprint(cases),
        rejected_pairs=rejected,
        original_cases=len(info["candidates"]),
        index={
            key: dict(
                pair=c["pair"],
                scenario=c["scenario"],
                writer=c["writer"],
                style=c["style"],
                flags=c["flags"],
                included=c["pair"] not in excluded,
            )
            for key, c in info["candidates"].items()
        },
        accepted_cases=len(cases),
        splits=Counter(c["split"] for c in cases),
        authors=Counter(info["candidates"][c["id"]]["writer"] for c in cases),
        tier="reviewed synthetic" if spec["generators"] else "controlled synthetic",
    )
    return dict(manifest, checksum=fingerprint(manifest)), cases


def freeze(args):
    info = inspect(args.directory)
    decisions = (
        read(args.decisions) if args.decisions else dict(checksum=info["checksum"], reviews=[])
    )
    manifest, cases = seal(info, decisions)
    target = args.out or args.directory / "frozen"
    target.mkdir(mode=0o700, parents=True, exist_ok=False)
    write(target / "draft.json", info["draft"])
    write(target / "decisions.json", decisions)
    write(target / "cases.json", cases)
    write(target / "manifest.json", manifest)
    print(
        target,
        "·",
        len(cases),
        "cases ·",
        len(manifest["rejected_pairs"]),
        "excluded pairs ·",
        manifest["checksum"],
    )
    return 0


def verified(root):
    info = inspect(root)
    manifest, cases = seal(info, read(root / "decisions.json"))
    require(
        fingerprint(read(root / "manifest.json")) == fingerprint(manifest)
        and fingerprint(read(root / "cases.json")) == manifest["cases_checksum"],
        "frozen dataset mismatch",
    )
    return info, cases, manifest


def validate(args):
    root = args.directory
    if any((root / name).exists() for name in ("manifest.json", "cases.json", "decisions.json")):
        _, _, m = verified(root)
        print("Verified", m["tier"], "·", m["accepted_cases"], "cases ·", m["checksum"])
        return 0
    return describe(inspect(root))


def scores(items):
    def count(field):
        grouped = {}
        for c, r in items:
            k = c[field]
            grouped[k] = grouped.get(k, True) and r["status"] == "pass"
        return dict(total=len(grouped), passed=sum(grouped.values()))

    return dict(
        trials=len(items),
        passed=sum(r["status"] == "pass" for _, r in items),
        all_wordings=count("scenario"),
        both_sides=count("pair"),
    )


def breakdown(args):
    info, cases, manifest = verified(args.directory)
    excluded = {s.casefold() for s in args.exclude_family}
    catalog = manifest["spec"]["catalog"]
    require(
        excluded <= {catalog[k]["family"] for k in manifest["spec"]["generators"]},
        "unknown writer family",
    )
    comparison = None
    seen = set()
    results = []
    for path in args.runs:
        m, rows = load_run(path)
        split = m["evaluation"]["split"]
        contract = fingerprint([m["order"], m["evaluation"], m["provenance"]["grader_hash"]])
        require(
            m["run_id"] not in seen and (comparison is None or comparison == contract),
            "duplicate or mismatched runs",
        )
        seen.add(m["run_id"])
        comparison = contract
        expected = [c for c in cases if c["split"] == split]
        require(
            m["workload"] == "industrial"
            and fingerprint(read(path / "cases.json")) == fingerprint(expected),
            "run does not match frozen cases",
        )
        trials = indexed(path, m, rows)
        grouped = {}
        for (key, _), row in trials.items():
            c = info["candidates"][key]
            require(
                row["expected_plan"] == c["case"]["expected"]
                and (row["status"] == "pass") == (row["plan"] == row["expected_plan"]),
                "inconsistent trial verdict",
            )
            writer = c["writer"]
            if catalog.get(writer, {}).get("family") not in excluded:
                grouped.setdefault(writer, []).append((c, row))
        require(grouped, "no cases after exclusions")
        selected = [item for group in grouped.values() for item in group]
        shared = [k for k, v in catalog.items() if v["model"] == m["model"]["alias"]]
        results.append(
            dict(
                run_id=m["run_id"],
                label=path.name,
                split=split,
                author_alias_matches=shared,
                overall=scores(selected),
                by_kind={
                    kind: scores([item for item in selected if item[0]["facts"]["kind"] == kind])
                    for kind in scenarios.KINDS
                    if any(c["facts"]["kind"] == kind for c, _ in selected)
                },
                by_generator={k: scores(v) for k, v in grouped.items()},
            )
        )
    print(
        json.dumps(
            dict(
                dataset=manifest["checksum"],
                excluded_writer_families=sorted(excluded),
                runs=results,
            ),
            indent=2,
        )
    )
    return 0
