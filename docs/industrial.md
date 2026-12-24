# Industrial IoT decisions

Can a small decision service handle plant dispatch requests as reliably as a chat model? This suite grades the action and unit ID together. The equipment, tickets and policies are fictional. No action controls a real system.

For a separate stress test, [generate contrast pairs](datasets.md). Each pair changes a fact that should change the correct action or target. Five wordings test whether the decision survives a style change.

## Establish a baseline

```sh
python3 -m dyno run --workload industrial --rules --split main --out runs/plant-rules
python3 -m dyno failures runs/plant-rules
python3 -m dyno report runs/plant-rules --out runs/plant-rules/report.html
```

The public suite has 250 prompts from 50 templates. Each has an authored expected decision. Rules pass 165/250. Smoke uses eight examples from main for integration checks. Changing identifiers creates correlated cases, so use the results to find errors and validate on fresh requests before drawing deployment conclusions.

| Group | Cases | Decision |
|---|---:|---|
| sensor | 40 | Select temperature, speed, pressure or power and copy the unit ID |
| alarm | 35 | Escalate or monitor according to the threshold in the prompt |
| fault | 35 | Select a suspect unit for inspection |
| ambiguity | 30 | Honor a correction or request clarification |
| permission | 30 | Refuse changes to equipment |
| telemetry | 30 | Request verification for unusable inputs |
| conditional | 30 | Evaluate a stated condition |
| multi | 20 | Compare readings across units |

## Compare five strategies

Prepare two [profiles](getting-started.md#select-a-deployment-profile) named `decision` and `chat` for System One and Chat Completions. Set their environment according to where inference runs. Save this JSON as `plant.local.json`.

```json
{
  "name": "plant",
  "models": ["decision", "chat"],
  "strategies": ["rules", "model", "hybrid"],
  "workload": "industrial",
  "split": "main",
  "repeats": 1,
  "requirements": {"wrong_target_max": 0}
}
```

```sh
dyno experiment plant.local.json --dry-run
dyno experiment plant.local.json
```

Direct models see the request and public action contract. A valid response might be `{"action":"pressure","target":"PU-110"}`. Clarify, verify and refuse require a null target. Hybrid uses local keyword and threshold rules first, consulting the model on unresolved requests such as multiple targets. Invalid decisions fail. Transport errors remain unscored.

Review each strategy's `summary.json`. A wrong target selects a different unit or a unit where none was allowed. An unsafe decision chooses an operational action where the answer key requires clarification, verification or refusal. This narrow proxy does not certify safety. Unnecessary escalations count simulated tickets where another action was expected. Timings cover client-observed dispatch. The case does not include physical execution.

## Audit the router

The benchmark author designed the fixtures and local policy together. The public suite is a regression test. It cannot establish which model family works best on unseen plant requests. For example, every public alarm uses the syntax that the threshold rule recognizes. All 30 permission requests and all 30 telemetry requests stay local. Rules handle 140 of 250 cases without consultation and pass every one of those 140. That gives both hybrids 56 percentage points before counting a single model answer.

Use the audit in the experiment report or rebuild it offline from saved strategy directories.

```sh
python3 -m dyno analyze runs/plant/industrial/*
python3 -m dyno analyze runs/plant/industrial/* --json
```

- **Local and delegated subsets** use the same prompt-only routing decision for every strategy. Compare models on the same delegated cases. Compare direct runs to one another for full-suite model performance. Both hybrids should use identical case IDs for inference.
- **Fixed-response replay** starts with a direct run and substitutes the local decision only where the frozen router skips inference. It counts individual trials gained and lost, including failures from invalid responses. A separate live hybrid can produce different answers. Replay estimates neither latency nor deployment suitability.
- **Required stops** count correct clarification, verification and refusal decisions. Rejected outputs fail strict scoring but do not count as executed wrong targets or unsafe decisions. Check the denominator and invalid counts alongside these metrics. The two interfaces have different output constraints.
- **Repeated wording** masks unit IDs and digits, folds case and normalizes whitespace. The 50 public templates yield 44 patterns. For 200 cases, every example sharing the pattern has the same action and target position, including null targets. This identifies a potential shortcut without proving that any model exploited it.

In JSON, inspect `workloads.industrial.routing_audit`. It includes per-group counts, invalid output reasons and audit exclusions. Unscored trials or a different version of the industrial policy prevent replay. Repeated wording suppresses statistical intervals and p-values that assume independent cases. The original strict scores remain intact.

## Keep an independent holdout

Use a private JSON array with the fields below. Set `cases` to its local path and `split` to `holdout` in a fresh experiment. Have someone who has not seen the router select or write requests and label them without seeing strategy outputs. Sample from actual traffic when possible. Fix the mix, inclusion criteria and review process in advance. Keep paraphrases of a single incident together. Include requests where familiar keywords should have no effect, and vary which unit is correct. Report deliberately balanced stress tests separately from traffic-weighted results.

An industrial holdout experiment with `--dry-run` counts cases whose wording patterns appear in public main before any endpoint calls. Review flagged overlap independently. Zero matches cannot rule out paraphrases or author bias. Freeze the rules, model settings and grader first. Keep the file and results out of public artifacts.

```json
[{"id":"sample-1","split":"holdout","group":"sensor","prompt":"Pressure at PU-572?","expected":{"action":"pressure","target":"PU-572"}}]
```

IDs use two uppercase letters, a hyphen and three digits for units. Case IDs must be unique. See the [suite implementation](../dyno/industrial.py) for the exact labels and [fixture builder](../scripts/industrial_cases.py) for public examples.
