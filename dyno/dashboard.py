"""A portable, redacted comparison of locally saved observations."""

import json
from pathlib import Path

from dyno import experiment, history
from dyno.report import _font_css
from dyno.results import fingerprint


def enrich(m, summary, rows):
    bench = m["workload"] == "bench"
    contract = experiment.task_contract(m)
    return dict(
        cohort=fingerprint(
            [
                contract,
                m["inference"] if bench else None,
            ]
        )[:12],
        memory_mb=(
            summary["rss"]["peak"] / 1048576
            if summary.get("rss", {}).get("peak") is not None
            else None
        ),
        joules=summary.get("joules_per_success"),
        scope=history.cell(summary.get("energy", {}).get("scope")),
        peak_c=summary.get("energy", {}).get("peak_c"),
        streams_per_s=summary.get("streams_per_s"),
        calls=summary.get("model_requests"),
        start_state=m["evaluation"].get("start_state"),
        concurrency=m["inference"].get("concurrency", 1),
        prompt_size=m["evaluation"].get("prompt_size"),
        unsafe=summary.get("unsafe_decisions"),
        wrong=summary.get("wrong_targets"),
        token_errors=summary.get("token_check_errors", 0),
    )


def render(directory, out, warn):
    rows, skipped, duplicates = history.collect(directory, warn, enrich)
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf-8")
    payload = json.dumps(rows, allow_nan=False).replace("<", "\\u003c")
    page = template.replace("/* FONTS */", _font_css()).replace("RUN_DATA", payload)
    with Path(out).open("x", encoding="utf-8") as stream:
        stream.write(page)
    print(f"{out} · {len(rows)} runs · {skipped} skipped · {duplicates} duplicates")
    return int(bool(skipped))
