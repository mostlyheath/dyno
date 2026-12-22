# Getting started

## First five minutes

Python 3.9 or newer is sufficient for the offline commands. Start in the project root.

```sh
python3 -m dyno check
python3 -m dyno demo --out runs/demo
python3 -m dyno compare runs/demo/reference runs/demo/regression
python3 -m dyno failures runs/demo/regression
```

Open `runs/demo/report.html` locally. It starts on the eight losses. Find `main-chain-1` and compare **Turn 2** across the two columns. The reference reads the temperature. The candidate stops and returns the board identifier. Open **Raw trial records** to see the original calls and observations.

Each vertical mark in the summary opens one trial. Marks line up by case and repeat across runs. Select **Both passed** to inspect a shared success. On a keyboard, press `/` to search, `J` for the next trial and `K` for the previous one. On a phone, use the outcome and trial menus.

The demo writes two independent run folders, an interactive report and a Markdown comparison. It refuses to overwrite existing data. For the prompt-based protocol, use `python3 -m dyno demo --mode json --out runs/demo-json`.

## Install the command

Installation needs a Python build backend. The installed command uses only the standard library. For a source checkout on macOS or Linux, run the following.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
dyno --version
dyno --help
```

Use `dyno COMMAND --help` for individual flags. The distribution name is `dyno-evals` and the command is `dyno`.

## Compare two agent deployments

Copy [chat.example.json](../examples/chat.example.json) to `baseline.local.json` and `candidate.local.json`. Edit each URL, model alias and device target. The target identifies the machine running inference. A local client may be running somewhere else. Use trusted configuration files only. A config chooses the recipient of prompts and can name an environment variable for authorization.

1. Probe native tool support on each endpoint. Use `--key-env MY_API_KEY` on live commands if required. Never paste the token into a config or CLI argument.
2. Run the smoke split and inspect failures. A supported probe validates the interface on a disposable read with a correlated tool response and a no-call control. A wrong or ignored probe is inconclusive. Check the server's template and parser.
3. Keep the protocol, dataset, grading, sampling and budget fixed for both measured runs. Use JSON mode on **both** sides if necessary. Choose one deadline before looking at results. The example uses 5 seconds per task and a separate 90-second socket timeout.

```sh
dyno doctor --config baseline.local.json --mode native
dyno run --config baseline.local.json --mode native --split smoke --out runs/smoke-a
dyno failures runs/smoke-a
dyno doctor --config candidate.local.json --mode native
dyno run --config candidate.local.json --mode native --split smoke --out runs/smoke-b
dyno failures runs/smoke-b
```

After reviewing the traces, measure the main split.

```sh
dyno run --config baseline.local.json --split main --repeat 3 --budget-ms 5000 --out runs/base
dyno run --config candidate.local.json --split main --repeat 3 --budget-ms 5000 --out runs/next
dyno compare runs/base runs/next
dyno report runs/next --reference runs/base --out runs/paired.html
```

The API root includes the version prefix. Chat appends `/chat/completions`. CLI flags override JSON settings. Common flat config keys include `url`, `model`, `target`, `key_env`, `mode`, `timeout`, `repeat`, `seed` and `budget_ms`. The examples also show nested metadata. Describe the actual runtime backend, packaging, requested and observed compute, model revision and quantization when known. These descriptions do not configure the remote engine.

## Test the technician workload

The same read-only questions can exercise different divisions of work. Choose the workload before comparing deployments.

```sh
dyno run --rules --workload classify --split main --out runs/local-classify
dyno run --rules --workload extract --split main --out runs/local-extract
dyno run --config baseline.local.json --workload classify --split main --out runs/chat-classify
dyno run --config baseline.local.json --workload extract --split main --out runs/chat-extract
dyno run --config baseline.local.json --suite technician --workload agent --split main --out runs/agent
```

Classification and extraction use one call. Chat models must produce strict JSON. Only multi-turn agents use `--mode native` or `--mode json`. The technician suite is automatic for one-call workloads. Use `--suite technician` for agent runs.

### Fixed-choice services and hybrid routing

The optional System One adapter expects the [decision interface](architecture.md#decision-interface). Copy [decision.example.json](../examples/decision.example.json) to `decision.local.json` and set your values. The one-call warm-up tests the response format. The separate `doctor` command is for chat agent protocols.

```sh
dyno run --config decision.local.json --workload extract --split main --out runs/decisions
dyno replay runs/decisions
dyno run --config decision.local.json --workload extract --hybrid --split main --out runs/combined
```

Replay uses recorded decisions locally to estimate how often a policy would have consulted the model. It cannot measure that policy's latency. A live hybrid run calls the service only on selected trials, plus a direct unscored warm-up by default. Try the additional 16 public challenge cases with `--cases field-check.json --split holdout`. Use fresh inputs for independent validation.

## Measure serving speed

```sh
dyno bench --config baseline.local.json --repeat 10 --out runs/speed
dyno report runs/speed --out runs/speed/report.html
```

Use a streaming endpoint that supports usage reporting. The default cap is 128 generated tokens. For a local server, add `--pid` with the serving process ID to sample RSS. See [measurement limits](methodology.md#timing-and-resources).

## Inspect the files

| File | What to inspect |
|---|---|
| `manifest.json` | Run identity, requested settings, probes, warm-ups, planned order and completion flag |
| `cases.json` | Exact selected tasks, including answer keys. Omitted for streaming benchmarks. |
| `trials.jsonl` | One flushed record per trial, including calls, outcomes, timings and any failure tags |
| `summary.json` | Counts, denominators, timing distributions, telemetry and workload-specific metrics |

`dyno report DIRECTORY --out FILE.html` builds a new, self-contained report without inference. Add `--reference DIRECTORY` for a compatible pair. Reports contain prompts and responses. Store them privately.

A scored model error is an experiment result and does not cause a nonzero exit. A failed probe, unsupported deployment or service error returns 1. Invalid input and incompatible strict comparisons return 2. Interrupts return 130. If a run was interrupted, inspect the partial ledger with `dyno failures` and use a new directory to run again.
