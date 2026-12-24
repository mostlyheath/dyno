# Compare deployment strategies

[Documentation](README.md) · [Worked edge example](edge-evaluation.md) · [Statistical interpretation](methodology.md#comparing-strategies)

Start with the [offline experiment](../examples/experiment.json). It runs local rules on classification and extraction, with three repeats per case. Each workload gets its own ranking.

```sh
python3 -m dyno experiment examples/experiment.json --out runs/local-study
python3 -m dyno export runs/local-study --out runs/local-study/history.csv
```

## Compare rules, models and selective routing

JSON works with standard Python. For YAML, install the optional dependency with `python3 -m pip install '.[yaml]'` from the source tree. Save this example as `industrial-iot.yaml`.

```yaml
name: industrial-iot
models: [d1-omni-2b, qwen4-35b-a3b, lfm3-1.7b]
strategies: [rules, model, hybrid]
workload: technician-extract
split: main
repeats: 5
warmups: 1
order_seed: 100
requirements:
  accuracy_min: 0.95
  p95_latency_ms: 500
  wrong_target_max: 0
```

Each model entry names a [deployment profile](getting-started.md#select-a-deployment-profile) in `profiles/`, such as `profiles/d1-omni-2b.json`. Use `--profiles DIR` to change the directory. Each profile needs a server name, endpoint, served model alias and target. Give different configurations of the same model distinct profile IDs. Endpoints must already be running. Dyno never starts or swaps servers.

```sh
dyno experiment industrial-iot.yaml --dry-run
dyno experiment industrial-iot.yaml
```

The dry run checks local profiles, declared capabilities and matrix compatibility without credentials, output files or requests. Live service availability and the optional IFEval reference environment are checked only when running. Each execution uses a fresh directory, defaulting to `runs/NAME`. Change it with `--out`.

This example runs seven configurations serially. Rules run once per workload. Each model gets a direct run and a hybrid run. Hybrid consults the service when rules request clarification and the input contains multiple target mentions. Malformed proposals fall back to clarification. Transport failures remain visible as infrastructure errors. Model call counts cover measured technician requests, excluding warm-ups.

| Workload | Strategies | Interfaces |
|---|---|---|
| [industrial](industrial.md) | rules, model, hybrid | Chat Completions or System One |
| technician-extract | rules, model, hybrid | Chat Completions or System One |
| technician-classify | rules, model | Chat Completions or System One |
| board-agent | model | Chat Completions |
| ifeval | model | Chat Completions with [IFEval setup](ifeval.md) for main |

Use `workloads` with a list instead of `workload` to run multiple suites. Every selected combination must be compatible. Defaults are main, one repeat, one warm-up and order seed 100. An optional `cases` file applies to all selected workloads except IFEval, which requires its own fixtures and rejects this option. Relative paths resolve from the working directory. Match timeouts, scoring deadlines and agent turn limits across profiles.

## Edge deployment candidates

Set two top-level fields in each deployment profile or standalone JSON config. Use these values for a development server.

```json
{
  "environment": "development",
  "deployment_target": false
}
```

For an intended edge device, use `"environment": "edge"` and `"deployment_target": true`. Set the flag to false for an edge device used only for testing. A true flag requires the edge environment. Dyno trusts the operator declaration. Verify the actual endpoint and device before using the [IQ9 example](../examples/profiles/iq9-geniex.json).

- `ranking` compares all qualifying strategies, including development systems and local rules. It determines whether a workload has a qualifying strategy for the experiment exit code.
- `edge_ranking` includes only qualifying live runs explicitly designated as edge targets. It can be empty even when the experiment succeeds. Check this list for deployment decisions. Missing declarations, including historical runs, default to `unknown` and `false`.
- `dyno analyze` reads the saved declarations and uses no experiment thresholds. Use the original `results.json` for the threshold-filtered list. Neither list establishes actual accelerator placement, power consumption or thermal stability.

## Read the results

Open `report.md` for the ranked summary. The experiment directory also contains the original settings in `experiment.json`, machine-readable `results.json` and a [standard run directory](getting-started.md#inspect-the-files) for each strategy. The example above produces this structure, with additional model and hybrid directories for the other two profiles.

```text
runs/industrial-iot/
├── experiment.json
├── report.md
├── results.json
└── technician-extract/
    ├── rules/
    ├── model-d1-omni-2b/
    └── hybrid-d1-omni-2b/
```

For industrial studies, [audit the router](industrial.md#audit-the-router) before interpreting the ranking. The audit separates the cases covered by local rules and estimates routing gains using fixed model answers. Repeated industrial wording suppresses case-level intervals and p-values.

Reanalyze individual run directories with distinct names offline. Add `--json` for structured output.

```sh
dyno analyze runs/industrial-iot/technician-extract/rules runs/industrial-iot/technician-extract/hybrid-d1-omni-2b
```

- Accuracy is strict passes divided by scored trials. The latency limit applies to nearest-rank p95 across all measured trials, including failures. Rules measure local execution. Service timings include transport. Run order and shared load can affect the result.
- The extraction and industrial wrong-target limit counts trials that select a board or bay different from the expected target, including attempts when clarification or refusal was required. An invalid proposal rejected before target selection incurs no target attempt.
- Requirements are inclusive and optional. Complete strategies meeting every limit rank by descending accuracy, then ascending p95 and label. This is an application comparison. Cost, power and hardware placement require separate evidence.
- Consistency counts distinct cases passing every repeat. Wilson 95% intervals and two-sided exact McNemar tests use that binary case outcome. Gains and losses count cases changing consistency. Holm adjustment covers every pair of fully scored strategies within the workload, including those missing a threshold. The tests assume independent cases. Repeats share a case. Similar synthetic prompts can also be correlated. Treat these results as exploratory.
- Analysis checks the workload, evaluation settings, grader, fixture hash and planned order. Strategies may differ in protocol, decoding and routing. Use `dyno compare` for [strict pairing](methodology.md) between compatible deployments.
- Exit code 1 indicates unscored trials or a workload with no qualifying strategy. Unscored runs are excluded from rankings and tests. Configuration and compatibility errors return 2. An existing output directory is never overwritten.

## Simulate routing offline

Use a complete, fully scored `technician-extract` run where the model answered every prompt. A hybrid run lacks the replies for requests handled locally. The simulator reads only the saved files and never opens a model connection.

```sh
dyno simulate runs/industrial-iot/technician-extract/model-d1-omni-2b \
  runs/industrial-iot/technician-extract/model-qwen4-35b-a3b \
  --aliases examples/sensor-aliases.json --out runs/routing-study
```

One directory is enough. Multiple inputs need distinct directory names, matching fixtures, trial order, evaluation settings and grader code. Each source must reproduce its recorded plans and verdicts under the current grader. Dyno runs the shared local baselines once and the model-dependent policies once per source.

| Policy | When the policy requests a model reply |
|---|---|
| `rules` | Never. Use the original keyword parser. |
| `model` | Every trial. Regrade the recorded response. |
| `hybrid` | When rules would clarify a request with multiple target mentions. This is the live hybrid policy. |
| `fallback` | Same as hybrid, plus unsupported requests with a single target that pass the change-verb filter. |
| `aliases` | Never. Extend the parser with the supplied terms. |
| `aliases-hybrid` | Apply the hybrid policy after extending the parser. |

The two alias policies appear with `--aliases`. The [example dictionary](../examples/sensor-aliases.json) maps terms to read actions. Use `temp_c`, `fan_rpm`, `power_mw` or `led`. Matching ignores case and uses whole terms. Only an unsupported request with one unambiguous sensor match can change. The original change-verb filter still applies. The model saw the original prompt in the source run. Sensor aliases only affect local routing. If you choose aliases after inspecting failures, validate those changes on fresh requests.

Read `report.md` for the comparison and `simulation.json` for each trial's selected plan, consultation flag, verdict and failure tags. Without `--out`, Dyno prints the report. Use `--json` for machine-readable output. An unnecessary clarification means the request had a specific read target and the selected action was to ask for clarification. Wrong-target counts and paired consistency tests follow the experiment definitions above.

Calls estimate how often the application would consult the model using the saved sample. A malformed proposal still counts as a consultation. Selective policies retain the local decision in that case. The simulator estimates neither latency nor edge suitability. Validate the chosen policy live on the intended device before deployment.

## Explore run history

```sh
python3 -m dyno dashboard runs/local-study --out runs/local-study/dashboard.html
```

Open the HTML locally. Select a group with matching fixtures, evaluation settings, grader and trial order. Stream groups also separate load and declared cache settings. Choose time for history or a cost axis to see the frontier. A point is on the frontier if no other plotted run has at least its score at equal or lower cost with one strict improvement. This compares two quantities at a time. Use the table to review errors, wrong targets and unsafe decisions separately.

The initial view includes local baselines and development machines. Choose **Designated edge only** for live runs explicitly tagged as edge deployment targets. Compare like sensor scopes and equivalent process boundaries. Missing measurements, stream errors, token check failures and unscored trials keep a run off the plot. The dashboard uses the CSV history checks and contains labels and metrics. Keep it private.
