# Dyno

**A lightweight evaluation harness for AI on the edge.**

How much of a task should you give a small model? Dyno lets you test a rules engine, one model decision, a hybrid application, or a multi-turn agent on the same requests. It records the actions, observations, final answers and elapsed time so you can inspect exactly where a system failed.

Python 3.9+ · Standard-library core · Apache 2.0

[Documentation site](https://dyno.mostlyheath.com/) · [Local guides](docs/README.md) · [CLI reference](docs/cli.md) · [Experiments](docs/experiments.md) · [Edge evaluations](docs/edge-evaluation.md)

## Try it in two commands

From the repository root, run the offline checks and a deliberately broken agent.

```sh
python3 -m dyno check
python3 -m dyno demo --out runs/demo
```

Open **`runs/demo/report.html`** in your browser. Select a failed case to compare the two traces. Everything runs locally, including the report. No credentials, model download or server required.

| Scripted agent | Passed | What changed |
|---|---:|---|
| Reference | 48/48 | Completes all 24 tasks twice |
| Regression | 40/48 | Stops after finding the board on four tasks each repeat |

The comparison should show **8 losses, 0 gains and 40 shared successes**. Use a fresh output path each time. [Read one example loss](examples/comparison.md).

<details>
<summary>Preview the interactive trial report</summary>

![Dyno showing the missing temperature read in the scripted regression](docs/demo.png)

</details>

## Test a decision under small changes

[Build a paired industrial stress test](docs/datasets.md) from 100 scenarios and five wordings each. Python computes the answer from the scenario facts. Optional model rewrites go through a separate review workflow. The default path stays offline.

```sh
python3 -m dyno generate industrial --out private/pairs
python3 -m dyno freeze private/pairs
python3 -m dyno validate private/pairs/frozen
python3 -m dyno run --workload industrial --rules --cases private/pairs/frozen/cases.json --split main --out runs/pairs
python3 -m dyno breakdown private/pairs/frozen runs/pairs
```

## Compare strategies

Test [250 industrial IoT decisions](docs/industrial.md) across eight categories with `python3 -m dyno run --workload industrial --rules --split main --out runs/plant`. Use the [industrial routing audit](docs/industrial.md#audit-the-router) to separate model performance from local coverage and spot repeated wording.

Run a [multi-workload experiment](docs/experiments.md) offline with `python3 -m dyno experiment examples/experiment.json`. Add deployment profiles to compare rules, direct model calls and hybrid routing against accuracy, latency and wrong-target limits. Use `dyno analyze` to compare saved runs without contacting a model.

With saved direct extraction runs, [simulate routing policies offline](docs/experiments.md#simulate-routing-offline) to see how many requests need a model, which readings target the wrong device and where a stronger local parser helps.

## What does a pass mean?

> Look up the current board in bay 33, then read its temperature in C. Return only the integer reading.

```text
Agent                              Simulated board
  │                                       │
  ├── resolve_bay(33) ───────────────────►│
  │◄────────────────────────────── D-904 ─┤
  ├── read_metric(D-904, temp_c) ────────►│
  │◄───────────────────────────────── 58 ─┤
  │
  └── final answer: 58      ✓ Both observations recorded
```

An agent that guesses `58` immediately fails. Dyno checks whether the agent obtained the required evidence, respected permissions and returned the exact answer. The simulator validates every action before applying it. No physical board is connected.

## Choose how much the model does

| Approach | Model responsibility | Example output |
|---|---|---|
| Local rules | None. Python matches keywords and targets. | `clarify` when several targets appear |
| Classification | Choose a sensor, ask for clarification or decline. | `{"action":"temp_c"}` |
| Extraction | Choose a sensor and identify the target. Python executes the request. | `{"action":"temp_c","target":"bay 33"}` |
| Hybrid | Resolve multiple possible targets when local rules would ask for clarification. | `bay 33` instead of an earlier, corrected bay |
| Agent | Choose every tool, handle errors and report the result. | Two tool calls followed by `58` |

Try the rules baseline on the technician suite.

```sh
python3 -m dyno run --workload extract --rules --split main --out runs/rules
python3 -m dyno failures runs/rules
python3 -m dyno report runs/rules --out runs/rules/report.html
```

The rules handle 16 of 18 requests. Inspect the two misses to see what happens when someone corrects a board or bay number.

## Test instruction following

Can the model follow two instructions in the same answer? Try an offline example with eight original Dyno prompts.

```sh
python3 -m dyno demo --suite ifeval --out runs/ifeval-demo
```

Open `runs/ifeval-demo/report.html`. The scripted regression follows 12 of 16 instructions, yet only 4 of 8 prompts pass every check. [Run the smoke suite on a model or set up the full 541-prompt IFEval benchmark](docs/ifeval.md).

## Connect a model

For an editable install, run `python3 -m pip install -e .` inside a virtual environment. You can then use `dyno` anywhere. From a checkout, `python3 -m dyno` and `python3 run.py` also work without installation.

Copy [the chat example](examples/chat.example.json) to `config.local.json`. Set the API root, served model ID and inference machine label, then try six integration tasks.

```sh
dyno doctor --config config.local.json
dyno run --config config.local.json --split smoke --out runs/smoke
dyno report runs/smoke --out runs/smoke/report.html
```

The live commands send prompts and permitted observations to your configured endpoint. Keep credentials in an environment variable and pass its name with `--key-env`. Run folders and reports can contain private data. Keep them outside version control.

## Plan a runtime comparison

Try one model on a Dragonwing IQ9 EVK with two example serving paths. This command reads local JSON files offline.

```sh
python3 -m dyno plan --profiles examples/profiles --model lfm3-1.7b --target iq9 --runtime geniex,llama-server --compute npu
```

Both examples request NPU placement. Dyno shows which settings go into the request and what evidence is missing. These profiles illustrate a proposed experiment. They make no claim about device support or measured performance. [Configure your own profiles and run the comparison](docs/getting-started.md#select-a-deployment-profile).

## Explore your run history

After the demo or any live runs, build a [local results table](docs/getting-started.md#build-a-csv-history) and an [interactive dashboard](docs/experiments.md#explore-run-history) offline.

```sh
python3 -m dyno export runs --out runs/benchmarks.csv
python3 -m dyno dashboard runs --out runs/dashboard.html
```

Each finalized run gets one row. Filter by `experiment_id` and `profile_id` to find the task scores and streaming measurements for the same deployment. Both development and edge servers produce `kind=live` rows. For deployment decisions, check the original experiment’s [edge ranking](docs/experiments.md#edge-deployment-candidates).

## What you can measure

- **Correctness and reliability** — strict passes, repeated successes, incorrect actions, missed observations and attempted unauthorized writes.
- **Speed** — client-observed task latency and successful tasks per minute, plus [serial and concurrent streaming benchmarks](docs/methodology.md#loaded-and-first-request-benchmarks).
- **Memory** — optional RSS for one local process on Linux or macOS. Unavailable measurements stay unknown.
- **Energy and temperature** — [optional Linux sensors](docs/methodology.md#linux-sensors) with explicit scope and coverage.

The bundled tasks are small, public, synthetic examples. They are useful for finding regressions. For deployment decisions, bring representative cases and run the model on the target hardware. Dyno does not infer accelerator placement, engine speed or energy use from client timings.

## Explore further

- [CI regression gates](docs/cli.md#gate-a-regression-in-ci) check accuracy, latency, safety and paired losses offline.

- [Python SDK](docs/creating-evals.md#evaluate-a-python-function) records a custom predictor and grader in the same report format.
- [Portable experiments](docs/portable.md) take the runner and cases to a disconnected device and import the results.

- [Getting started](docs/getting-started.md) covers endpoints, CLI commands, reports and comparisons.
- [Methodology](docs/methodology.md) defines the scores and the limits of comparisons.
- [Creating evaluations](docs/creating-evals.md) walks through a custom case.
- [Architecture](docs/architecture.md) explains what the model sees and where the simulator enforces policy.
- [Architecture review and roadmap](docs/roadmap.md) walks through one result, the proposed Dragonwing comparison and CSV history.
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Apache 2.0 license](LICENSE)

Future work includes accelerator memory collectors, additional runtime adapters and hardware-in-the-loop evaluation.

Dyno's code is licensed under [Apache 2.0](LICENSE). Reports embed [IBM Plex](https://github.com/IBM/plex) Sans and Mono under the [SIL Open Font License 1.1](dyno/fonts/OFL.txt). The Latin 1 web fonts come from `@ibm/plex-sans` 2.0.0 and `@ibm/plex-mono` 2.5.0.
