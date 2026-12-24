# Architecture

```mermaid
flowchart LR
    D[Deployment profiles and flags] --> M[Profile selection]
    M -->|Offline| O[Plan]
    M -->|One live deployment| R
    E[Experiment definition] --> M
    E -->|One job per strategy and profile| R
    C[Case file] --> R[Task and stream runner]
    R -->|Prompt and public tools| B[Backend]
    B -->|Response| P[Protocol parser]
    B -->|IFEval text| I[Instruction checks]
    I --> L
    P -->|Typed action| S[Simulator]
    S -->|Observation| R
    P -->|Final answer or failure| G[Grader]
    S -->|Evidence and state| G
    G --> L[Local run files]
    R -->|Timings and usage| L
    L --> V[Comparison and HTML report]
    L --> H[CSV history and dashboard]
    L --> Q[Regression gates]
    X[Python SDK] --> L
    L --> A[Strategy analysis]
    A --> K[General and edge rankings]
    L -->|Direct extraction responses| T[Offline policy simulation]
```

## Boundaries

- [CLI](../dyno/cli.py) selects a command and handles exit codes. [Configuration](../dyno/config.py) matches local profiles and checks workload compatibility. The offline plan stops here. A live command constructs one adapter for the selected endpoint.
- The [scenario builder](../dyno/scenarios.py) computes answers from facts. Optional [author adapters](../dyno/authors.py) send only the source request and style to writers and the rewrite and public contract to reviewers. The [dataset commands](../dyno/datasets.py) prepare manual reviews and freeze fixtures for the runner. Authoring services are unnecessary during evaluation.
- [Runner](../dyno/runner.py) writes the trial order, starts a fresh trial for each case and appends each result before starting the next.
- [Experiments](../dyno/experiment.py) validate a matrix, resolve each job and invoke the same runner as a single execution. Analysis groups results by workload and separates general rankings from eligible edge deployments. A matrix saves its thresholds in the experiment directory.
- [Policy simulation](../dyno/simulate.py) reads direct extraction responses and reruns the technician grader locally. Routing sees the prompt and local decision before requesting the saved response. Simulation reports stay separate from measured run directories and hardware rankings.
- [History](../dyno/history.py) checks each finalized run against its ledger, deduplicates by run ID and atomically replaces a derived CSV. It reads saved evidence offline and leaves the run files untouched.
- [IFEval](../dyno/ifeval.py) loads a text suite, sends one prompt directly to Chat Completions and grades the public response. The smoke scorer uses the standard library. The full reference scorer is loaded only for the main split. Both paths bypass the simulator and tool parser.
- [Backends](../dyno/backends/) accept public conversation data, tool definitions or question specifications. The scripted fixture uses only prompts and observations. Production adapters receive no fixture, simulator state, answer key or grading rules.
- [Protocol](../dyno/protocol.py) records attempts before dispatch and parses the response. Native mode requires a function name, JSON arguments and a unique nonblank call ID within a trial. The simulator response carries the matching ID. JSON mode describes tools in the prompt and accepts one strict JSON object per turn, with no repair.
- [Lab](../dyno/lab.py) validates both inputs and observations, owns the simulated board and enforces permissions. Model output never runs as code. Tool notes remain untrusted data.
- [Grading](../dyno/grading.py) scores observations, state and answer independently of wire format. [Technician](../dyno/technician.py) adds one-turn routing and extraction. [Hybrid](../dyno/hybrid.py) selects local execution or a model call, and can replay recorded proposals.
- [Telemetry](../dyno/telemetry/) observes the run. [Results](../dyno/results.py) computes metrics and validates pairs. [Reports](../dyno/report.py) use recorded evidence and a bundled template, with no server or remote assets.

## Chat interface

A Chat Completions backend receives a POST at the configured API root plus `/chat/completions`. For agents in native mode it receives the public function schemas. For JSON agents, the assistant returns an action like `{"tool":"resolve_bay","args":{"bay":26}}` or a final answer like `{"final":"3098"}`. One-turn classification and extraction use a separate JSON contract with no tools.

The agent probe asks for a disposable read, checks the arguments and correlation with an unpredictable result, then tests a separate no-call control. Declarations and observations stay separate. Explicit lack of support excludes that protocol. Ambiguity stays unknown. Integration errors and ambiguous probes do not silently change formats. Inspect smoke results before running a full experiment.

## Decision interface

The optional `systemone` adapter sends a POST to the API root plus `/systemone`. Its body contains `model`, the user prompt in `state`, and named `questions`. Classification requests a single choice with a fixed label map. Extraction also requests a text span. The adapter checks the returned model ID and answer types. It sends no generation settings.

For an extraction request, the public response has this shape. The names and counts below are illustrative.

```json
{
  "model": "example-model",
  "answers": {
    "action": {"type": "choice", "choice": "fan_rpm"},
    "target": {"type": "text", "text": "bay 26"}
  },
  "usage": {"input_tokens": 120, "output_tokens": 0},
  "latency_ms": 30
}
```

A missing span is null. Server timing and client elapsed time are stored separately. This interface does not receive multi-turn agent or streaming benchmark requests.
