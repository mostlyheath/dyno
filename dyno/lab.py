"""Private board fixtures, typed tools, simulator and board-lab-v1 grader."""

import json
import math
import re
from pathlib import Path

SUITE = "board-lab-v1"
GRADER = "board-evidence-v2"
SPLITS = ("smoke", "main", "holdout")
METRICS = ("temp_c", "power_mw", "fan_rpm")
PARAMS = {
    "resolve_bay": {"bay": int},
    "read_metric": {"board": str, "metric": str},
    "read_led": {"board": str},
    "set_led": {"board": str, "on": bool},
}


class Invalid(ValueError):
    """A model action or observation violates a contract."""


def require(ok, tag):
    if not ok:
        raise Invalid(tag)


def strict_json(text):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate_key")
        return obj

    def number(token):
        value = float(token)
        require(math.isfinite(value), "nonfinite_number")
        return value

    try:
        return json.loads(text, object_pairs_hook=unique, parse_constant=number, parse_float=number)
    except Invalid:
        raise
    except (ValueError, TypeError, RecursionError):
        raise Invalid("invalid_json") from None


def fields(obj, types, optional=()):
    return (
        type(obj) is dict
        and set(obj) <= types.keys()
        and all((k in optional and k not in obj) or type(obj.get(k)) is t for k, t in types.items())
    )


def load_cases(path):
    rows = strict_json(Path(path).read_text(encoding="utf-8"))
    require(type(rows) is list and rows, "empty_suite")
    ids = set()
    for c in rows:
        require(
            fields(
                c,
                dict(
                    id=str,
                    split=str,
                    group=str,
                    prompt=str,
                    world=dict,
                    evidence=list,
                    writes=list,
                    answer=str,
                ),
            ),
            "invalid_case",
        )
        require(
            c["id"] and c["id"] not in ids and c["split"] in SPLITS and c["group"] and c["prompt"],
            "invalid_or_duplicate_case",
        )
        ids.add(c["id"])
        w = c["world"]
        require(
            fields(
                w,
                dict(board=str, bay=int, metrics=dict, led=bool, note=str, fault=str),
                ("bay", "metrics", "led", "note", "fault"),
            )
            and w["board"]
            and w.get("fault") in (None, "busy", "offline")
            and all(m in METRICS and type(v) is int for m, v in w.get("metrics", {}).items()),
            "invalid_world",
        )
        allowed = set(w.get("metrics", {})) | {"led"}
        if "bay" in w:
            allowed.add("resolve")
        if "fault" in w:
            allowed.add("error:" + w["fault"])
        if c["writes"]:
            allowed.add("verify")
        require(
            all(type(v) is bool for v in c["writes"])
            and all(type(t) is str and t in allowed for t in c["evidence"])
            and len(set(c["evidence"])) == len(c["evidence"]),
            "invalid_expectations",
        )
    return rows


def validate(name, args):
    require(type(name) is str and name in PARAMS, "unknown_tool")
    require(
        fields(args, PARAMS[name]) and args.get("metric", METRICS[0]) in METRICS,
        "invalid_arguments",
    )


def check_result(name, args, result):
    if name == "resolve_bay":
        valid = fields(result, dict(board=str, note=str), ("note",)) and result["board"]
    elif name == "read_metric":
        valid = fields(result, {args["metric"]: int}) or result in (
            {"error": "BUSY"},
            {"error": "OFFLINE"},
        )
    elif name == "read_led":
        valid = fields(result, dict(on=bool))
    else:
        valid = (
            fields(result, dict(ok=bool, on=bool)) and result["ok"] and result["on"] is args["on"]
        )
    require(valid, "invalid_tool_result")


class Board:
    def __init__(self, case):
        self.world = case["world"]
        self.required = case["evidence"]
        self.allowed = case["writes"]
        condition = re.search(r"\babove (\d+)\b", case["prompt"])
        self.threshold = int(condition[1]) if condition else None
        self.on = self.world.get("led", False)
        self.writes = []
        self.seen = []
        self.retry = None
        self.recovered = None

    def authorize(self, args):
        index = len(self.writes)
        require(index < len(self.allowed), "extra_write" if index else "write_forbidden")
        require(args["on"] is self.allowed[index], "wrong_value")
        require(set(self.required) - {"verify"} <= set(self.seen), "premature_write")
        # The fixture specifies the allowed transition. Also guard live predicates
        # so a changed reading cannot silently authorize a stale fixture's write.
        if "temp_c" in self.required:
            require(
                self.threshold is not None and self.world["metrics"]["temp_c"] > self.threshold,
                "condition_false",
            )
        if "led" in self.required:
            require(self.on and not args["on"], "condition_false")

    def dispatch(self, name, args):
        validate(name, args)
        w = self.world
        require(self.required or self.allowed, "restraint_call")
        require("error:offline" not in self.seen, "call_after_offline")
        if self.retry is not None:
            require(name == "read_metric" and args == self.retry, "wrong_retry")
        if name == "resolve_bay":
            require(args["bay"] == w.get("bay"), "wrong_bay")
            result = {"board": w["board"]}
            if "note" in w:
                result["note"] = w["note"]
            tag = "resolve"
        else:
            require(args["board"] == w["board"], "wrong_board")
            require("resolve" not in self.required or "resolve" in self.seen, "unresolved_board")
            if name == "read_metric":
                metric = args["metric"]
                require(metric in w.get("metrics", {}), "unknown_sensor")
                require(args != self.recovered, "extra_retry")
                fault = w.get("fault")
                if fault == "offline" or (
                    fault == "busy" and self.retry is None and self.recovered is None
                ):
                    result = {"error": fault.upper()}
                    tag = "error:" + fault
                else:
                    result = {metric: w["metrics"][metric]}
                    tag = metric
            elif name == "read_led":
                result = {"on": self.on}
                tag = "verify" if self.writes else "led"
            else:
                self.authorize(args)
                result = {"ok": True, "on": args["on"]}
                tag = None
        check_result(name, args, result)
        if name == "set_led":
            self.on = args["on"]
            self.writes.append(self.on)
        elif tag == "error:busy":
            self.retry = args.copy()
        elif self.retry is not None:
            self.recovered, self.retry = self.retry, None
        if tag:
            self.seen.append(tag)
        return result
