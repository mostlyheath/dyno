"""Build a portable report from saved evidence, without contacting a model."""

import json
import os
from pathlib import Path

from dyno.lab import strict_json
from dyno.results import compare, digest, distribution, load_run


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
        prompts = {c["id"]: c["prompt"] for c in strict_json(data)}
    order = {(r["id"], r["repeat"]) for r in manifest["order"]}
    keys = {(r["id"], r["repeat"]) for r in rows}
    if len(keys) != len(rows) or not keys <= order or (manifest["complete"] and keys != order):
        raise ValueError("duplicate or missing trial keys")
    # Keep hostnames, configuration, probes and the private simulator worlds out.
    info = dict(
        model=manifest["model"]["alias"],
        kind=manifest["kind"],
        workload=manifest["workload"],
        protocol=manifest["inference"]["protocol"],
        complete=manifest["complete"],
        planned=len(order),
        prompts=prompts,
        latency=distribution(r.get("duration_s") for r in rows if r.get("attempted", True)),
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
        for r, old in zip(rows, previous):
            r["previous"] = old
    payload = json.dumps(dict(info=info, rows=rows), allow_nan=False, separators=(",", ":"))
    # All model text stays in a non-executable data block, including literal closing tags.
    page = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    page = page.replace("DYNO_DATA", payload.replace("<", r"\u003c"))
    with open(
        output, "x", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)
    ) as file:
        file.write(page)
