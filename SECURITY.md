# Security

## Reporting a vulnerability

Use **Security → Report a vulnerability** on the repository if available. If that option is missing, open an issue requesting a private contact channel with no vulnerability details. Send the affected version, impact and a minimal synthetic reproduction privately. Never attach real credentials or unredacted traces.

## Using Dyno safely

- Read a configuration before using it. It controls the destination of live requests and can select an environment variable for a bearer token. Use a dedicated, limited credential and a trusted HTTPS endpoint for remote inference. The HTTP examples use loopback.
- Live requests can include prompts, conversation history and tool observations. Use only data you are permitted to send to that endpoint.
- The board tools operate on a simulated fixture. The model receives only the public request and observations needed for the task, but the complete answer key and initial state are readable in local case files.
- [Dataset generation](docs/datasets.md) can send synthetic source requests to writers and their rewrites to a second service. Review both destinations. Treat model text as untrusted data. Keep frozen answer keys, review pages and downloaded decisions private. The review page operates offline and contains the original and proposed wording.
- Keep configurations, run directories and HTML reports private. Files can include device details, model identifiers, prompts, answers, observations and model output. Redaction cannot identify every sensitive value. Review any material you plan to share and prefer reproductions made with synthetic data.
- Open only reports you trust. Reports include JavaScript for filtering and trace inspection. Generate them locally from known runs when possible.
- Keep CSV exports private. They contain deployment labels, model details and run IDs. Use public labels in profiles. The exporter prefixes potential spreadsheet formulas with an apostrophe. Import text columns as text and review the file before sharing it.

The default ignore rules cover `private/`, `runs/` and local configuration files. They cannot protect files that have already been committed.
