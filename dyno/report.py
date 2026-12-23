"""Build a portable report from saved evidence, without contacting a model."""

import base64
import json
import os
from pathlib import Path

from dyno.lab import strict_json
from dyno.results import (
    compare,
    deployment_note,
    digest,
    distribution,
    instruction_scores,
    load_run,
)


def _font_css():
    """Keep the font license and faces with the standalone report."""
    folder = Path(__file__).with_name("fonts")
    license_text = (folder / "OFL.txt").read_text(encoding="utf-8")
    css = [f"/* IBM Plex Sans and IBM Plex Mono\n{license_text}*/"]
    for family in ("Sans", "Mono"):
        for style, weight in (("Regular", 400), ("SemiBold", 600)):
            path = folder / f"IBMPlex{family}-{style}-Latin1.woff2"
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            css.append(
                f'@font-face {{ font-family: "IBM Plex {family}"; font-weight: {weight}; '
                f'src: url("data:font/woff2;base64,{encoded}") format("woff2"); }}'
            )
    return "\n".join(css)


def _run(path):
    manifest, rows = load_run(path)
    if manifest["schema_version"] != 1:
        raise ValueError("expected a v1 run")
    if manifest["workload"] == "bench":
        prompts = {"stream": manifest["evaluation"]["prompt"]}
    else:
        data = (Path(path) / "cases.json").read_bytes()
        if digest(data) != manifest["provenance"]["dataset_hash"]:
            raise ValueError("fixture hash mismatch")
        cases = strict_json(data)
        prompts = {c["id"]: c["prompt"] for c in cases}
    order = {(r["id"], r["repeat"]) for r in manifest["order"]}
    keys = {(r["id"], r["repeat"]) for r in rows}
    if len(keys) != len(rows) or not keys <= order or (manifest["complete"] and keys != order):
        raise ValueError("duplicate or missing trial keys")
    # Keep hostnames, configuration, probes and the private simulator worlds out.
    info = dict(
        model=manifest["model"]["alias"],
        deployment=deployment_note(manifest),
        kind=manifest["kind"],
        workload=manifest["workload"],
        protocol=manifest["inference"]["protocol"],
        complete=manifest["complete"],
        planned=len(order),
        prompts=prompts,
        latency=distribution(r.get("duration_s") for r in rows if r.get("attempted", True)),
    )
    if manifest["workload"] == "ifeval":
        info.update(
            suite=manifest["evaluation"]["suite"],
            scores=instruction_scores(rows),
            arguments={case["id"]: case["kwargs"] for case in cases},
        )
    return info, sorted(rows, key=lambda r: (r["id"], r["repeat"]))


def render(directory, output, reference=None):
    info, rows = _run(directory)
    if reference is not None:
        compatible, message = compare(reference, directory)
        if not compatible:
            raise ValueError(message.strip().splitlines()[-1])
        baseline, previous = _run(reference)
        info["reference"] = baseline["model"]
        info["referenceDeployment"] = baseline["deployment"]
        if "scores" in baseline:
            info["referenceScores"] = baseline["scores"]
        for r, old in zip(rows, previous):
            r["previous"] = old
    payload = json.dumps(dict(info=info, rows=rows), allow_nan=False, separators=(",", ":"))
    # All model text stays in a non-executable data block, including literal closing tags.
    page = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    page = page.replace("/* DYNO_FONTS */", _font_css())
    page = page.replace("DYNO_DATA", payload.replace("<", r"\u003c"))
    with open(
        output, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)
    ) as file:
        file.write(page)
