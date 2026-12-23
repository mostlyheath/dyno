"""Optional, explicit download for the full IFEval run. Run from a Dyno checkout."""

from pathlib import Path
from urllib.request import urlopen

from dyno.ifeval import REVISION, SOURCE
from dyno.results import digest


def main():
    import nltk

    root = Path("private/ifeval-reference")
    base = f"https://raw.githubusercontent.com/google-research/google-research/{REVISION}"
    for filename, expected in SOURCE.items():
        relative = Path("instruction_following_eval") / filename
        path = root / relative
        if path.exists():
            data = path.read_bytes()
        else:
            with urlopen(f"{base}/{relative.as_posix()}", timeout=60) as response:
                data = response.read()
        if digest(data) != expected:
            raise SystemExit(f"Unexpected digest for {filename}. Use a fresh reference folder.")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as file:
                file.write(data)
        print(f"Verified {filename}")
    nltk.download("punkt_tab", download_dir=str(root / "nltk_data"), raise_on_error=True)


if __name__ == "__main__":
    main()
