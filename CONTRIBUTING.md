# Contributing to Dyno

Start with a small, reproducible example. A useful bug report includes your Python version, the command with private values removed, a synthetic input, the expected result and what happened. For security issues, follow [the disclosure process](SECURITY.md).

## Development

Run the offline checks from the project root. They use scripted responses and simulated HTTP exchanges. No model, accelerator, credentials or running inference service is needed.

```sh
python3 -S -m dyno check
python3 -S -m unittest discover -s tests -v
python3 -m dyno demo --out runs/contribution
```

Expect eight losses, zero gains and 40 shared successes. Open `runs/contribution/report.html` and inspect one failed trace. Choose a fresh path for each run.

For an editable install, formatting checks and a release build, use a virtual environment.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e . build ruff==0.17.8
ruff check .
ruff format --check .
python -m build
```

## Pull requests

- Include a regression test with a fix. Put installed offline checks in [dyno/tests](dyno/tests/) and source distribution checks in [tests](tests/).
- Keep the runtime standard-library only. Mock services in tests and keep credentials, configuration, run folders and real prompts out of changes.
- For a task, follow [the case guide](docs/creating-evals.md). Add synthetic fixtures and explain the evidence required for a pass. Explicitly list new public JSON files in `.gitignore` and the package data in `pyproject.toml`.
- For a scoring change, update [the methodology](docs/methodology.md) and comparison checks. Describe which prior results remain comparable.
- Review the staged file list and diff before committing. Include only material you have the right to contribute.

Contributions intentionally submitted for inclusion are covered by the [Apache License 2.0](LICENSE), including its contributor patent terms.
