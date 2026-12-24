# Dyno architecture review and roadmap

**Question to answer first.** On one device, how does changing the runtime for one model affect the number of tasks it gets right, the time users wait and the resources it consumes?

This review describes [the 0.1.0 source at 1f1d93c](https://github.com/mostlyheath/dyno/tree/1f1d93c410f1ef8023e1550179bace5046d35951). Milestones 2A, 2B and 3 are implemented in this checkout. The current CLI also supports [experiment matrices and routing simulation](experiments.md). Later milestones are proposals. See the [documentation index](README.md) for commands that work today.

## Follow one result through the harness

Imagine a technician asks for the temperature in bay 33. In a live run the model might be running on an edge device. The bay and its sensor are simulated in Python.

```mermaid
flowchart LR
    D[One deployment] --> R[run]
    D --> B[bench]
    R --> T[Task trials]
    B --> S[Text streams]
    T --> Q[Quality and task time]
    S --> P[First visible text and decode rate]
    Q -. one row .-> C[CSV history]
    P -. one row .-> C
```

1. [The CLI](../dyno/cli.py) selects a command. [Configuration](../dyno/config.py) resolves flags and JSON settings. [The runner](../dyno/runner.py) chooses cases and writes a manifest with the trial order.
2. [The agent loop](../dyno/protocol.py) asks a backend for the next action. [The HTTP client](../dyno/backends/transport.py) sends the conversation and public tool definitions in native mode. [The demo script](../dyno/backends/scripted.py) can fill the same role offline.
3. [The simulator](../dyno/lab.py) checks the action, resolves bay 33 to D-904 and later returns a reading of 58. Python sends observations back to the model. Each exchange costs another inference request.
4. [The grader](../dyno/grading.py) requires both observations and the correct answer. Guessing 58 fails. The runner flushes a row to `trials.jsonl` before moving on.
5. [Results](../dyno/results.py) count trials and compare compatible runs by case ID and repeat. [The report](../dyno/report.py) renders the recorded evidence offline.

The separate `bench` command streams a fixed text request. Its first visible text time and estimated decode rate describe that request. The three-turn task has its own end-to-end time. **Keep those measurements separate even when they come from the same model and device.**

## What the audit found

| Area | Keep | Change or add |
|---|---|---|
| Offline core | Serial execution, standard library, fresh state, strict parsing, validation before mutation and separate action and answer checks | Keep the known eight-loss demo as a regression test through every refactor. |
| Deployment | Configuration precedence, unique run IDs, recorded metadata, declared capabilities and probe evidence | Separate the server, engine, interface and compute path. Record how placement was verified. |
| Workloads | Agent, [classification and extraction](../dyno/technician.py), [selective routing](../dyno/hybrid.py) and rules | The runner branches on the workload, and both suites use board fixtures. Give a new text suite its own loader and grader without requiring a board. |
| Measurement | Attempt and success latencies, deadlines, coverage, first visible text and estimated decode tokens/s | Add prompt length and cache controls, counts of usable samples and reasons for missing values. [Local RSS](../dyno/telemetry/memory.py) covers one process. Device memory, prefill, cold load, energy and thermal behavior remain unmeasured. |
| Evidence | Versioned manifests, case snapshots, incremental traces, summaries, Markdown and offline HTML | The rebuildable CSV now associates speed and quality runs by experiment and profile. Preserve existing run folders and readers. |

### Three checks that shape the design

**A different fingerprint can still send the same request.** In two offline classification runs against mocked HTTP, only `runtime.requested_compute` changed from CPU to NPU. Each sent one warm-up and six measured requests. The seven corresponding bodies matched byte for byte. Fingerprints differed, observed compute stayed unknown, and strict task pairing succeeded. Pairing establishes that the tests match. It cannot establish that a server changed its execution path.

**A completed stream can lack a speed estimate.** Ten mocked streams without token usage produced ten first-visible-text samples and zero usable decode-rate samples. A blank rate with sample count zero conveys that distinction. Reporting 0 tokens/s would describe a different result.

**One percentage can hide different failures.** The offline extraction baseline passed 16 of 18 main cases. It asked for clarification on two clear corrections. For future comparisons, report wrong targets, unnecessary clarifications and attempts on ambiguous requests separately. Passing a classification task says nothing about whether the correct device was read.

The full [scoring and comparison rules](methodology.md) remain in effect. In particular, a completed run may include unsupported trials or service errors. An empty denominator yields an unknown rate.

## Milestone 2 · Compare two configured deployments

Start with one model artifact, one target, two already configured serving paths and one quality suite. Preserve the existing `--config`, `run`, `bench` and `compare` commands. A profile is a named local JSON configuration. Initially the operator starts the servers and supplies their settings.

Try the [offline example](getting-started.md#select-a-deployment-profile) from the repository root.

```sh
dyno plan --profiles examples/profiles --model lfm3-1.7b --target iq9 --runtime geniex,llama-server --compute npu
```

The plan matches only configured profiles. It prints the chosen artifact, execution path, requested placement, missing evidence and skipped combinations with reasons. Use one profile per execution. The [single-file configuration workflow](getting-started.md#compare-two-agent-deployments) still works.

### 2A · Make deployment selection explicit

The CLI and runner share [configuration resolution](../dyno/config.py). Dyno checks the workload against its adapter before contacting the service. It keeps three kinds of evidence distinct.

| Question | What to record |
|---|---|
| What did I ask for? | Model alias, revision, artifact digest, quantization, target, server and version, engine and version, HTTP interface, packaging, requested compute and inference settings |
| What did Dyno see? | Client location and transport, returned model IDs when available, probe outcomes, actual usage and service failures |
| What ran on the device? | Observed compute, fallback, source of evidence and its scope. Distinguish operator declarations from a device trace. Leave unverified values unknown. |

Surface a different returned model ID for review. A server alias can legitimately differ from an artifact ID. The chat adapter records returned IDs for both ordinary generation and streaming. A successful tool probe only establishes behavior for that interface.

Keep the existing fingerprint for reproducibility. It includes client and evaluation settings, so a task run and a streaming run can differ even with identical hardware. Use an explicit experiment ID to group related runs and a profile ID to identify each intended deployment. Each execution still gets its own run ID. Group membership alone never authorizes strict pairing.

**[Offline acceptance checks](../dyno/tests/test_profiles.py).** With mocked endpoints, resolve two profiles for the same artifact and device. Show which settings affect the wire request and which are descriptive. Run the same task against each and compare it. A CPU label changed to NPU without device evidence must remain unverified in the report. A decision-only interface must reject an agent workload before sending a request.

### 2B · Rebuild a flat history from the artifacts

[Export a CSV](getting-started.md#build-a-csv-history) with `dyno export runs --out runs/benchmarks.csv`. One row represents one finalized run. The JSON files remain authoritative. The output lives under the existing ignored directory.

For example, two profiles tested with `run` and `bench` produce four rows. Filter by experiment and profile to read both measurements together. Joining by model name alone could attach yesterday’s CPU timing to today’s NPU score.

| Column group | CSV columns |
|---|---|
| Identity | `run_id`, `experiment_id`, `profile_id`, `fingerprint`, `started_utc`, `kind` |
| Deployment | `model`, `artifact_sha256`, `quantization`, `target`, `environment`, `deployment_target`, `server`, `engine`, `interface`, `requested_compute`, `observed_compute`, `evidence_source` |
| Test | `workload`, `suite`, `split`, `grader`, `protocol`, `budget_ms`, `repeats` |
| Quality | `planned`, `attempted`, `scored`, `passed`, `infra_error`, `unsupported`, `strict_rate`, `on_time_passes`, `task_p50_ms`, `task_p95_ms` |
| Streaming | `streams`, `stream_errors`, `first_visible_n`, `first_visible_p50_ms`, `decode_n`, `decode_p50_tokens_s` |
| Instruction following | `instructions_scored`, `instructions_passed`, `instruction_strict_rate`, `prompt_loose_rate`, `instruction_loose_rate`, `truncated`, `truncation_unknown` |

Use fractions from 0 to 1 for rates and all attempted trials for task percentiles. Leave unavailable or inapplicable cells empty. A streaming run has no task score. A non-streaming task has no stream TTFT. Keep synthetic and rules rows labeled and exclude them from hardware rankings. Use a public-safe device label in place of a hostname. Omit endpoints, raw prompts, credentials and responses.

**[Offline acceptance checks](../dyno/tests/test_history.py).** Export twice and get byte-identical rows in stable order. Match manifest and summary IDs, reject conflicting duplicates, report incomplete or malformed folders and preserve unknown fields in older runs as blanks. Distinguish zero passes from zero scored trials. Test commas, quotes and spreadsheet formula prefixes. Reconcile counts with the original ledgers.

## First Dragonwing experiment

Take one compatible model, for example LFM3-1.7B on an IQ-9075 EVK. Verify the exact artifact and supported paths before running. The [Qualcomm model entry](https://aihub.qualcomm.com/iot/models/lfm3_1_7b) and [GenieX runtime guide](https://geniex.aihub.qualcomm.com/en/get-started/platforms) are starting points. This is an experiment plan with no device measurements.

| Change | Defensible question |
|---|---|
| GenieX versus another server using the same GGUF, matched llama.cpp build and verified compute | How does the serving path affect this workload? |
| CPU versus NPU with GenieX, engine and GGUF held fixed | How does compute placement affect this workload? |
| GGUF versus a chipset-specific QAIRT bundle, if available | Which complete deployment works better? The artifact and possibly precision changed too. |

1. Pick one row. Record client placement, transport, runtime versions, model digest, precision, tokenizer, template, generation cap, concurrency, cache state, power profile and cooling. Record unknowns and narrow the claim when controls cannot be matched.
2. Use the existing [chat client](../examples/chat.example.json) against the [GenieX local server](https://geniex.aihub.qualcomm.com/en/run/cli/local-server) where compatible. For agents, run `doctor` and six smoke cases on both sides. Inspect the evidence. If native tools fail, explicitly test JSON on both sides in a separate experiment.
3. Freeze a deadline, suite, grader, repeat count and order. Use three repeats of the 24 main board cases for an initial check. That yields 72 trials per deployment. Run a separate warm streaming probe per deployment. Alternate A/B then B/A in later batches to expose order effects.
4. Inspect coverage, strict passes, on-time passes per attempt, paired losses and latency on shared successes. Report first visible text and decode rate with their own sample counts. Ten streams are a smoke test for timing. With nearest-rank percentiles their p95 is the maximum.
5. Save device evidence for actual placement and fallback. If unavailable, describe a client-observed service result. The simulator’s temperature reading never measures the EVK.

## What to borrow from established evaluators

| Reference | Decision for Dyno |
|---|---|
| [EleutherAI lm-evaluation-harness model interface](https://github.com/EleutherAI/lm-evaluation-harness/blob/main/docs/model_guide.md) | Distinguish text generation from scoring token likelihoods. Skip a likelihood-only task when the adapter only generates text. Asking for an answer letter changes the evaluation. |
| [Hugging Face LightEval custom tasks](https://huggingface.co/docs/lighteval/en/adding-a-custom-task) | Make the dataset, prompt construction, required backend operation, per-case grader and aggregation explicit for every suite. Keep heavyweight dependencies optional. |
| [HELM](https://arxiv.org/abs/2211.09110) | Report multiple metrics for matched scenarios. Keep quality, speed, coverage and resource use visible instead of collapsing them into one score. |
| [MLPerf Inference rules](https://github.com/mlcommons/inference_policies/blob/master/inference_rules.adoc) | Define the traffic pattern and timing boundary first. Serial latency and loaded throughput answer different questions. Dyno’s local measurements carry no MLPerf score. |

## Milestone 3 · Instruction following

The [IFEval workload](ifeval.md) measures strict and loose instruction following at the prompt and instruction levels. Eight original Dyno prompts work with the standard library. The optional full run uses a pinned upstream dataset and scorer. Both record the dataset revision, prompt format and output truncation. The [reference checks](../tests/verify_ifeval.py) validate the local grader and exercise the full 541-prompt path with mocked responses.

## Later milestones and completion tests

Next consider [BFCL](https://proceedings.mlr.press/v267/patil25a.html) for tool selection and arguments, [GSM8K](https://github.com/openai/grade-school-math) for numeric reasoning and [RULER](https://arxiv.org/abs/2404.06654) for context length. BFCL-style parallel calls need a separate protocol because today’s board agent rejects multiple calls per turn. RULER needs reliable token counts and a truncation check. Add one suite at a time with known passes, known failures and a reference comparison.

**4 · Strengthen speed measurements.** Define short and long prompts, verify actual token counts, distinguish cold startup from warm requests and record cache policy. Preserve a reason for every unavailable rate. Verify with deterministic streams containing missing usage, hidden output and coalesced chunks. Measure prefill inside the engine when available. Client first-visible time includes more than prefill.

**5 · Add device evidence.** Start with one read-only collector on one device. Record measurement source, units, scope, clock alignment and sampling interval. Test a missing sensor and an actual fallback. Require a matched measured batch including failed attempts before reporting joules per success. Keep hardware-specific packages outside the offline core.

Defer automatic runtime switching, fleet scheduling, a database and an aggregate UI until the CSV and a matched device experiment expose a concrete need.

## Future workload · Can a small model set up an inference device?

Give a deployment agent a concrete goal. For example, a model served by oMLX on a MacBook could be asked to bring up LFM3-1.7B on a Dragonwing IQ9 EVK through GenieX, prefer the NPU and explain any limitations. Record the agent's model and runtime separately from the deployment it configures. Score setup independently of any subsequent inference benchmark.

Start with a resettable simulator and a small set of typed tools for inspecting resources, choosing an artifact, configuring a service and testing it. Vary the initial state across trials. Include a stopped service, an occupied port, an incompatible artifact, insufficient memory and an unavailable accelerator. Specify whether CPU fallback is permitted in each case. Leave unrelated services intact. Some tasks should end with a justified refusal.

An independent grader checks the resulting state, a fresh inference request, the selected artifact and the evidence behind placement claims. Track successful setups, correct refusals, false claims of success, forbidden changes, recovery, elapsed time, turns and tokens. Compare guided and documentation-assisted runs on the same fixtures. Defer SSH and real hardware until these checks work offline.
