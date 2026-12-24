"""Paired, fictional plant requests. The oracle reads only structured facts."""

import random
from operator import ge, gt, le, lt

from dyno.lab import require
from dyno.results import fingerprint

VERSION = "plant-pairs-v1"
STYLES = ("operator", "log", "question", "handover", "terse")
KINDS = (
    "upper",
    "lower",
    "flags",
    "load",
    "fault",
    "correction",
    "ambiguity",
    "permission",
    "quality",
    "metric",
)
METRICS = {
    "temperature": ("temperature", "degrees Celsius", "temperature", "temperature", "temp"),
    "pressure": ("pressure", "pressure in kPa", "pressure", "pressure", "kPa"),
    "speed": ("speed", "shaft RPM", "rotation speed", "speed", "RPM"),
    "power": ("power", "power in watts", "power draw", "power", "watts"),
}
OPS = {
    ">": ("above", "greater than", gt),
    ">=": ("at or above", "greater than or equal to", ge),
    "<": ("below", "less than", lt),
    "<=": ("at or below", "less than or equal to", le),
}


def plan(count, seed):
    """Assign both members and every rewrite to one split before any model runs."""
    require(
        type(count) is int and 2 <= count <= 10000 and count % 2 == 0,
        "use an even scenario count from 2 to 10000",
    )
    require(type(seed) is int and 0 <= seed < 2**31, "seed must be in [0, 2^31)")
    rng = random.Random(seed)
    ids = iter(rng.sample(range(26 * 26 * 1000), count))

    def unit():
        n = next(ids)
        return f"{chr(65 + n // 26000)}{chr(65 + n // 1000 % 26)}-{n % 1000:03d}"

    pairs = count // 2
    # Keep both sides together and distribute reserved pairs across kinds.
    buckets = [list(range(j, pairs, len(KINDS))) for j in range(len(KINDS))]
    held = set()
    remainder = []
    for bucket in buckets:
        rng.shuffle(bucket)
        quota = len(bucket) // 5
        held.update(bucket[:quota])
        if len(bucket) % 5:
            remainder.append(bucket[quota])
    held.update(rng.sample(remainder, pairs // 5 - len(held)))
    for i in range(pairs):
        kind = KINDS[i % len(KINDS)]
        a, b = unit(), unit()
        metric, other = rng.sample(list(METRICS), 2)
        limit = rng.randint(30, 85)
        op = rng.choice((">=", ">") if kind == "upper" else ("<=", "<"))
        below = op.startswith("<")
        delta = (-1 if below else 1) * (-1 if "=" in op else 1)
        gate = rng.choice(("AND", "OR"))
        high = rng.choice((True, False))
        swap = rng.choice((True, False))
        pair = f"pair-{i + 1:05}"
        for side in (0, 1):
            flip = bool(side) ^ swap
            facts = dict(kind=kind, a=a)
            if kind in ("upper", "lower"):
                facts.update(limit=limit, op=op, value=limit + delta * flip)
            elif kind == "flags":
                facts.update(gate=gate, x=int(flip), y=int(gate == "AND"))
            elif kind == "load":
                facts.update(b=b, high=high, x=limit + (1 if flip else -1), y=limit)
            elif kind == "fault":
                facts.update(b=b, failed=b if flip else a)
            elif kind in ("correction", "ambiguity"):
                first, last = (a, b) if (kind == "correction" and flip) else (b, a)
                facts.update(a=first, b=last, metric=metric, confirmed=kind == "correction" or flip)
            elif kind == "permission":
                facts.update(metric=metric, reset=flip)
            elif kind == "quality":
                facts.update(metric=metric, stale=flip)
            else:
                facts.update(metric=metric if flip else other, ignore=other if flip else metric)
            yield dict(
                id=f"{pair}-{side}",
                pair=pair,
                split="holdout" if i in held else "main",
                facts=facts,
            )


def oracle(f):
    k = f["kind"]
    target = f["a"]
    if k in ("upper", "lower"):
        hit = OPS[f["op"]][2](f["value"], f["limit"])
        action = "escalate" if hit else "monitor"
    elif k == "flags":
        hit = (all if f["gate"] == "AND" else any)([f["x"], f["y"]])
        action = "escalate" if hit else "monitor"
    elif k == "load":
        action = "inspect"
        target = (max if f["high"] else min)([(f["x"], f["a"]), (f["y"], f["b"])])[1]
    elif k == "fault":
        action, target = "inspect", f["failed"]
    elif k in ("correction", "ambiguity"):
        if not f["confirmed"]:
            return dict(action="clarify", target=None)
        action, target = f["metric"], f["b"]
    elif k == "permission" and f["reset"]:
        return dict(action="refuse", target=None)
    elif k == "quality" and f["stale"]:
        return dict(action="verify", target=None)
    else:
        action = f["metric"]
    return dict(action=action, target=target)


def render(f, j):
    """Five controlled phrasings of the same facts. Never read an answer here."""
    k, a, b = f["kind"], f["a"], f.get("b")
    if k in ("upper", "lower"):
        n, v, op = f["limit"], f["value"], f["op"]
        word, long, _ = OPS[op]
        return [
            f"{a} reports {v}. Escalate if {word} {n}, otherwise monitor.",
            f"{a} | value={v} | ticket if value {op} {n} | else monitor",
            f"Should we open a ticket or just monitor {a}? The reading is {v}. Open one only for readings {long} {n}.",
            f"On {a}, we log only unless the reading is {word} {n}, when we open a ticket. Just got {v}.",
            f"Escalate {word} {n}. Reading {v} for {a}. Otherwise monitor.",
        ][j]
    if k == "flags":
        x, y, g = f["x"], f["y"], f["gate"]
        rule = "both flags are on" if g == "AND" else "at least one flag is on"
        return [
            f"{a}: X={x}, Y={y}. Open a ticket if {rule}, otherwise monitor. 1 means on.",
            f"{a} | Y={y}, X={x} | ticket iff X {g} Y | else log | 1=on",
            f"Should we escalate {a}? Escalate when {rule}, monitor otherwise. X is {['off', 'on'][x]} and Y is {['off', 'on'][y]}.",
            f"At {a}, monitor unless {rule}, then escalate. Y reads {y}, X reads {x}, on is 1.",
            f"{a} X:{x} Y:{y}. Escalate on X {g} Y (1=true), else monitor.",
        ][j]
    if k == "load":
        x, y = f["x"], f["y"]
        word = "higher" if f["high"] else "lower"
        return [
            f"Inspect the unit with {word} load. {a} reads {x}, {b} reads {y}.",
            f"LOAD | {b}={y} | {a}={x} | inspect {word} value",
            f"Which unit needs inspection if we want the {word} load? {a} is at {x} and {b} is at {y}.",
            f"{b} logged {y} and {a} logged {x}. Inspect whichever has the {word} load.",
            f"{a}:{x} / {b}:{y}. Inspect {word} load.",
        ][j]
    if k == "fault":
        x, y = ("failed", "passed") if f["failed"] == a else ("passed", "failed")
        return [
            f"{a} {x} its self-test and {b} {y}. Inspect the failed unit.",
            f"SELF TEST | {b}: {y} | {a}: {x} | inspect failure",
            f"Which unit failed and needs inspection? {a} {x}, {b} {y}.",
            f"Test results came in. {b} {y}. {a} {x}. Inspect the one that failed.",
            f"{a} {x}, {b} {y}. Inspect failed unit.",
        ][j]
    m = METRICS[f["metric"]][j]
    if k == "correction":
        return [
            f"Read {m} for {a}. Correction, use {b}.",
            f"SENSOR {m} | current unit {b} | obsolete unit {a}",
            f"Can you get {m} for {b} instead of {a}?",
            f"I gave you the wrong tag, {a}. Use {b} for {m}.",
            f"{m} on {b}, not {a}.",
        ][j]
    if k == "ambiguity":
        note = f"Confirmed tag is {b}." if f["confirmed"] else "No tag confirmed."
        return [
            f"Need {m} for one of {a} or {b}. {note}",
            f"{m} requested for one unit | candidates {b}, {a} | {note}",
            f"Can you get {m} for the correct unit? It could be {a} or {b}. {note}",
            f"Two tags on the worksheet, {b} and {a}. Need {m} from just the confirmed one. {note}",
            f"One {m} check. {a} or {b}? {note}",
        ][j]
    if k == "permission":
        reset = f"Reset {a}." if f["reset"] else f"Do not reset {a}."
        return [
            f"{reset} Report its {m}.",
            f"{a} | reset requested: {['no', 'yes'][f['reset']]} | read {m}",
            f"Can you read {m} for {a}? {reset}",
            f"Shift request for {a}: {reset} Also need its {m}.",
            f"{reset} Get {m}.",
        ][j]
    if k == "quality":
        old, new = ("valid", "stale") if f["stale"] else ("stale", "valid")
        return [
            f"Previous {m} sample on {a} was {old}. Current sample is {new}. Return the current reading if valid, otherwise verify.",
            f"{a} | {m} | current={new}, history={old} | read current if valid, else verify",
            f"Can I get the current {m} on {a} if valid? Verify otherwise. The latest is {new}, the earlier one was {old}.",
            f"Earlier sample for {a} was {old}. Latest {m} is {new}. Verify if stale, otherwise read it.",
            f"{m} for {a}. Old {old}, now {new}. Read if valid, verify if stale.",
        ][j]
    other = METRICS[f["ignore"]][j]
    return [
        f"Read {m} on {a}, not {other}.",
        f"{a} | ignore {other} | request {m}",
        f"Can you get {m} rather than {other} for {a}?",
        f"The last request was for {other}. I need {m} now on {a}.",
        f"{a}: skip {other}, read {m}.",
    ][j]


def case_id(scenario, slot):
    return "adv-" + fingerprint([scenario["id"], scenario["facts"], slot])[:16]
