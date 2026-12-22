"""Compatibility entry point for replaying recorded decisions."""

import sys

from dyno.cli import main

if __name__ == "__main__":
    raise SystemExit(main(["replay", *sys.argv[1:]]))
