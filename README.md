# Dyno

**A lightweight evaluation harness for AI on the edge.**

How much of a task should you give a small model? Dyno lets you test a rules engine, one model decision, a hybrid application, or a multi-turn agent on the same requests. It records the actions, observations, final answers and elapsed time so you can inspect exactly where a system failed.

Python 3.9+ · No runtime dependencies · Apache 2.0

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

## Connect a model

For an editable install, run `python3 -m pip install -e .` inside a virtual environment. You can then use `dyno` anywhere. From a checkout, `python3 -m dyno` and `python3 run.py` also work without installation.

Copy [the chat example](examples/chat.example.json) to `config.local.json`. Set the API root, served model ID and inference machine label, then try six integration tasks.

```sh
dyno doctor --config config.local.json
dyno run --config config.local.json --split smoke --out runs/smoke
dyno report runs/smoke --out runs/smoke/report.html
```

The live commands send prompts and permitted observations to your configured endpoint. Keep credentials in an environment variable and pass its name with `--key-env`. Run folders and reports can contain private data. Keep them outside version control.

## What you can measure

- **Correctness and reliability** — strict passes, repeated successes, incorrect actions, missed observations and attempted unauthorized writes.
- **Speed** — client-observed task latency and successful tasks per minute, plus a separate streaming text benchmark.
- **Memory** — optional RSS for one local process on Linux or macOS. Unavailable measurements stay unknown.

The bundled tasks are small, public, synthetic examples. They are useful for finding regressions. For deployment decisions, bring representative cases and run the model on the target hardware. Dyno does not infer accelerator placement, engine speed or energy use from client timings.

## Explore further

- [Getting started](docs/getting-started.md) covers endpoints, CLI commands, reports and comparisons.
- [Methodology](docs/methodology.md) defines the scores and the limits of comparisons.
- [Creating evaluations](docs/creating-evals.md) walks through a custom case.
- [Architecture](docs/architecture.md) explains what the model sees and where the simulator enforces policy.
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Apache 2.0 license](LICENSE)

Future work includes device-side memory and energy collectors, additional runtime adapters and hardware-in-the-loop evaluation.

Dyno's code is licensed under [Apache 2.0](LICENSE). Reports embed [IBM Plex](https://github.com/IBM/plex) Sans and Mono under the [SIL Open Font License 1.1](dyno/fonts/OFL.txt). The Latin 1 web fonts come from `@ibm/plex-sans` 2.0.0 and `@ibm/plex-mono` 2.5.0.
