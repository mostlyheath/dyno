# Industrial IoT decisions

Can a small decision service handle plant dispatch requests as reliably as a chat model? This suite grades the action and unit ID together. The equipment, tickets and policies are fictional. No action controls a real system.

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

## Keep an independent holdout

Use a private JSON array with the fields below. Set `cases` to its local path and `split` to `holdout` in a fresh experiment. Use unseen wording from a separate author or representative requests with trusted labels. Freeze the rules, model settings and grader first. Keep the file and results out of public artifacts.

```json
[{"id":"sample-1","split":"holdout","group":"sensor","prompt":"Pressure at PU-572?","expected":{"action":"pressure","target":"PU-572"}}]
```

IDs use two uppercase letters, a hyphen and three digits for units. Case IDs must be unique. See the [suite implementation](../dyno/industrial.py) for the exact labels and [fixture builder](../scripts/industrial_cases.py) for public examples.
