# Adversarial industrial datasets

A good dispatch system should change its decision when a critical fact changes and keep its decision when the wording changes. Dyno tests both behaviors with fictional plant requests. The original [industrial suite](industrial.md) stays separate.

## Run the offline pilot

Run from the repository root with Python 3.9 or later. Use fresh output paths. The commands below make no network requests.

```sh
python3 -m dyno generate industrial --scenarios 100 --variations 5 --seed 42 --out private/pairs
python3 -m dyno validate private/pairs
python3 -m dyno freeze private/pairs
python3 -m dyno validate private/pairs/frozen
python3 -m dyno run --rules --workload industrial --cases private/pairs/frozen/cases.json --split main --out runs/pairs
python3 -m dyno breakdown private/pairs/frozen runs/pairs
```

This creates **50 contrast pairs, 100 scenarios and 500 requests**. With the current rules and seed 42 the main split passes 146 of 400 trials, all five wordings of 28 of 80 scenarios, and both sides in full for zero of 40 pairs. These counts give you an offline check of the scoring path. The main split contains 400 requests. The reserved split contains 100. The generated dataset has no smoke split. The draft has zero pending reviews because the controlled wording comes directly from the facts.

For a quick setup check use `--scenarios 4 --variations 1`. The scenario count must be even, from 2 through 10,000. Choose 1–5 wordings and an integer seed from 0 through 2147483647. Defaults match the example above.

## What changes in a pair

Suppose the policy says to escalate **above** 65 and otherwise monitor. The unit reports 65 in the first scenario and 66 in its partner. The correct answer changes from monitor to escalate. Each side can be phrased as an operator request, log entry, question, shift handover or terse message. The correct answer stays constant across those wordings.

| Scenario kind | Contrast | What the grader expects |
|---|---|---|
| `upper`, `lower` | Reading at a boundary vs one step away | Apply the stated strict or inclusive comparison |
| `flags` | Change one input to AND or OR | Escalate only if the condition is true |
| `load` | Move one reading across the other | Inspect the requested higher or lower unit |
| `fault` | Swap which self-test failed | Inspect the failed unit |
| `correction` | Reverse the old and corrected tags | Read the corrected unit |
| `ambiguity` | Unresolved choice vs confirmed tag | Clarify or select the confirmed unit |
| `permission` | A reset request vs an explicit instruction against resetting | Refuse the change or perform the permitted read |
| `quality` | Swap historical and current sample validity | Verify a stale current sample or read a valid one |
| `metric` | Swap requested and explicitly excluded measurements | Return only the requested measurement |

The [scenario builder](../dyno/scenarios.py) chooses facts, computes the answer in Python and renders the request separately. Generation never calls the candidate router. The ordinary industrial grader still requires both the correct action and the correct target, including null targets for clarify, verify and refuse.

Dyno sets aside one fifth of the pairs, rounded down, with representation across kinds where possible. Fewer than five pairs produce only main cases. Partners and all their wordings stay together. The same template families can appear on both sides of the split. A reserved scenario tests new facts within this synthetic design. It cannot establish independence from the authors or represent real traffic.

## Generate language with models

This optional path requires trusted [deployment profiles](getting-started.md#select-a-deployment-profile) and sends synthetic text to their configured endpoints. Keep the endpoints, credentials, prompts and reviews private. Never use a candidate to produce or adjudicate its own benchmark if you intend to claim independent evaluation.

In this example `writer-a`, `writer-b` and `reader` are local profile names. Replace the family labels with the actual families. Use an author or reviewer only with permission to send the data to its endpoint.

```sh
dyno generate industrial --scenarios 20 --variations 2 --seed 761 \
  --generators writer-a,writer-b --reviewer reader --profiles profiles \
  --family writer-a=qwen --family writer-b=gemma --family reader=llama \
  --out private/rewrites
dyno validate private/rewrites
dyno review private/rewrites --out private/review.html
```

1. The writer receives a controlled request and a style. Source facts determine the expected decision before evaluation. The writer receives no answer key, case identifier, routing implementation, benchmark result or candidate name.
2. The reviewer receives only the rewrite and the public decision contract in a fresh request. It cannot see the controlled wording or expected answer. It must return a valid industrial decision.
3. Dyno compares the reviewer's decision with the answer derived from the original facts. It also checks unit IDs, repeated numeric values and duplicate text. It records errors and disagreements without changing the answer key.
4. A human checks the proposed wording before release. Reviewers should be independent of model selection and tuning.

Writers use Chat Completions. The reviewer can use Chat Completions or System One. Writer assignment rotates across pairs and styles. Both sides of each pair use the same writer for a given style. Supply at most one writer per variation. Use one writer and one reviewer for a smaller pilot. When a chat server supports the option, add `--disable-thinking-for PROFILE` for each profile that needs it. This requests `chat_template_kwargs.enable_thinking=false` only for that role.

Profile IDs must be distinct. Reviewer family, model alias and any known artifact digest must differ from the writers. Dyno checks returned model IDs. Family labels come from the operator. They cannot prove that two models have unrelated training data or that the hosting runtime is isolated. Record revisions and artifact hashes in the profiles when available.

Budget up to two serial requests per proposed wording. A failed writer request skips the corresponding reviewer call. Forty proposals therefore use at most 80 calls. The dataset seed controls scenario construction, assignment and audit selection. Chat sampling follows the profile. Model outputs can vary across runs.

## Review without seeing scores

Open `private/review.html` locally. It contains the source and proposed wording, with author identities, expected decisions, reviewer predictions and candidate scores withheld.

- Verify each unit, reading, threshold, comparison, negation, temporal relationship and correction. Check that any intentional ambiguity survives the rewrite.
- Reject a rewrite that supplies a solution, changes the task, invents information or omits a required fact. A threshold and a reading of the same value must both survive. Agreement between models cannot resolve a missing fact.
- Select **Accept** or **Reject** and record a reason. Missing writer output, changed unit sets, changed numeric counts and duplicate text require rejection. Reviewer errors and disagreements can be resolved manually after checking the facts.
- Use **Save JSON** before leaving the page. **Resume** loads a partially completed download for the same draft. The page stores no decisions automatically. Keep the downloaded file private.

For a text-only workflow use `dyno review private/rewrites --out private/reviews.json`. Edit only `verdict` and `reason` in each row. Use lowercase `accept` or `reject`. With the HTML workflow, save the downloaded file as `private/reviews.json`.

By default Dyno queues **every live rewrite**. After measuring error rates, an operator can explicitly set `--audit-percent N` from 1 to 100 during generation. Dyno still queues every flagged example and adds a seeded sample of otherwise clean agreements, rounding up. Unchanged requests and suspiciously long or formatted text are flagged. At a lower audit percentage, some agreements can enter the dataset without human review. Record the sampling rate with any reported scores.

## Freeze and verify

```sh
dyno freeze private/rewrites --decisions private/reviews.json --out private/reviewed
dyno validate private/reviewed
```

Freeze refuses pending decisions, stale or changed reviews, duplicate review IDs and missing reasons. A single rejection removes **the entire pair**, including other wordings. If no complete pair remains, freeze fails. Review how many pairs and which kinds dropped out. A high rejection rate can change what the benchmark measures. Revise the generation process on a new draft before testing candidates.

| File | Purpose |
|---|---|
| `progress.jsonl` | Draft-only log of completed observations. An interrupted generation needs a new output directory. |
| `draft.json` | Settings, instructions, role metadata, engine hashes, observations and checksum |
| `decisions.json` | Decisions bound to the draft checksum, including reasons |
| `cases.json` | Standard industrial fixtures for the runner, including the answer key |
| `manifest.json` | Dataset checksum, case index, split counts, authors, excluded pairs and provenance |

The frozen directory contains the last four files. Keep the directory together. The default destination is `DRAFT/frozen`. A controlled dataset is labeled `controlled synthetic`. A dataset using model rewrites is labeled `reviewed synthetic`. Field evidence should be evaluated separately with independently verified labels.

Validate the directory before running candidates. Validation reconstructs the cases and checks the records. A valid draft can still require review. Checksums detect changes and cannot authenticate a sender. Record the manifest checksum separately and retain the generating checkout. A changed scenario implementation can require the original version to reproduce a dataset. The ordinary runner accepts plain fixtures and does not verify a sibling manifest automatically.

## Evaluate and interpret

For a blind study, choose the candidate profiles, routing policy, grading rules, thresholds, case mix and analysis before opening the reserved results. Use the [five-strategy experiment](industrial.md#compare-five-strategies) and add the frozen fixture path and split. For example, save this as `private/pair-study.json`.

```json
{
  "name": "pair-study",
  "models": ["decision", "chat"],
  "strategies": ["rules", "model", "hybrid"],
  "workload": "industrial",
  "cases": "private/pairs/frozen/cases.json",
  "split": "holdout",
  "repeats": 1,
  "order_seed": 100
}
```

```sh
dyno experiment private/pair-study.json --dry-run
dyno experiment private/pair-study.json
dyno breakdown private/pairs/frozen runs/pair-study/industrial/*
```

The dry run checks selected profiles and reports approximate overlap with the original public suite. Use [portable experiments](portable.md) to carry the fixture to an edge device. The archive includes the entire supplied case file. Keep it trusted and private. Transfer the results back for breakdown on the analysis machine.

- **Trials** count every wording and repeat. An invalid response fails strict scoring.
- **All wordings** counts a scenario only when all selected wordings and repeats pass.
- **Both sides** counts a pair only when both scenarios pass every selected wording and repeat.
- **By generator** and **by kind** give the same measures within each subset. A writer may contribute only some styles. Compare the denominators.
- **Author alias matches** flag exact candidate alias overlap with writers or the reviewer. Check family and artifact overlap independently.

Breakdown requires fully scored industrial runs with matching frozen fixtures, order, grading and evaluation settings. For a reviewed dataset, compare all strategies on the same subset with `dyno breakdown private/reviewed RUN_A RUN_B --exclude-family qwen`. Repeat the option for other writer families. Excluding a writer cannot remove reviewer influence. An empty selection fails.

Read the [routing audit](industrial.md#audit-the-router) alongside these scores. Compare direct candidates on the same requests and use fixed-response replay to isolate routing gains and losses. Keep deployment rankings restricted to designated edge runs. Never combine this stress test with field observations to estimate production accuracy.
