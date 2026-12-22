"""Optional, single-process RSS sampler. No inference or device dependencies."""

import os
import subprocess
import sys
import threading
from pathlib import Path


def rss_bytes(pid):
    if sys.platform.startswith("linux"):
        pages = Path(f"/proc/{pid}/statm").read_text().split()[1]
        return int(pages) * os.sysconf("SC_PAGE_SIZE")
    if sys.platform == "darwin":
        return (
            int(
                subprocess.check_output(
                    ["ps", "-o", "rss=", "-p", str(pid)], stderr=subprocess.DEVNULL, timeout=1
                )
            )
            * 1024
        )
    raise OSError("unsupported platform")


class RSS:
    def __init__(self, pid):
        self.pid = pid
        self.values = []
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.collect, daemon=True)
        self.reason = None if pid else "no local PID requested"

    def collect(self):
        while not self.done.wait(0.25):
            self.sample()

    def sample(self):
        try:
            self.values.append(rss_bytes(self.pid))
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            self.reason = "process RSS unavailable"

    def start(self):
        if self.pid:
            self.sample()
            self.thread.start()

    def stop(self):
        if self.pid:
            self.done.set()
            self.thread.join()
        return dict(
            pid=self.pid,
            scope="one local process",
            period_ms=250,
            unit="bytes",
            source={"linux": "/proc/statm", "darwin": "ps"}.get(sys.platform),
            samples=len(self.values),
            peak=max(self.values, default=None),
            reason=self.reason,
        )
