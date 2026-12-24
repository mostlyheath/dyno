"""Record a trusted Python predictor and grader as a standard Dyno task run."""

import json
import platform
import random
import time
import uuid
from pathlib import Path

from dyno import __version__, runner
from dyno.config import identifier
from dyno.lab import SPLITS
from dyno.results import configuration, digest, fingerprint, task_summary


def exact(answer, expected):
    return answer == expected


def evaluate(
    cases,
    predict,
    *,
    out,
    suite,
    model,
    grade=exact,
    grader_id=None,
    repeats=1,
    order_seed=100,
    split="main",
):
    """Call predict(prompt) and grade(answer, expected) on strings. Persist private v1 evidence."""
    if grade is exact:
        grader_id = "exact-v1"
    elif not grader_id or grader_id == "exact-v1":
        raise ValueError("give your grader a distinct versioned grader_id")
    for key in (model, suite, grader_id):
        identifier(key)
    if not callable(predict) or not callable(grade):
        raise ValueError("predict and grade must be callable")
    if (
        type(repeats) is not int
        or repeats < 1
        or split not in SPLITS
        or type(order_seed) is not int
    ):
        raise ValueError("invalid repeats, split or order_seed")
    tasks = {}
    for c in cases:
        if (
            not isinstance(c, dict)
            or c.keys() - {"id", "group", "prompt", "expected"}
            or not all(isinstance(c.get(k), str) for k in ("id", "prompt", "expected"))
        ):
            raise ValueError("expected string id, prompt and expected fields")
        name = identifier(c["id"])
        if name in tasks or not c["prompt"].strip():
            raise ValueError("duplicate ID or blank prompt")
        tasks[name] = dict(c, group=identifier(c.get("group", "default")), split=split)
    if not tasks:
        raise ValueError("empty suite")
    data = (json.dumps(list(tasks.values()), indent=2) + "\n").encode()
    order = []
    rng = random.Random(order_seed)
    for i in range(1, repeats + 1):
        batch = [dict(id=k, repeat=i) for k in tasks]
        rng.shuffle(batch)
        order.extend(batch)
    manifest = dict(
        schema_version=1,
        run_id=uuid.uuid4().hex,
        started=runner.now(),
        kind="sdk",
        workload="custom",
        complete=False,
        order=order,
        model=dict(alias=model),
        device=dict(target="local"),
        runtime=dict(interface="python"),
        inference=dict(protocol="python-text-v1", concurrency=1),
        evaluation=dict(
            suite=suite,
            grader=grader_id,
            split=split,
            repeats=repeats,
            order_seed=order_seed,
            budget_ms=None,
            warmups=0,
        ),
        client=dict(dyno=__version__, python=platform.python_version()),
        provenance=dict(
            dataset_hash=digest(data),
            grader_hash=fingerprint([suite, grader_id]),
            software_hash=digest(Path(__file__).read_bytes()),
        ),
    )
    manifest["fingerprint"] = fingerprint(configuration(manifest))
    path = Path(out)
    path.mkdir(mode=0o700, exist_ok=False, parents=True)
    (path / "cases.json").write_bytes(data)
    runner.write(path / "manifest.json", manifest)
    rows = []
    with (path / "trials.jsonl").open("x", encoding="utf-8") as ledger:
        for key in order:
            task = tasks[key["id"]]
            row = dict(
                key,
                group=task["group"],
                expected=task["expected"],
                attempted=True,
                turns=[],
                answer=None,
                started=runner.now(),
            )
            start = time.monotonic()
            try:
                answer = predict(task["prompt"])
                if not isinstance(answer, str):
                    raise TypeError("predict must return a string")
            except Exception:
                row.update(status="infra_error", tags=["predict_error"])
            else:
                row["answer"] = answer
            row.update(duration_s=time.monotonic() - start, finished=runner.now())
            if row["answer"] is not None:
                passed = grade(answer, task["expected"])
                if type(passed) is not bool:
                    raise TypeError("grade must return a boolean")
                row.update(
                    status="pass" if passed else "fail", tags=[] if passed else ["incorrect"]
                )
            ledger.write(json.dumps(row, allow_nan=False) + "\n")
            ledger.flush()
            rows.append(row)
    summary = task_summary(list(tasks.values()), repeats, rows, None)
    summary.update(
        complete=True,
        run_id=manifest["run_id"],
        workload="custom",
        kind="sdk",
        timing_scope="predict callable",
    )
    runner.write(path / "summary.json", summary)
    manifest.update(complete=True, finished=runner.now())
    runner.write(path / "manifest.json", manifest)
    return summary
