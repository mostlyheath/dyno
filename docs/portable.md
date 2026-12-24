# Portable experiments

Carry a study to a machine outside your network. Both sides need Python 3.9 or newer with standard ZIP support. Start with the offline rules example to check the transfer.

## Build on the analysis machine

```sh
python3 -m dyno bundle examples/experiment.json --out study.pyz
```

The executable archive contains Dyno's runner, published fixtures, the study specification and any explicit case file. Resolve case paths from your working directory. Review custom files for sensitive material. The builder leaves server profiles, credentials, model weights and previous runs behind. IFEval main needs a separate dataset and scorer and cannot travel in this format.

For [paired industrial datasets](datasets.md), validate the frozen directory before bundling and point the study's `cases` field at its `cases.json`. The archive includes every split in the supplied file, including expected answers. Keep the frozen directory on the analysis machine. The device needs no writer or reviewer endpoints. Run `dyno breakdown FROZEN runs/field/industrial/*` after importing the results.

## Run on the device

Copy the archive and verify the printed SHA-256 through a trusted channel. Run only archives you trust. An executable Python archive can run arbitrary code.

```sh
python3 -S study.pyz --out field --dry-run
python3 -S study.pyz --out field
```

The experiment writes a normal directory and a separate `field.zip` with only run evidence and checksums. Keep the original directory for its experiment summary and any diagnostics. A missed threshold can still produce a valid return archive.

For a live trial, bundle the [IQ9 study](edge-evaluation.md) instead. Keep the trusted profiles on the device and supply `--profiles DIR` on both invocations. Supply any API keys via local environment variables. Add `--telemetry FILE` on the device for [local sensor readings](methodology.md#linux-sensors). Verify the actual server and compute placement independently. The machine running the study needs access to that endpoint.

## Inspect the returned data

Copy only the private result ZIP back. It includes host metadata, prompts, answers and trial logs. The checksums detect corruption. They cannot authenticate the sender or a hardware claim.

```sh
python3 -m dyno import field.zip --out runs/field
python3 -m dyno dashboard runs/field --out runs/field/dashboard.html
```

Import accepts up to 1,024 distinct experiment runs and 256 MiB uncompressed. It checks the file list, hashes, fixture and trial coverage and core summary fields in a temporary directory before publishing a fresh output directory. It never executes the archive. Use [analyze](experiments.md) on the returned strategy directories to recompute comparisons.
