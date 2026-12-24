# Evaluate an edge device without remote access

[Documentation](README.md) · [CLI reference](cli.md) · [How rankings work](experiments.md#edge-deployment-candidates)

Use this workflow when the inference device, such as a Dragonwing IQ9, is reachable only at the test site. Run Dyno on the device or on a nearby computer that can reach its server. Bring the result directory back for analysis. Your development machine needs no connection to the device.

This example tests a read-only technician application. A user asks for a sensor reading. Python executes the selected plan against simulated sensors. **The inference server runs on the hardware under test.** If the application will run entirely on the device, run Dyno there too. A separate client adds network time and runs the local rules and simulator on that client.

## 1. Prepare the test

Use the same Dyno source revision for collection and analysis. At the test site you need Python 3.9 or newer, the `dyno/` package directory with its fixtures and fonts, and a working model service. A clean source checkout also includes the examples. Keep private run data, unrelated configs and credentials off the transfer media. The JSON workflow below needs no package download.

From the source root, check the harness locally.

```sh
python3 -m dyno check
python3 -m dyno run --rules --workload extract --split main --out runs/site-baseline
```

Expect 16/18 passes on the bundled examples. This verifies that the local harness works. It exercises no inference server.

## 2. Describe the actual endpoint

Create `profiles/` and `private/` in the source root if needed. Save this example as `profiles/edge-unit.json`. Replace the placeholder model alias, server name and target label. The loopback URL assumes the server runs on the same machine as Dyno. For another host, use its trusted API root and follow the [credential guidance](../SECURITY.md#using-dyno-safely).

```json
{
  "url": "http://127.0.0.1:8000/v1",
  "environment": "edge",
  "deployment_target": true,
  "model": {"alias": "replace-with-served-model-id"},
  "device": {"target": "iq9"},
  "runtime": {
    "server": "replace-with-server-name",
    "interface": "chat-completions"
  }
}
```

Use `systemone` instead of `chat-completions` for a compatible [fixed-choice service](architecture.md#decision-interface). Both support this experiment. For a development server, set `environment` to `development` and `deployment_target` to `false`. For a trial device that is still under evaluation and should stay out of recommendations, use `edge` and `false`.

Start and verify the server independently. Confirm which device serves the model, then record the artifact digest, precision, runtime versions, cooling and power settings when known. [Compute evidence](methodology.md#deployment-evidence) has a separate purpose from the target declaration. Selecting a profile never switches the server to an NPU.

## 3. Freeze the comparison

Save the following as `private/edge-study.json`. The profile ID `edge-unit` comes from the filename. Replace the example thresholds with your application's requirements before collecting the measured results.

```json
{
  "name": "edge-study",
  "models": ["edge-unit"],
  "strategies": ["rules", "model", "hybrid"],
  "workload": "technician-extract",
  "split": "main",
  "repeats": 3,
  "warmups": 1,
  "order_seed": 100,
  "requirements": {
    "accuracy_min": 0.95,
    "p95_latency_ms": 500,
    "wrong_target_max": 0
  }
}
```

Check the selection offline. The plan should list one profile and the dry run should list three strategies. Neither command verifies the server.

```sh
python3 -m dyno plan --profile edge-unit --workload extract
python3 -m dyno experiment private/edge-study.json --dry-run
```

## 4. Run at the test site

The following smoke run sends six measured requests plus a warm-up to the configured service.

```sh
python3 -m dyno run --profile edge-unit --workload extract --split smoke --out runs/site-smoke
python3 -m dyno failures runs/site-smoke
```

Inspect `runs/site-smoke/manifest.json` for the returned model ID and `summary.json` for six scored trials. Investigate transport errors, invalid responses and unexpected IDs before proceeding. For extraction, the smoke run exercises the required interface directly. The agent tool probe tests a different contract.

Run the measured study once the smoke traces look right.

```sh
python3 -m dyno experiment private/edge-study.json
```

Each strategy gets 54 trials on 18 distinct requests. Rules make no model calls. The direct model handles every trial. Hybrid consults the server only for selected trials. Unscored warm-ups are separate. The printed report also appears in `runs/edge-study/report.md`. At 95% accuracy, 51/54 fails the threshold and 52/54 clears it. The other two limits still apply. If nothing qualifies, Dyno returns exit code 1. Keep the report and inspect each exclusion reason.

## 5. Bring the results back

Copy the complete `runs/edge-study/` directory to a fresh location with the same relative path on your analysis machine. Preserve the subdirectories, including the case snapshots. Treat the files as private. They can include prompts, outputs, host details and expected answers. Keep any device traces with the study and note the run IDs and intervals they cover.

Run these commands offline from the source root on the analysis machine.

```sh
python3 -m dyno export runs/edge-study --out runs/edge-study/history.csv
python3 -m dyno report runs/edge-study/technician-extract/hybrid-edge-unit --out runs/edge-study/hybrid.html
python3 -m dyno simulate runs/edge-study/technician-extract/model-edge-unit --out runs/site-simulation
```

Open **`runs/edge-study/results.json`** and find `workloads` → `technician-extract` → `edge_ranking`. Only fully scored, designated live targets meeting the thresholds appear here. Use the original report for this decision. Running `analyze` again omits the thresholds.

Review any wrong targets in the trial records. Compare the *measured* hybrid p95 and call count against the direct run. Use the separate simulation to explore routing changes. A replay cannot tell you how fast a new policy will run. Test promising changes on fresh requests and the intended hardware. The bundled examples alone cannot establish production reliability, thermal stability, accelerator placement or power use.
