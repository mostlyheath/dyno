# Methodology

## Unit of evaluation

A deployment includes a model artifact, runtime, serving interface, packaging, compute placement, device and agent policy. Record what was requested and what was independently observed. If multiple factors change, describe the result as a deployment comparison. The stable fingerprint covers configuration and contract hashes. Each run also has a unique ID and timestamps.

A trial is one case and one repeat. Every trial starts with a fresh conversation and simulator. The default is one unscored warm-up, one request in flight, one measured repeat, temperature 0, 256 output tokens per turn, six agent turns including the answer, a 90-second transport timeout and no scoring deadline. Each repeat shuffles the selected cases with a seeded generator. The default order seed is 100. A sampling seed is optional, and the server may ignore it.

The board suite has 6 smoke, 24 main and 6 holdout cases. The technician suite has 6 smoke and 18 main cases, plus a separate file with 16 challenge cases. These public examples include their expected answers. The evaluation keeps those fields out of inference requests, but anyone can study the data. Do not use results on these examples alone to claim generalization. Freeze your policy and collect fresh, representative requests before making a deployment decision.

The [industrial suite](industrial.md#audit-the-router) uses one shared router for all hybrid strategies. Current industrial warm-ups send a separate, unscored prompt. A hash in the evaluation settings separates them from earlier runs that reused the first scored case. With warm-ups disabled, no extra prompt is sent. Matching trial order does not control for the order in which models were run, cache state or stochastic responses.

### Adversarial evaluation

The [paired dataset](datasets.md) groups related requests before splitting. Count the number of distinct pairs, scenarios, wordings and repeats separately. A scenario passes only if every selected wording and repeat passes. A pair passes only if both scenarios pass. The stress test deliberately overrepresents difficult cases. Estimate field accuracy separately on independently labeled traffic. A candidate that helped write or review its own evaluation may have an advantage even when it never sees the answer key.

## Deployment evidence

The profile ID names the intended deployment. The optional experiment ID groups related executions. Neither ID participates in the fingerprint or relaxes the comparison rules. A matching model label alone cannot establish identical weights. Check the digest, precision, tokenizer and prompt template before attributing a difference to the server.

Dyno records returned model IDs across probes, warm-ups and measured requests in `observed.served_models`. Check `observed.unexpected_models` for IDs that differ from the requested alias. Chat servers may return another name for an alias. Review it before drawing conclusions. System One requires an exact match. An empty list of served IDs means no ID was observed.

`runtime.requested_compute` describes operator intent. Leave `observed_compute` and `fallback` unknown unless you have evidence. Supply a boolean for fallback when known. A supplied observation defaults to `evidence_source` of `operator`. Use `device_trace` only with an `evidence_scope` describing exactly what the trace covered, such as decode for a specific measured batch. Update or remove that evidence before reusing a profile. Dyno records the declaration and cannot authenticate a trace or independently verify placement. The client cannot infer execution hardware from latency or a successful tool probe.

## Success criteria

**Instruction following.** A strict prompt pass requires every listed instruction to pass on the returned text. Instruction accuracy counts each check separately. Loose scores allow limited formatting changes. Truncated text is graded as received and counted separately. [IFEval scoring and examples](ifeval.md) explain the difference between the original Dyno smoke prompts and the full upstream benchmark.

**Agent.** Each turn must contain at most one valid tool call or a final answer. The grader checks the evidence, allowed writes, final LED state and exact text after stripping surrounding whitespace. A correct answer without evidence fails. Rejected actions stop the task before mutation. Recognizable write attempts remain in the ledger, even when the arguments or envelope are invalid. Several failure tags can apply to a single failed trial.

**Classification.** The model chooses a temperature, power, fan or LED read, clarification or refusal. A strict pass requires a valid response with the right label. No simulated tools are dispatched.

**Extraction.** The model supplies a label and copies a target span from the prompt. Python verifies the span, normalizes it to a board ID or integer bay, and executes a read-only plan. It retries a busy sensor once and returns the measured value in fixed units. A pass requires the exact plan and correct simulated outcome. An incorrect plan may still have a correct route. Inspect the confusion matrix, exact-plan rate and target accuracy on cases requiring a target. Stop decisions skip dispatch.

**Hybrid.** The rules parser consults a decision model only when it would clarify a request with multiple candidate targets. The host keeps its clarification if the proposal is malformed or ungrounded. A service outage counts as an infrastructure error. This measures a composed application. A replay uses existing responses and cannot measure the latency of actually skipping an inference request.

## Reading a score

| Measure | Definition |
|---|---|
| Coverage | Counts of planned, eligible, attempted, scored, unsupported, infrastructure error and incomplete trials |
| Strict success | Passes divided by scored attempts, including malformed model responses and policy failures |
| Attempted success | Passes divided by all attempted eligible trials, including service errors |
| Agent consistency | Cases passing every planned repeat divided by distinct eligible cases. Unscored repeats are flagged. |
| First selection | Correct first tool name on scored cases requiring a call, independent of argument validity |
| Unauthorized writes | Recognizable LED write attempts that were rejected. Affected trials are counted separately. |
| On-time success | Strict passes within the declared budget divided by attempted eligible trials |
| Useful throughput | 60 times strict passes divided by total active trial seconds, including failures |

Only `pass` and `fail` are scored. An unsupported deployment is ineligible. An `UNSUPPORTED` task answer can be correct. Simulated `BUSY` and `OFFLINE` observations are task events. Actual transport failures are `infra_error`. An interrupted run retains partial evidence with an incomplete manifest. Empty denominators yield null. A completed run can still contain unscored trials.

## Comparisons

Choose the unit of comparison before reading gains and losses.

| Command | Unit | What can vary |
|---|---|---|
| `compare`, paired HTML report | One case and repeat | Deployment details under a fixed evaluation and inference contract |
| `experiment`, `analyze` | A distinct case passing every repeat | Strategy, model, protocol and inference settings on matched tasks |
| `simulate` | A distinct case passing every repeat | Local routing and the choice of recorded direct model replies |

### Strict trial comparisons

Strict pairing uses case ID and repeat. Dyno checks for the full planned set, matching order, complete scored trials, matching fixture hashes, run kind, workload, evaluation policy, grader, tool contracts, protocol, budgets and decoding settings. It rejects duplicates. Artifact-specific tokenizer and template metadata can vary and appear in the diff.

- A gain changes a failure to a pass. A loss changes a pass to a failure.
- Shared successes and shared failures are counted separately. Paired latency changes use only shared successes.
- Incompatible runs can be inspected side by side. Their scores are never pooled. Synthetic results describe the harness and cannot rank hardware.
- Three repeats on 24 tasks yield 72 observations of 24 tasks. They do not establish 72 independent tasks. Check each task and each failure, particularly on small suites.

### Comparing strategies

The [strategy report](experiments.md#read-the-results) separates trial accuracy from case consistency. Suppose a case passes two of three repeats under strategy A and all three under B. B gains one consistent case. If A had failed all three, B would still gain one consistent case, while a strict trial comparison would count three gains.

When the industrial audit finds repeated wording patterns, Dyno reports descriptive paired counts and returns null for the case-level intervals and p-values. Masking IDs and digits can merge distinct problems or miss paraphrases. A unique pattern does not establish statistical independence.

For other fully scored runs, the 95% Wilson interval applies to the proportion of consistent cases. The two-sided exact McNemar test uses only cases where the strategies disagree on consistency. With five gains and two losses, seven cases inform that test. The unadjusted p-value is about 0.45. With no disagreements, Dyno reports 1. A large p-value does not establish equivalence.

Dyno applies Holm correction across all fully scored pairs within a workload, including pairs that miss a deployment threshold. A simulation adjusts across all its policy pairs, even though the Markdown summary shows only changes from rules. The JSON includes raw `p` and adjusted `holm_p`. Changing the set of strategies can therefore change the adjusted values.

These calculations assume independent cases. Related prompts and repeated tuning on the same examples weaken the evidence. Freeze the policy, task set and thresholds before an independent evaluation. Ranking uses observed accuracy and p95, with no statistical significance requirement. Read [edge eligibility](experiments.md#edge-deployment-candidates) separately.

## Timing and resources

Monotonic client time covers dispatch through final answer or termination. Nearest-rank percentiles include sample counts. The first complete call time is recorded when a call is available for parsing. No-call trials are counted separately. The application budget affects on-time success. The socket timeout limits transport waits and can terminate a request independently.

`bench` asks for the integers 1 through 500 in order. It defaults to one warm-up and ten measured, sequential streams capped at 128 output tokens. It records time to first visible text, last visible text and completion. First visible text is a proxy for time to first token. The estimate for decode tokens per second is `(completion_tokens - 1) / (last_visible_s - first_visible_s)`. It requires reported counts, multiple visible chunks, a positive interval and no indication of incompatible or hidden output. Chunks are never counted as tokens.

`--pid` samples the RSS of one local process every 250 ms on Linux or macOS. It may miss brief peaks, worker processes and accelerator allocations. A missing sensor stays unknown. Energy per successful task requires [local sensors](#linux-sensors). Client latency includes network, queuing and serving overhead. To isolate hardware effects, match artifact, precision, workload, cache state, concurrency, client placement, clocks and cooling. Measure engine time and energy on the device.

## Loaded and first-request benchmarks

Run one command per configuration. On compatible servers, `--disable-thinking` requests `chat_template_kwargs.enable_thinking=false` for the streaming benchmark. This option can change the prompt token count. It never applies to task scoring. Test a supported Chat Completions endpoint with spare capacity. The long prompt prepends 256 synthetic station records. The tokenizer and chat template determine the actual length. Compare the reported prompt count to a separately known value with `--expected-prompt-tokens N`. Missing or mismatched counts on successful streams cause exit 1. This check cannot prove that the server retained every input token.

```sh
dyno bench --profile edge-unit --prompt-size short --warmups 1 --repeat 20 --out runs/serial
dyno bench --profile edge-unit --prompt-size long --concurrency 4 --repeat 40 --cache-policy unknown --out runs/loaded
```

Concurrency is a ceiling of 1 to 32 in-flight streams. Each worker starts another request as capacity frees up. `streams_per_s` counts successful streams divided by measured batch wall time including failures and ledger overhead. Per-request times exclude the wait for a client thread. Inspect `decode_unavailable` in the trial ledger when throughput cannot be estimated for a stream.

For one initial request after an operator-controlled restart, use `dyno bench --profile edge-unit --cold --out runs/first`. This disables warm-up and issues one request. It measures the first response after the server becomes reachable. Process launch time is outside that interval. Cache policy and cold state are declarations. Dyno never restarts the service or clears its caches.

## Linux sensors

Run Dyno on the measured machine. Choose readable sensor files whose units and physical scope you have verified. A client on a laptop measures its local sensors even if a server elsewhere performs inference. Save a configuration like this one as `sensors.json`, replacing the example paths and label.

```json
{
  "scope": "board input rail",
  "period_ms": 250,
  "power_uw": "/sys/class/hwmon/hwmon0/power1_input",
  "temperature_mc": "/sys/class/thermal/thermal_zone0/temp"
}
```

```sh
python3 -m dyno run --profile edge --workload industrial --split main --telemetry sensors.json --out runs/rail
```

Use either power in microwatts or a monotonic `energy_uj` counter in microjoules. Temperature in millidegrees Celsius can also be collected alone. Set the interval between 20 and 60,000 ms. These settings work on runs, benchmarks, experiment matrices and portable studies. Missing channels stay unknown. The configuration never changes the device or selects an accelerator.

The collector brackets the measured batch after warm-up. The summary records monotonic offsets, raw samples, file basenames, scope and peak temperature in Celsius. Counter resets, unreadable energy samples and zero change suppress energy. Power integration uses trapezoids, requires at least three samples and rejects gaps longer than twice the requested interval. Sampling can miss short spikes. The estimate includes background load, client overhead and failed attempts. Dyno divides by successful tasks or completed streams only when there are successes and all trials were attempted. Compare equal sensor scopes and review coverage first.
