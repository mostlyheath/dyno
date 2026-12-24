# Getting started

[Documentation](README.md) · [Command reference](cli.md) · [Experiments](experiments.md) · [Testing an isolated edge device](edge-evaluation.md)

## First five minutes

Python 3.9 or newer is sufficient for this demo. Start in the project root.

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

Installation needs a Python build backend. The core command uses only the standard library. [YAML experiments](experiments.md) and the [full IFEval suite](ifeval.md) have optional dependencies. For a source checkout on macOS or Linux, run the following.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e .
dyno --version
dyno --help
```

Use `dyno COMMAND --help` for individual flags. The distribution name is `dyno-evals` and the command is `dyno`.

## Select a deployment profile

A profile is one trusted JSON config in a directory. Its filename without `.json` is the profile ID. Start with an offline exercise.

```sh
dyno plan --profiles examples/profiles --model lfm3-1.7b --target iq9 --runtime geniex,llama-server --compute npu
dyno plan --profiles examples/profiles --profile iq9-geniex --workload bench --json
```

Read the [GenieX](../examples/profiles/iq9-geniex.json) and [llama-server](../examples/profiles/iq9-llama.json) files side by side. Each describes a hypothetical server on the same target. Both assume a compatible build and artifact. The example URLs are placeholders on loopback.

| Setting | How Dyno uses it |
|---|---|
| `environment`, `deployment_target` | Top-level fields for [edge recommendations](experiments.md#edge-deployment-candidates). Set the environment to `development`, `edge` or `unknown`. Only designated edge devices belong in the deployment ranking. |
| `model.name` | The common model label for selection. Defaults to `model.alias`. |
| `model.alias` | The specific model ID sent to that server. Two servers can have different names for the same weights. |
| `device.target`, `runtime.server`, `runtime.requested_compute` | Exact matches for `--target`, `--runtime`, `--compute`. A compute filter selects a profile. Configure placement on the server itself. |
| `url`, `runtime.interface` | Where requests go and which adapter builds them. Chat Completions supports agents, decisions and streaming. System One supports classification, extraction and hybrid extraction only. |
| `runtime.engine`, `runtime.versions`, `runtime.packaging` | Describe the engine, versions (use keys `server` and `engine`) and how it was deployed. The legacy `backend` field remains available. |
| `model.revision`, `model.artifact_sha256`, `model.format`, `model.quantization` | Identify the checkpoint and exact file. Supply the digest as 64 hex characters. Dyno warns about conflicting digests or quantization in a plan. |

The plan reads local files without loading API credentials or contacting endpoints. Add `--workload classify`, `--workload extract` or `--workload bench` to check a different workload. The default checks the agent protocol. Unknown support needs a live test. Profiles that declare the required capability unsupported are skipped. Review every skip even when a plan succeeds. Exit code 0 means at least one eligible profile, 1 means none and 2 means invalid command input.

### Run a matched pair

Copy the examples into a fresh `profiles/` directory, which Git ignores. Change the URLs, aliases, artifact details and runtime metadata to match **your** deployments. Choose public labels for targets, profile IDs, model names, servers and engines because reports and CSV exports display them. Use only trusted files and directories. A profile can name a credential environment variable and choose the endpoint that receives it.

Start the first server yourself and verify its settings. Run the first block. Then prepare the second server and run the second block. Dyno never starts or switches servers.

```sh
dyno doctor --profile iq9-geniex
dyno run --profile iq9-geniex --experiment-id iq9-smoke --out runs/geniex-tasks
dyno bench --profile iq9-geniex --experiment-id iq9-smoke --out runs/geniex-stream
```

```sh
dyno doctor --profile iq9-llama
dyno run --profile iq9-llama --experiment-id iq9-smoke --out runs/llama-tasks
dyno bench --profile iq9-llama --experiment-id iq9-smoke --out runs/llama-stream
dyno compare runs/geniex-tasks runs/llama-tasks
dyno report runs/llama-tasks --reference runs/geniex-tasks --out runs/iq9.html
```

The same selectors work on `doctor`, `run` and `bench`. For example, replace `--profile iq9-geniex` with `--model lfm3-1.7b --target iq9 --runtime geniex --compute npu`. Live commands require exactly one eligible match. Use `--profiles DIR` for a different directory. IDs start with an ASCII letter or digit and may also contain dots, dashes and underscores. Selection flags constrain the profile. Sampling and evaluation flags can override its defaults. Keep `--url`, `--interface`, `--config` and `--rules` separate from profile selection.

The four run folders share an optional experiment label. Each has its own run ID. Task runs measure correctness and time to finish a task. Streaming runs measure time to first visible text and estimated decode speed on a separate prompt. Compare the two task runs and inspect each stream summary separately. See [how to interpret placement and model identity](methodology.md#deployment-evidence).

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

## Test instruction following

Use `--workload ifeval --split smoke` for a one-turn text evaluation with no board or tools. The [instruction-following guide](ifeval.md) includes the offline demo, score definitions and optional full benchmark setup.

## Test the technician workload

The same read-only questions can exercise different divisions of work. Choose the workload before comparing deployments.

```sh
dyno run --rules --workload classify --split main --out runs/local-classify
dyno run --rules --workload extract --split main --out runs/local-extract
dyno run --config baseline.local.json --workload classify --split main --out runs/chat-classify
dyno run --config baseline.local.json --workload extract --split main --out runs/chat-extract
dyno run --config baseline.local.json --suite technician --workload agent --split main --out runs/agent
```

Direct classification and extraction use one model call per trial. Local rules use none. Chat models must produce strict JSON. Only multi-turn agents use `--mode native` or `--mode json`. The technician suite is automatic for one-call workloads. Use `--suite technician` for agent runs.

### Fixed-choice services and hybrid routing

The optional System One adapter expects the [decision interface](architecture.md#decision-interface). Copy [decision.example.json](../examples/decision.example.json) to `decision.local.json` and set your values. The one-call warm-up tests the response format. The separate `doctor` command is for chat agent protocols.

```sh
dyno run --config decision.local.json --workload extract --split main --out runs/decisions
dyno replay runs/decisions
dyno run --config decision.local.json --workload extract --hybrid --split main --out runs/combined
```

Use [`dyno simulate`](experiments.md#simulate-routing-offline) to compare multiple policies. Replay uses recorded decisions locally to estimate how often a policy would have consulted the model. It cannot measure that policy's latency. A live hybrid run calls the service only on selected trials, plus a direct unscored warm-up by default. Try the additional 16 public challenge cases with `--cases field-check.json --split holdout`. Use fresh inputs for independent validation.

## Measure serving speed

```sh
dyno bench --config baseline.local.json --repeat 10 --out runs/speed
dyno report runs/speed --out runs/speed/report.html
```

Use a streaming endpoint that supports usage reporting. The default cap is 128 generated tokens. For a local server, add `--pid` with the serving process ID to sample RSS. See [measurement limits](methodology.md#timing-and-resources).

## Build a CSV history

Run this after collecting results. It also works immediately after the offline demo.

```sh
dyno export runs --out runs/benchmarks.csv
```

Open the file in a spreadsheet. Dyno scans the directory recursively, so you can also point it at one experiment or one run. It rebuilds the CSV from the original files each time. Keep those folders and store any manual notes separately. Exporting a smaller directory to the same path replaces the table with just that selection.

For the board demo alone, expect these values in a few of the [48 columns](roadmap.md#2b--rebuild-a-flat-history-from-the-artifacts). Format `strict_rate` as a percentage in the spreadsheet. Exporting over an earlier 39- or 46-column Dyno file rebuilds it with the current fields, including `environment` and `deployment_target`. Older runs default to `unknown` and `false`.

| kind | model | workload | scored | passed | strict_rate |
|---|---|---|---:|---:|---:|
| synthetic | reference | agent | 48 | 48 | 100% |
| synthetic | regression | agent | 48 | 40 | 83.33% |

For the matched IQ9 example above, filter to `experiment_id=iq9-smoke`. Each profile contributes a task row and a stream row. The task row answers how many requests were correct and how long the whole task took. The stream row answers how soon text appeared and how fast generation continued on a separate prompt.

- **Quality** uses `passed / scored`. Zero means all scored attempts failed. A blank means none were scored or the run measured streaming. Check `infra_error`, `unsupported` and `attempted` before comparing rates. Task p50 and p95 include all attempts. `on_time_passes` is a count and requires a deadline.
- **Speed** uses milliseconds for first visible text and tokens per second for estimated decode speed. Check `first_visible_n` and `decode_n`. A stream may return text without reporting token counts. Its text timing still counts. `stream_errors` counts every planned stream that did not finish successfully, including unsupported streams.
- **Identity** uses the profile's common model name when available, otherwise the served alias. Local rules and demos use `local` for the target. Live profile targets can use letters, numbers, underscores and dashes. Dyno substitutes a stable `device-…` label for other targets, the client hostname and live runs without a profile. Treat exports as private. Labels may still identify your environment.

Rows sort by UTC start time and run ID. Matching copies of a run count once. Dyno checks the case snapshots, trial order, counts and timings against the saved evidence. Skipped folders appear on standard error. Exit 1 means the CSV contains the valid subset. A conflicting run ID, no valid runs or a destination without a matching Dyno CSV header stops the export with exit 2 and leaves the destination unchanged. Use a fresh `.csv` path for the first export.

## Inspect the files

| File | What to inspect |
|---|---|
| `manifest.json` | Run identity, requested settings, probes, warm-ups, planned order and completion flag |
| `cases.json` | Exact selected tasks, including answer keys. Omitted for streaming benchmarks. |
| `trials.jsonl` | One flushed record per trial, including calls, outcomes, timings and any failure tags |
| `summary.json` | Counts, denominators, timing distributions, telemetry and workload-specific metrics |

`dyno report DIRECTORY --out FILE.html` builds a new, self-contained report without inference. Add `--reference DIRECTORY` for a compatible pair. Reports contain prompts and responses. Store them privately.

A scored task failure alone does not make `dyno run` exit unsuccessfully. A failed `doctor` probe, unsupported deployment or service error returns 1. See [exit codes](cli.md#exit-codes-and-troubleshooting) for matrix and export behavior. Invalid input and incompatible strict comparisons return 2. Interrupts return 130. If a run was interrupted, inspect the partial ledger with `dyno failures` and use a new directory to run again.
