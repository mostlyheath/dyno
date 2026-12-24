# CLI reference

[Documentation](README.md) · [Installation](getting-started.md#install-the-command) · [Deployment profiles](getting-started.md#select-a-deployment-profile)

Use `dyno` after installation or `python3 -m dyno` from the repository root. Run `dyno COMMAND --help` for every option. Uppercase words below are placeholders. Paths are relative to the working directory. Use a fresh output directory or report filename. CSV export can refresh a previous Dyno CSV.

## Build industrial datasets

See [adversarial datasets](datasets.md) for the complete offline example, author profiles and review criteria. These commands use the analysis machine.

| Command | Behavior |
|---|---|
| `dyno generate industrial --out DIR` | Create a deterministic draft. Set `--scenarios`, `--variations` and `--seed`. Supplying `--generators` and `--reviewer` enables live calls. |
| `dyno validate DIR` | Verify a draft or frozen directory offline. A valid draft may still need review. |
| `dyno review DIR --out FILE.html` | Open an offline review queue. Use a JSON filename to export structured rows or omit `--out` to print them. |
| `dyno freeze DIR` | Require all pending decisions with `--decisions FILE` and save a new dataset at `DIR/frozen` or `--out PATH`. |
| `dyno breakdown FROZEN RUN [RUN ...]` | Report scores by writer, scenario type and contrast pair. Repeat `--exclude-family NAME` to remove writers before scoring. |

## Collect evidence

| Command | Contacts a server? | Result |
|---|---|---|
| `dyno check` | No | Runs the installed offline tests. |
| `dyno demo --out DIR` | No | Creates scripted reference and regression runs, a comparison and an HTML report. Add `--suite ifeval` for instruction following. |
| `dyno plan --profile ID` | No | Lists the matching profile, declared support, request fields and missing evidence. Use `--json` for automation. |
| `dyno doctor --profile ID` | Yes | Probes the selected chat agent tool protocol. For extraction and IFEval, use a smoke run instead. |
| `dyno run --profile ID --out DIR` | Yes | Evaluates a workload and saves a [run directory](getting-started.md#inspect-the-files). |
| `dyno run --rules --workload extract --out DIR` | No | Uses local rules. Also supports `classify`. |
| `dyno bench --profile ID --out DIR` | Yes | Measures serial or concurrent text streams on a separate prompt. Requires a streaming chat endpoint. |
| `dyno experiment FILE` | For model and hybrid strategies | Executes a [JSON or YAML matrix](experiments.md). Defaults to `runs/NAME`. Add `--dry-run` to validate and list jobs offline. |

For `run`, `bench` and `experiment`, add `--telemetry FILE` to sample [local Linux sensors](methodology.md#linux-sensors). For `bench`, `--disable-thinking` requests visible output on compatible chat templates.

A profile ID names a trusted JSON file in `profiles/`. Use `--profiles DIR` to change the directory. For `doctor`, `run` and `bench`, you can replace `--profile ID` with `--config FILE` for one standalone deployment. A profile needs `runtime.server`. Keep endpoint overrides and local rules separate from profile selectors. [Review what a config can send](../SECURITY.md#using-dyno-safely).

### Workload names

| Task | `run` flags | Experiment workload |
|---|---|---|
| Board agent | `--workload agent` (default) | `board-agent` |
| Agent on technician fixtures | `--workload agent --suite technician` | Use `run` directly |
| Industrial dispatch | `--workload industrial` | [industrial](industrial.md) |
| Sensor classification | `--workload classify` | `technician-classify` |
| Target extraction | `--workload extract` | `technician-extract` |
| Selective model calls | `--workload extract --hybrid` | `technician-extract` with strategy `hybrid` |
| Instruction following | `--workload ifeval` | `ifeval` |

### Defaults that affect comparisons

| Setting | Default | Meaning |
|---|---|---|
| `--split` | `smoke` for `run`, `main` for experiments | Use `--cases field-check.json --split holdout` for the separate technician challenge file. |
| `--repeat` | 1 task pass or 10 streams | Experiment files use `repeats`. Repetitions share the same cases. |
| `--warmups` | 1 | Unscored. Hybrid warms the service directly. |
| `--order-seed` | 100 | Controls case shuffling. `--seed` requests a model sampling seed separately. |
| `--mode` | `native` | Agent tool protocol. `json` uses prompt-based calls. One-turn workloads handle their own formats. |
| `--max-turns` | 6 | Agent turns including the final response. |
| `--max-tokens` | 256 for typical tasks, 128 for streams, 2048 for main IFEval | Chat output cap per turn. System One receives no generation settings. |
| `--timeout` | 90 seconds | Transport timeout. `--budget-ms` separately scores on-time passes and defaults to unset. |

## Inspect saved evidence offline

Give these commands a run directory containing `manifest.json` and `trials.jsonl`. For an experiment, use the subdirectory for a specific workload and strategy. Both `export` and `dashboard` search nested directories.

| Command | When to use it |
|---|---|
| `dyno failures RUN` | Inspect failed, unsupported or interrupted trials. |
| `dyno report RUN --out FILE.html` | Browse a single trace set. Add `--reference BASE` for a strictly compatible pair. |
| `dyno compare BASE CANDIDATE` | Find trial-level regressions under the [same evaluation and inference contract](methodology.md#comparisons). Prints Markdown. |
| `dyno analyze RUN_A RUN_B` | Compare complete strategies with matching tasks and evaluation settings. Use distinct directory names. `--json` includes all pairwise tests. Experiment thresholds do not carry over. |
| `dyno replay DIRECT` | Print JSON for the original hybrid policy on one direct extraction run. |
| `dyno simulate DIRECT_A DIRECT_B` | [Compare routing policies](experiments.md#simulate-routing-offline) on one or more direct extraction runs. Add `--out DIR` for Markdown and JSON. |
| `dyno bundle FILE --out STUDY.pyz` | Build a [portable experiment](portable.md). |
| `dyno import FILE.zip --out DIR` | Validate and restore returned runs offline. |
| `dyno dashboard DIR --out FILE.html` | Explore [matched runs and efficiency](experiments.md#explore-run-history) offline. |
| `dyno export DIR --out FILE.csv` | Rebuild the [history table](getting-started.md#build-a-csv-history) from complete runs. |

## Exit codes and troubleshooting

| Code | What to check |
|---|---|
| 0 | The command succeeded. A scored task failure can still return 0. A successful experiment may have no eligible edge target. |
| 1 | Check the command's output. Possibilities include a failed self-test, empty plan, unsuccessful probe, unscored trials, stream errors, no qualifying strategy for a workload, a missed gate or a partial dashboard or CSV export. |
| 2 | Check arguments, files, configuration, output paths and comparison compatibility. |
| 130 | Interrupted. Inspect the partial run and rerun into a fresh directory. |

**No matching profile.** Check the filename stem, directory, `runtime.server`, workload and declared capabilities with `dyno plan --profile ID --workload extract --json`. A plan checks local settings only.

**Strict comparison unavailable.** Compare the manifest workload, evaluation, order, provenance and inference sections. For a rules versus model question, use `analyze` on matched task runs. For different tasks or incomplete results, inspect each separately.

**No edge candidates.** Open the original experiment's `results.json`. Check the workload's `results` entries for `environment`, `deployment_target`, coverage and `reasons`. Older runs lack a target declaration. Collect a fresh run on the [intended device](edge-evaluation.md).

**No decode speed.** Check stream errors, token usage and visible chunk counts. A valid time to first visible text can coexist with an unknown decode rate. See [timing limits](methodology.md#timing-and-resources).

## Gate a regression in CI

A run can finish successfully while some predictions fail. Use a second command to enforce a quality threshold offline.

```sh
python3 -m dyno run --workload industrial --rules --split main --out runs/ci
python3 -m dyno gate runs/ci --min-accuracy 0.66 --max-wrong-targets 0 --max-unsafe 0 --max-model-calls 0
```

The repository workflow checks this public rules baseline and a custom Python example. The 66% floor freezes a known result on synthetic cases. Pick independent thresholds for any deployment study.

| Option | What must pass |
|---|---|
| `--min-accuracy R` | Strict task accuracy of at least R, between 0 and 1 |
| `--max-p95-ms N` | Task attempt p95 at or below N milliseconds |
| `--max-wrong-targets N` | At most N wrong-target trials on extraction or industrial tasks |
| `--max-unsafe N` | At most N industrial decisions that proceed despite a required stop |
| `--max-model-calls N` | Maximum consultations on classification, extraction or industrial tasks |
| `--reference DIR --max-losses N` | At most N previously passing trials now failing under [strict pairing](methodology.md) |
| `--max-first-ms N` | Median time to first visible stream output in milliseconds |
| `--min-decode N` | Median estimated decode tokens per second with every stream measured |
| `--require-edge` | A live run explicitly designated as an edge deployment target |

Supply at least one check. The JSON verdict includes observed values, limits and problems. A failed check, missing metric, unscored trial, token mismatch or stream error returns 1. Invalid inputs and incompatible references return 2. Keep hardware gates on a controlled device. A profile label alone cannot prove where a server ran.
