"""Portable offline experiments. Keep execution and data-only import separate."""

import argparse
import json
import tempfile
import zlib
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from dyno import config, experiment, history, lab
from dyno.results import digest, load_run

FILES = history.ARTIFACTS | {"cases.json"}
LIMIT = 256 * 1024 * 1024
BOOT = """import sys, tempfile, zipfile, os
from pathlib import Path
os.umask(0o077)
with tempfile.TemporaryDirectory() as folder:
    with zipfile.ZipFile(sys.argv[0]) as z:
        z.extractall(folder)
    sys.path.insert(0, folder)
    from dyno.bundle import launch
    sys.exit(launch(Path(folder)))
"""


def build(args):
    spec = experiment.read(args.file)
    jobs = experiment.validate(spec)
    if "ifeval" in jobs and spec.get("split", "main") == "main":
        raise ValueError("IFEval main requires the external dataset and scorer")
    files = {"__main__.py": BOOT.encode()}
    if "cases" in spec:
        cases = Path(spec["cases"]).read_bytes()
        if not isinstance(lab.strict_json(cases), list):
            raise ValueError("expected a case list")
        files["fixtures.json"] = cases
        spec["cases"] = "fixtures.json"
    files["study.json"] = json.dumps(spec, allow_nan=False).encode()
    # Include only runtime modules and published fixtures, never profiles or adjacent files.
    root = config.ROOT
    modules = "__init__ __main__ bundle cli config dashboard experiment gate grading history hybrid ifeval industrial industrial_audit lab protocol report results runner simulate technician backends/__init__ backends/scripted backends/transport telemetry/__init__ telemetry/memory telemetry/linux".split()
    assets = [
        "suites/" + name + ".json"
        for name in (
            "industrial",
            "board_lab/cases",
            "ifeval/smoke",
            "technician/technician",
            "technician/field-check",
        )
    ]
    for name in [m + ".py" for m in modules] + assets:
        files["dyno/" + name] = (root / name).read_bytes()
    with ZipFile(args.out, "x", compression=ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    print(args.out, "· SHA-256", digest(Path(args.out).read_bytes()))
    return 0


def launch(folder):
    p = argparse.ArgumentParser()
    p.add_argument("--telemetry", help="local Linux sensor configuration JSON")
    p.add_argument("--profiles", default="profiles")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--out", required=True, help="fresh experiment directory, also creates DIR.zip")
    args = p.parse_args()
    out = Path(args.out)
    archive = Path(str(out) + ".zip")
    try:
        if not args.dry_run and archive.exists():
            raise ValueError("result archive already exists")
        args.file = folder / "study.json"
        spec = experiment.read(args.file)
        if "cases" in spec:
            spec["cases"] = str(folder / "fixtures.json")
            args.file.write_text(json.dumps(spec), encoding="utf-8")
        result = experiment.run(args)
        if not args.dry_run:
            pack(out, archive)
        return result
    except (OSError, KeyError, ValueError, TypeError) as error:
        p.error(str(error))


def pack(root, archive):
    checks = {}
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
        for folder in history.run_folders(root):
            for file in sorted(FILES):
                data = (folder / file).read_bytes()
                key = (folder / file).relative_to(root).as_posix()
                checks[key] = digest(data)
                z.writestr(key, data)
        z.writestr("checksums.json", json.dumps(checks))
    print("Private results ·", archive)


def unpack(z, stage):
    names = z.namelist()
    if (
        len(names) > 4097
        or len(set(names)) != len(names)
        or sum(f.file_size for f in z.infolist()) > LIMIT
        or "checksums.json" not in names
    ):
        raise ValueError("duplicate, oversized or incomplete archive")
    checks = lab.strict_json(z.read("checksums.json"))
    if (
        not isinstance(checks, dict)
        or not checks
        or checks.keys() != set(names) - {"checksums.json"}
    ):
        raise ValueError("invalid checksum index")
    folders = set()
    for key, value in checks.items():
        workload, label, name = key.split("/")
        if workload not in experiment.WORKLOADS or name not in FILES:
            raise ValueError("unexpected result file")
        folder = stage / workload / config.identifier(label)
        data = z.read(key)
        if digest(data) != value:
            raise ValueError("checksum mismatch")
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / name).open("xb") as f:
            f.write(data)
        folders.add(folder)
    if len(checks) != len(folders) * len(FILES):
        raise ValueError("missing run artifacts")
    for folder in folders:
        m, _ = load_run(folder)
        if m["workload"] != experiment.WORKLOADS[folder.parent.name]:
            raise ValueError("workload mismatch")
    rows, skipped, duplicates = history.collect(stage, lambda warning: None)
    if skipped or duplicates or len(rows) != len(folders):
        raise ValueError("expected complete, distinct, valid runs")
    for row in rows:
        if row["kind"] not in ("rules", "live"):
            raise ValueError("unexpected result kind")
    return len(rows)


def restore(args):
    target = Path(args.out)
    if target.exists():
        raise ValueError("choose a new output directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp) / "runs"
        try:
            with ZipFile(args.file) as z:
                count = unpack(z, stage)
        except (
            BadZipFile,
            zlib.error,
            RuntimeError,
            EOFError,
            RecursionError,
            OverflowError,
        ) as error:
            raise ValueError("invalid results archive") from error
        if target.exists():
            raise ValueError("output exists")
        stage.rename(target)
    print(target, "·", count, "runs")
    return 0
