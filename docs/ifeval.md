# Evaluating instruction following

Can a model satisfy several explicit constraints at once? Dyno sends a single user message and checks the returned text in Python. There is no tool call, simulated device or judge model. A passing response can still be factually wrong. For example, a check for JSON and the word “available” cannot tell you if a meeting room is actually free.

## Read a failure in two minutes

```sh
python3 -m dyno demo --suite ifeval --out runs/ifeval-demo
```

Open `runs/ifeval-demo/report.html`. Select `ifeval-1`. Both scripted answers mention the pump and vibration. The candidate adds a comma. That costs one instruction and the whole prompt. Now select `ifeval-2`. An extra introductory line breaks the quotation requirement. Loose scoring can discard that line.

| Scripted response set | Strict prompts | Strict instructions | Loose prompts | Loose instructions |
|---|---:|---:|---:|---:|
| Reference | 8/8 | 16/16 | 8/8 | 16/16 |
| Regression | 4/8 | 12/16 | 6/8 | 14/16 |

**Strict** uses the original response. **Loose** tries the original and variants that remove asterisks, the first line, the last line or both boundary lines. A different variant can satisfy each instruction. Empty or whitespace-only text fails. A prompt passes when every instruction passes under that method. Instruction accuracy weights each individual check equally, including repeated instruction types on one prompt.

## Choose the workload size

| Split | Suite in the results | What runs | Default output cap |
|---|---|---|---:|
| `smoke` | `dyno-ifeval-smoke-v1` | 8 original Dyno prompts, 16 checks, built-in Python scorer | 256 tokens |
| `main` | `ifeval-541` | 541 upstream prompts, 834 checks across 25 types, optional reference scorer | 2048 tokens |

The [smoke fixtures](../dyno/suites/ifeval/smoke.json) are a small adaptation of the [IFEval methodology](https://arxiv.org/abs/2311.07911). Report them as Dyno smoke results. The main run uses the complete [Google Research inputs and scorer](https://github.com/google-research/google-research/tree/e6890f85757dd84e27ca6df2dd30651dafad28e0/instruction_following_eval). The [dataset card](https://huggingface.co/datasets/google/IFEval) and [upstream license](https://github.com/google-research/google-research/blob/e6890f85757dd84e27ca6df2dd30651dafad28e0/LICENSE) identify Apache 2.0. Upstream files stay outside Dyno's distribution.

### Try a live smoke run

Start your Chat Completions server and prepare a [profile](getting-started.md#select-a-deployment-profile). Substitute your profile ID for `iq9-geniex`. You can also use `--config config.local.json`. No agent capability probe is needed.

```sh
python3 -m dyno plan --profile iq9-geniex --workload ifeval --split smoke
python3 -m dyno run --profile iq9-geniex --workload ifeval --split smoke --out runs/if-smoke
python3 -m dyno report runs/if-smoke --out runs/if-smoke/report.html
python3 -m dyno failures runs/if-smoke
```

Dyno sends the prompt verbatim as the only user message, with the model alias and sampling settings. The server applies its own chat template. Answer examples and checker arguments stay local. The fixed-choice adapter, rules, hybrid mode, custom case files and agent protocol flags are incompatible. The plan checks the deployment offline. A main run also checks the reference environment before making an inference request.

## Optional reference setup

Run these commands once from a trusted checkout with Python 3.12 or newer and `uv`. They install an isolated environment, fetch five pinned Google Research files and download NLTK's English tokenizer resources. Only this preparation step needs an internet connection. The [preparation script](../scripts/prepare_ifeval.py) checks file digests before writing. Both directories live under the ignored `private/` folder.

```sh
uv venv private/ifeval-env
uv pip install --python private/ifeval-env/bin/python absl-py==2.5.1 langdetect==1.0.9 immutabledict==4.3.1 nltk==3.10.4
private/ifeval-env/bin/python -m scripts.prepare_ifeval
```

### Verify the scorer

Set these environment variables in each new shell, from the project root. Only add trusted Python code to the import path.

```sh
export PYTHONPATH="$PWD/private/ifeval-reference"
export NLTK_DATA="$PWD/private/ifeval-reference/nltk_data"
private/ifeval-env/bin/python -m unittest discover -s tests -p verify_ifeval.py -v
```

The [optional tests](../tests/verify_ifeval.py) compare both methods on 208 smoke case and answer combinations. They also run the entire upstream dataset through a mock Chat Completions endpoint and check the resulting artifacts. The offline `dyno check` suite needs none of these dependencies.

### Run the full benchmark

The following command makes 541 measured requests and one unscored warm-up by default. Use a fresh output directory. Set the output cap explicitly to keep it constant across profiles. Check that the model context can fit both the prompt and output.

```sh
private/ifeval-env/bin/python -m dyno run --profile iq9-geniex --workload ifeval --split main --max-tokens 2048 --experiment-id iq9-instructions --out runs/if-geniex
python3 -m dyno report runs/if-geniex --out runs/if-geniex/report.html
python3 -m dyno export runs --out runs/benchmarks.csv
```

Use the same settings on a second profile. Compare two complete, fully scored runs with `python3 -m dyno compare runs/if-geniex runs/if-llama`. Reports, CSV export and comparison work offline without the reference scorer. Keep data revision, template, sampling, output cap and repeat count with any published numbers.

## Interpret the evidence

- `manifest.json` records the dataset revision, snapshot hash, prompt format, protocol, sampling settings and grader identity. The main split also records tokenizer and language detection package versions. Dyno sets the language detector seed to zero while scoring.
- `trials.jsonl` records the returned text, individual checks in prompt order, finish reason, usage and elapsed request time. Timing stops before grading. Scoring sees the original visible response before artifact redaction. A redacted answer may differ from the graded text.
- `summary.json` uses `strict` for prompt accuracy. Each of `instruction_strict`, `prompt_loose` and `instruction_loose` includes its numerator, denominator and fractional rate. A tool call or missing text fails. Transport errors and unsupported trials are unscored. Report coverage alongside scores. Partial coverage cannot establish full-benchmark accuracy.
- A `length` finish marks an output as truncated. A `stop` finish marks it as complete. Other finish reasons leave truncation unknown. Dyno scores the text it received, so even a cut-off answer can satisfy a constraint. Review the truncation counts before comparing results. Dyno cannot detect silent input truncation by the server.
