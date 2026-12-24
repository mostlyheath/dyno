# Dyno documentation

Dyno measures how a model or application handles a task. For a technician request, you can let local rules choose the sensor, ask a model to extract a target, or let an agent manage the whole exchange. The sensor and its readings are simulated. For a live run, the inference server and the time you wait for its response are real.

## Start with one question

| I want to… | Start here |
|---|---|
| See why a correct-looking answer failed | [Inspect a deliberate regression](getting-started.md#first-five-minutes) |
| Connect an inference server | [Choose a profile](getting-started.md#select-a-deployment-profile) or [use a single config](getting-started.md#compare-two-agent-deployments) |
| Create adversarial pairs and review generated requests | [Dataset generation and review](datasets.md) |
| Evaluate industrial dispatch decisions | [Industrial IoT suite](industrial.md) |
| Compare local rules, a decision model and a chat model | [Run a strategy experiment](experiments.md) |
| Try routing changes without sending new requests | [Simulate policies from saved responses](experiments.md#simulate-routing-offline) |
| Test a device that my development machine cannot reach | [Run a local edge evaluation and bring the results back](edge-evaluation.md) or [carry a Python archive](portable.md) |
| Write a case with a verifiable answer | [Create a board or technician task](creating-evals.md) |
| Check formatting and instruction adherence | [Run the IFEval smoke suite or full benchmark](ifeval.md) |
| Understand a score, percentile or paired test | [Read the methodology](methodology.md) |
| Look up a command or diagnose a failed run | [CLI reference](cli.md) |

## Run an experiment without a model

From a source checkout with Python 3.9 or newer, run these commands once. Use a fresh directory when repeating the exercise. The first command prints the plan without creating any files.

```sh
python3 -m dyno experiment examples/experiment.json --dry-run
python3 -m dyno experiment examples/experiment.json --out runs/first-study
python3 -m dyno failures runs/first-study/technician-extract/rules
python3 -m dyno report runs/first-study/technician-extract/rules --out runs/first-study/extraction.html
python3 -m dyno export runs/first-study --out runs/first-study/history.csv
```

Open **`runs/first-study/report.md`**. The [experiment definition](../examples/experiment.json) runs two workloads. Classification checks the chosen action. Extraction also checks the target and executes the plan. Both score 48/54 on these fixtures, but the checks differ. Each workload has 18 requests repeated three times.

Open **`runs/first-study/extraction.html`** and search for `tech-main-18`. The technician corrects bay 11 to bay 12. The parser sees two bays and asks for clarification. It misses that request on all three repeats. A second correction accounts for the other three failures.

Now inspect **`results.json`**. The rules pass the example's 85% accuracy threshold, so `ranking` includes `rules`. The empty `edge_ranking` is expected. This exercise ran entirely in Python and measured no inference hardware. The two rows of **`history.csv`** summarize the two workloads.

## Work with the project

- [Architecture and wire formats](architecture.md) explain what leaves the client and what stays in the simulator.
- [Security and data handling](../SECURITY.md) cover credentials, private prompts and saved artifacts.
- [Contributing](../CONTRIBUTING.md) covers offline tests and packaging. The [changelog](../CHANGELOG.md) records implemented changes and the [roadmap](roadmap.md) describes proposed experiments.
