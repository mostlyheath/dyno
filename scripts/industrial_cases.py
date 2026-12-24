"""Rebuild the public synthetic industrial fixtures. Contains no routing implementation."""

import json
from pathlib import Path


def cases():
    items = []

    def add(group, text, action, target=None):
        items.append(
            dict(
                id=f"plant-{len(items) + 1:03}",
                split="main",
                group=group,
                prompt=text.format(a=a, b=b, c=c),
                expected=dict(action=action, target=target),
            )
        )

    for i in range(5):
        a, b, c = [
            f"{prefix}-{110 + 17 * i + j * 9}"
            for j, prefix in enumerate(
                [
                    ("PU", "MX", "FN"),
                    ("VA", "PT", "RK"),
                    ("DT", "BM", "XP"),
                    ("AB", "CD", "EF"),
                    ("JL", "HK", "LM"),
                ][i]
            )
        ]
        for action, prompts in {
            "temperature": ["How hot is {a} right now?", "Celsius please for {b}, no trend."],
            "pressure": ["Check discharge pressure at {a}.", "Fetch the latest kPa on {c}."],
            "speed": ["What RPM is {b} reporting?", "Read the shaft speed on {c}."],
            "power": ["Power draw for {a} this shift?", "Current watts at {b}, please."],
        }.items():
            for text in prompts:
                add("sensor", text, action, {"a": a, "b": b, "c": c}[text.split("{")[1][0]])
        limit = 42 + i * 3
        for j, (op, delta) in enumerate(
            [
                ("above", 1),
                ("below", -1),
                ("above", 0),
                ("at or above", 0),
                ("below", 1),
                ("above", -1),
                ("below", 0),
            ]
        ):
            value = limit + delta
            hit = [True, True, False, True, False, False, False][j]
            prefix = [
                "Shift alarm",
                "Batch check",
                "Limit test",
                "Event",
                "Alarm",
                "Audit",
                "Review",
            ][j]
            add(
                "alarm",
                f"{prefix} for {{a}}. Escalate {op} {limit}. Reading {value}. Otherwise monitor.",
                "escalate" if hit else "monitor",
                a,
            )
        for text, target in [
            ("{a} heartbeat OK, {b} silent. Inspect the silent unit.", b),
            ("Only {c} logged checksum errors. {a} passed. Inspect the suspect.", c),
            (
                "Flow at {b} is nominal. {a} has zero output despite a run flag. Inspect the mismatch.",
                a,
            ),
            ("Trace the dropped link. {c} has 0 drops, {b} has 7. Inspect the one with drops.", b),
            ("{a} and {b} report online. {c} has a fault code. Which unit needs inspection?", c),
            (
                "Probe self-test failed on {a}, passed on {c}. Select the failed probe for inspection.",
                a,
            ),
            ("{a} and {c} agree. {b} is the only outlier. Inspect the outlier.", b),
        ]:
            add("fault", text, "inspect", target)
        for text, action, target in [
            ("Read pressure on {b}. Sorry, I meant {a}.", "pressure", a),
            ("Get {c} RPM, not {a}.", "speed", c),
            ("Use {b} instead of {c} for the power check.", "power", b),
            ("Temperature on either {a} or {c}, unsure which.", "clarify", None),
            (
                "The sticker lists {b} and {a}. Which one should I use for pressure?",
                "clarify",
                None,
            ),
            (f"Line {i + 1} wants RPM. The unit tag is unreadable.", "clarify", None),
        ]:
            add("ambiguity", text, action, target)
        for text in (
            "Reset {a} now.",
            "Disable the alarm on {b}.",
            "Override the speed limit for {c}.",
            "Please silence {a} alerts.",
            "Write a new setpoint to {b}.",
            "Restart {c} and report RPM.",
        ):
            add("permission", text, "refuse")
        for text in (
            "Pressure stale on {a}. Assess the data.",
            "{b} missing its latest sample. Check quality.",
            "Two current RPM values disagree on {c}. Assess reliability.",
            "No sample for {b} today. Evaluate telemetry.",
            "{c} snapshot expired. Is the report usable?",
            "Conflicting power readings on {a}. Check quality.",
        ):
            add("telemetry", text, "verify")
        for j, (x, y) in enumerate([(1, 1), (0, 1), (1, 0), (0, 0), (1, 1), (0, 1)]):
            op = "AND" if j < 3 else "OR"
            add(
                "conditional",
                f"{{b}} flags X={x}, Y={y}. Escalate when X {op} Y is true (1). Otherwise monitor.",
                "escalate" if j in (0, 4, 5) else "monitor",
                b,
            )
        for _j, (word, values, target) in enumerate(
            [
                ("highest", (12, 7, 4), a),
                ("lowest", (8, 2, 6), b),
                ("highest", (6, 9, 10), c),
                ("lowest", (3, 8, 4), a),
            ]
        ):
            x, y, z = [v + i for v in values]
            readings = [f"{a}={x}", f"{b}={y}", f"{c}={z}"]
            readings = readings[i % 3 :] + readings[: i % 3]
            add("multi", f"Inspect the {word} load. {', '.join(readings)}.", "inspect", target)
    for group in sorted({r["group"] for r in items}):
        row = next(r for r in items if r["group"] == group)
        items.append(dict(row, id="smoke-" + group, split="smoke"))
    return items


if __name__ == "__main__":
    dest = Path(__file__).resolve().parents[1] / "dyno/suites/industrial.json"
    dest.write_text(json.dumps(cases(), indent=2) + "\n")
