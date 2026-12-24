"""Read explicit local Linux sensor files around one measured batch."""

import threading
import time
from pathlib import Path

from dyno.lab import strict_json


class Sensors:
    def __init__(self, filename):
        self.samples = []
        self.done = threading.Event()
        self.config = None
        if not filename:
            return
        cfg = strict_json(Path(filename).read_bytes())
        channels = {"power_uw", "energy_uj", "temperature_mc"}
        if (
            not isinstance(cfg, dict)
            or cfg.keys() - channels - {"scope", "period_ms"}
            or not isinstance(cfg.get("scope"), str)
            or not cfg["scope"].strip()
            or not cfg.keys() & channels
            or {"power_uw", "energy_uj"} <= cfg.keys()
        ):
            raise ValueError(
                "expected sensor scope, temperature_mc and/or one of power_uw, energy_uj"
            )
        period = cfg.get("period_ms", 250)
        if type(period) is not int or not 20 <= period <= 60000:
            raise ValueError("sensor period must be 20 to 60000 ms")
        self.period = period / 1000
        self.paths = {key: Path(cfg[key]) for key in channels & cfg.keys()}
        if any(not p.is_absolute() for p in self.paths.values()):
            raise ValueError("use absolute sensor paths")
        self.config = dict(
            scope=cfg["scope"],
            period_ms=period,
            source="local Linux sensor files",
            channels={k: p.name for k, p in self.paths.items()},
            clock="monotonic seconds from first sample",
        )

    def sample(self):
        point = {"t": time.monotonic() - self.start_time}
        for key, path in self.paths.items():
            try:
                with path.open("rb") as f:
                    value = int(f.read(64))
                if abs(value) > 2**64 or (key != "temperature_mc" and value < 0):
                    raise ValueError()
                point[key] = value
            except (OSError, ValueError):
                point[key] = None
        self.samples.append(point)

    def collect(self):
        while not self.done.wait(self.period):
            self.sample()

    def start(self):
        if self.config:
            self.start_time = time.monotonic()
            self.sample()
            self.thread = threading.Thread(target=self.collect, daemon=True)
            self.thread.start()

    def stop(self):
        if not self.config:
            return dict(joules=None, scope=None, reason="no energy collector")
        self.done.set()
        self.thread.join()
        self.sample()
        return calculate(self.config, self.samples)


def calculate(config, samples):
    temperatures = [
        s["temperature_mc"] / 1000 for s in samples if s.get("temperature_mc") is not None
    ]
    result = dict(
        config,
        samples=samples,
        peak_c=max(temperatures, default=None),
        temperature_missing=sum(s.get("temperature_mc") is None for s in samples)
        if "temperature_mc" in config["channels"]
        else None,
        joules=None,
        reason=None,
    )
    channel = next((key for key in ("power_uw", "energy_uj") if key in config["channels"]), None)
    pairs = list(zip(samples, samples[1:]))
    if not channel:
        result.update(reason="temperature only")
    elif not pairs or any(s[channel] is None for s in samples):
        result.update(reason="incomplete energy readings")
    elif channel == "energy_uj":
        if any(b[channel] < a[channel] for a, b in pairs):
            result.update(reason="counter wrapped or reset")
        else:
            result.update(joules=(samples[-1][channel] - samples[0][channel]) / 1e6)
    elif (
        any(b["t"] - a["t"] > 2 * config["period_ms"] / 1000 for a, b in pairs) or len(samples) < 3
    ):
        result.update(reason="insufficient power sampling coverage")
    else:
        result.update(
            joules=sum((a[channel] + b[channel]) * (b["t"] - a["t"]) / 2e6 for a, b in pairs)
        )
    if result["joules"] == 0:
        result.update(joules=None, reason="no measurable change")
    return result
