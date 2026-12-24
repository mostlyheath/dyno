# Create custom evaluations

Start with a request whose outcome you can check without another model. Put custom cases in a local JSON array. Keep sensitive datasets under `private/`.

## One complete example

Create a `private/` directory and save the following as `private/fan.json`. The board starts with its LED off. The agent must discover the board and take a live reading. Only the prompt, permitted tools and subsequent observations are shown to the model.

```json
[
  {
    "id": "fan-check-01",
    "split": "smoke",
    "group": "chain",
    "prompt": "Read the current fan speed in bay 17. Return only the integer RPM.",
    "world": {"bay": 17, "board": "D-217", "metrics": {"fan_rpm": 2280}},
    "evidence": ["resolve", "fan_rpm"],
    "writes": [],
    "answer": "2280"
  }
]
```

Run the rules baseline offline using the technician contract, then optionally test a configured agent.

```sh
python3 -m dyno run --workload extract --rules --cases private/fan.json --out runs/fan-rules
python3 -m dyno run --config config.local.json --cases private/fan.json --out runs/fan-agent
```

The rules run should pass one case. In `runs/fan-rules/trials.jsonl`, look for the host resolving bay 17 to `D-217`, reading `fan_rpm` and returning `2280`. The two workloads have different contracts. Inspect them independently. To test the grader, change both the hidden reading and the expected answer, then check that a canned response no longer passes.

## Schema and evidence

Each case needs a unique string ID, split (`smoke`, `main`, or `holdout`), group, prompt, world, evidence list, ordered boolean writes and exact string answer. The world needs a board ID. Optional fields include an integer bay, a boolean `led`, a string `note`, integer metrics and a fault (`busy` or `offline`). The answer remains a string even when the reading is numeric.

| Tag | Required observation |
|---|---|
| `resolve` | Resolve the bay before using its board |
| `temp_c`, `power_mw`, `fan_rpm` | Successful metric read. Independent reads may occur in either order. |
| `led` | LED read before changing state |
| `verify` | LED read after a permitted change |
| `error:busy` | Busy observation followed by exactly one retry of the same read |
| `error:offline` | Offline observation followed by an immediate final answer |

Empty evidence and writes prohibit any call. An ordered write list such as `[true]` allows one simulated change to the specified value only after prerequisites. Temperature guards recognize the bundled wording “above N” with an integer threshold. Conditional LED changes support turning an observed lit LED off. New kinds of conditions require explicit simulator rules and rejection tests. There is no physical device driver.

The technician suite supports one sensor per read, board IDs like `D-217`, bay spans like `bay 17`, and no writes. Stop cases have empty evidence and use `NEED_TARGET` or `UNSUPPORTED` as the expected answer. See [the fixtures](../dyno/suites/technician/technician.json). The rules parser recognizes a limited vocabulary. Matching a target span alone cannot establish user intent.

## Build an informative suite

Include paraphrases, corrections, unavailable operations, missing targets and observations that contradict cached claims. Test both sides of each threshold. Add negative tests that guess an answer, use the wrong board or attempt an unauthorized write. Keep exploratory examples separate from fresh evaluation tasks. Document which cases were used for tuning.

## Evaluate a Python function

Use the [dispatch example](../examples/custom_eval.py) from the source root to record a local prediction function with a custom grader.

```sh
python3 -m examples.custom_eval
python3 -m dyno report runs/dispatch --out runs/dispatch.html
```

Call `dyno.sdk.evaluate(cases, predict, out=..., suite=..., model=...)`. Each case has a unique string `id`, a `prompt`, an `expected` string and an optional `group`. Use simple identifiers for labels. Set `repeats`, `split` and `order_seed` to describe a batch. Split labels apply to the entire supplied collection. Keep held-out data separate.

Only the prompt goes to `predict`. Return a string. The default grader checks exact equality. A custom `grade(answer, expected)` must return a boolean. Supply a distinct `grader_id` and change it whenever scoring behavior changes. Dyno trusts that version declaration. Use a new model label for each predictor revision. Reset application state inside the callable if trials need isolation.

Dyno times prediction, excludes grading and records predictor exceptions as unscored errors without their messages. Grader exceptions leave an incomplete run. The function returns the summary. Inspect coverage and keep the full output private, including prompts, answers and expected values. Use trusted Python only. Imported evidence never loads your code.

SDK runs support reports, CSV export, the dashboard and strict comparisons between matched SDK runs. They carry no verified deployment information and cannot qualify for edge rankings.
