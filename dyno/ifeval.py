"""One user message, independently checked constraints and no tool protocol."""

# Smoke checks adapted for the standard library from Google Research's IFEval
# (Copyright 2026 The Google Research Authors, Apache License 2.0). See docs/ifeval.md.

import json
import re
import time
from pathlib import Path

from dyno.backends.scripted import Scripted, reply
from dyno.lab import require, strict_json
from dyno.protocol import ServiceError
from dyno.results import digest, fingerprint

SMOKE = Path(__file__).with_name("suites") / "ifeval/smoke.json"
REVISION = "e6890f85757dd84e27ca6df2dd30651dafad28e0"
SOURCE = {
    "evaluation_lib.py": "35decc06000718487f44d7deafa6d3f48a8ec0886281edf40162c0265b7d248c",
    "instructions.py": "60e086f5342a03ce8e18b64bbcccf86308f523c08aa826707a562150a52f3edf",
    "instructions_registry.py": "ec92d72c264f6d906978613085db262356174300370a3fffe6fefd5969ce9cfc",
    "instructions_util.py": "a73797261eee5bf447e279d82a2b700b1bdd3cb1193412dbab1270a85832bc6b",
    "data/input_data.jsonl": "67ffeee0fcb87c317c5b08a2de85557b4a7e96ada6178aa645b4954fe4b53d49",
}
FORMAT = "one verbatim user message, no system message or tools"


class Examples(Scripted):
    """Offline demo replies indexed by the public prompt."""

    def __init__(self, regression):
        self.answers = {
            c["prompt"]: c.get("regression", c["reference"]) if regression else c["reference"]
            for c in strict_json(SMOKE.read_bytes())
        }

    def generate_text(self, messages, settings):
        return reply("native", self.answers[messages[0]["content"]], 1)


def check(name, args, text):
    """Only the constraints used by Dyno's fixed, original smoke prompts."""
    if name == "punctuation:no_comma":
        return "," not in text
    if name == "keywords:existence":
        return all(re.search(word, text, re.I) for word in args["keywords"])
    if name == "startend:quotation":
        stripped = text.strip()
        return len(stripped) >= 2 and stripped[0] == stripped[-1] == '"'
    if name == "startend:end_checker":
        return text.strip().strip('"').lower().endswith(args["end_phrase"].lower())
    if name == "length_constraints:number_words":
        fewer = len(re.findall(r"\w+", text)) < args["num_words"]
        return fewer if args["relation"] == "less than" else not fewer
    if name == "detectable_content:number_placeholders":
        return len(re.findall(r"\[.*?\]", text)) >= args["num_placeholders"]
    if name == "detectable_format:number_bullet_lists":
        bullets = sum(
            len(re.findall(pattern, text, re.M)) for pattern in (r"^\s*\*[^*].*$", r"^\s*-.*$")
        )
        return bullets == args["num_bullets"]
    if name == "detectable_format:title":
        return any(t.lstrip("<").rstrip(">").strip() for t in re.findall(r"<<[^\n]+>>", text))
    if name == "detectable_format:json_format":
        block = text.strip()
        for prefix in ("```json", "```Json", "```JSON", "```"):
            block = block.removeprefix(prefix)
        try:
            json.loads(block.removesuffix("```").strip())
        except (ValueError, RecursionError):
            return False
        return True
    raise ValueError("unsupported smoke instruction")


def smoke_score(case, answer):
    lines = answer.split("\n")
    variants = [answer]
    for part in (lines[1:], lines[:-1], lines[1:-1]):
        variants.append("\n".join(part).strip())
    variants += [v.replace("*", "") for v in variants]
    results = []
    for name, args in zip(case["instruction_id_list"], case["kwargs"]):
        valid = [bool(v.strip()) and check(name, args, v) for v in variants]
        results.append(dict(id=name, strict=valid[0], loose=any(valid)))
    return results


def reference():
    """Load the optional upstream evaluator only for an explicit main run."""
    try:
        import nltk
        from absl import logging
        from instruction_following_eval import evaluation_lib as lib
        from instruction_following_eval import instructions_util
        from langdetect import DetectorFactory
    except ImportError:
        raise ValueError(
            "IFEval main requires the optional Google scorer. See docs/ifeval.md"
        ) from None
    root = Path(lib.__file__).parent
    for filename, expected in SOURCE.items():
        require(
            digest((root / filename).read_bytes()) == expected,
            f"IFEval revision mismatch for {filename}",
        )
    try:
        nltk.word_tokenize("Check tokenizer resources.")
        instructions_util.count_sentences("Ready.")
    except LookupError:
        raise ValueError("IFEval requires local NLTK punkt_tab data. See docs/ifeval.md") from None

    def score(case, answer):
        names = case["instruction_id_list"]
        item = lib.InputExample(
            key=case["key"], prompt=case["prompt"], instruction_id_list=names, kwargs=case["kwargs"]
        )
        responses = {item.prompt: answer}
        # The upstream language checker can log the full answer on detection errors.
        logger = logging.get_absl_logger()
        disabled, seed = logger.disabled, DetectorFactory.seed
        try:
            logger.disabled, DetectorFactory.seed = True, 0
            strict = lib.test_instruction_following_strict(item, responses).follow_instruction_list
            loose = lib.test_instruction_following_loose(item, responses).follow_instruction_list
        finally:
            logger.disabled, DetectorFactory.seed = disabled, seed
        return [
            dict(id=name, strict=exact, loose=relaxed)
            for name, exact, relaxed in zip(names, strict, loose)
        ]

    return root / "data/input_data.jsonl", score


def load(split):
    if split == "smoke":
        cases = strict_json(SMOKE.read_bytes())
        for key, case in enumerate(cases, 1):
            case["key"] = key
            case.pop("reference")
            case.pop("regression", None)
        score = smoke_score
    elif split == "main":
        path, score = reference()
        cases = [strict_json(line) for line in path.read_bytes().splitlines()]
    else:
        raise ValueError("IFEval supports smoke and main")
    for case in cases:
        require(
            len(case["instruction_id_list"]) == len(case["kwargs"]) > 0, "invalid instruction list"
        )
        case.update(id=f"ifeval-{case['key']}", split=split, group="instructions")
    return cases, score


def contract(split):
    main = split == "main"
    evaluation = dict(
        suite="ifeval-541" if main else "dyno-ifeval-smoke-v1",
        dataset_revision=REVISION if main else "dyno-smoke-v1",
        prompt_format=FORMAT,
        grader="google-ifeval" if main else "dyno-ifeval-v1",
        max_turns=1,
    )
    source = digest(Path(__file__).read_bytes())
    if main:
        from importlib.metadata import version

        evaluation.update(
            language_seed=0, dependencies={k: version(k) for k in ("langdetect", "nltk")}
        )
    provenance = dict(
        grader_hash=fingerprint([source, SOURCE if main else None]),
        policy_hash=fingerprint(FORMAT),
        tool_schema_hash=None,
        protocol_hash=source,
    )
    return evaluation, provenance


def trial(backend, case, settings, score):
    backend.reset()
    start = time.monotonic()
    try:
        response = backend.generate_text([dict(role="user", content=case["prompt"])], settings)
    except ServiceError as error:
        return dict(
            status="infra_error",
            tags=[error.tag],
            group=case["group"],
            duration_s=time.monotonic() - start,
            turns=[dict(turn=1, error=error.tag)],
        )
    # Stop timing before local scoring. Score the actual text before redacting the ledger.
    elapsed = time.monotonic() - start
    message = response["message"]
    reason = response["finish_reason"]
    text = message.get("content")
    invalid = not isinstance(text, str) or message.get("tool_calls") or reason == "tool_calls"
    checks = score(case, "" if invalid else text)
    failed = [c["id"] for c in checks if not c["strict"]]
    truncated = True if reason == "length" else False if reason == "stop" else None
    row = dict(
        status="fail" if failed else "pass",
        tags=(["invalid_text_response"] if invalid else []) + failed,
        duration_s=elapsed,
        group=case["group"],
        answer=text if isinstance(text, str) else None,
        turns=[dict(turn=1, usage=response["usage"], finish_reason=reason)],
        instructions=checks,
        truncated=truncated,
    )
    return row if isinstance(backend, Scripted) else backend.clean(row)
