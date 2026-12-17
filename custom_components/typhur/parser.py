"""Typhur status messages → values, and the time-to-target estimate. No Home Assistant imports."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

# Probe names of the Sync Dual are colours; the Quad uses probe1..probe4
PROBE_LABEL = {
    "en": {"dark": "Dark", "bright": "Bright"},
    "nl": {"dark": "Donker", "bright": "Licht"},
}


def probe_label(color: str, lang: str = "en") -> str:
    labels = PROBE_LABEL.get(lang[:2], PROBE_LABEL["en"])
    if color in labels:
        return labels[color]
    if color.startswith("probe") and color[5:].isdigit():
        return ("Sonde " if lang.startswith("nl") else "Probe ") + color[5:]
    return color.capitalize()


def f10_to_c(value: Any) -> float | None:
    """Tenths of °F (the cloud format) → °C, one decimal."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round((v / 10.0 - 32.0) * 5.0 / 9.0, 1)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def is_status(msg: dict[str, Any]) -> bool:
    return "status:report" in str(msg.get("cmdType", ""))


def parse_status(msg: dict[str, Any]) -> dict[str, Any]:
    """One status:report → {"device": {...}, "probes": {color: {...}}}."""
    data = msg.get("cmdData") or {}
    device = {
        "battery": _num(data.get("batteryValue")),
        "wifi_rssi": _num(data.get("wifiRssi")),
    }
    probes: dict[str, dict[str, Any]] = {}
    for p in data.get("probes") or []:
        if not isinstance(p, dict) or not p.get("probeColor"):
            continue
        sp = p.get("setParams")
        first = sp[0] if isinstance(sp, list) and sp and isinstance(sp[0], dict) else None
        target = f10_to_c(first.get("setTemperature")) if first and first.get("setTemperature") not in (None, "") else None
        probes[str(p["probeColor"])] = {
            "temperature": f10_to_c(p.get("curTemperature")),
            "ambient": f10_to_c(p.get("curAmbientTemperature")),
            "target": target,
            "battery": _num(p.get("batteryValue")),
            "state": str(p["cookingState"]) if p.get("cookingState") not in (None, "") else None,
        }
    return {"device": {k: v for k, v in device.items() if v is not None}, "probes": probes}


@dataclass
class EtaTracker:
    """When will this probe reach its target? A straight line through the last minutes of readings."""

    window: float = 6 * 60  # seconds of readings used for the line
    min_span: float = 2 * 60  # at least this much time in the window
    min_rise: float = 0.05  # °C per minute; slower = no estimate
    max_minutes: float = 24 * 60
    samples: deque = field(default_factory=lambda: deque(maxlen=400))

    def add(self, t: float, temp: float | None) -> None:
        if temp is None:
            return
        if self.samples and temp < self.samples[-1][1] - 15:
            self.samples.clear()  # the probe went into new meat: start again
        self.samples.append((t, temp))
        while self.samples and self.samples[0][0] < t - 3 * self.window:
            self.samples.popleft()

    def slope(self, now: float) -> float | None:
        """°C per minute over the window, or None when there is too little data."""
        pts = [(t, v) for t, v in self.samples if t >= now - self.window]
        if len(pts) < 4 or pts[-1][0] - pts[0][0] < self.min_span:
            return None
        n = len(pts)
        mt = sum(t for t, _ in pts) / n
        mv = sum(v for _, v in pts) / n
        den = sum((t - mt) ** 2 for t, _ in pts)
        if den == 0:
            return None
        return sum((t - mt) * (v - mv) for t, v in pts) / den * 60.0

    def minutes_left(self, now: float, target: float | None) -> float | None:
        if target is None or not self.samples:
            return None
        temp = self.samples[-1][1]
        if temp >= target:
            return 0.0
        s = self.slope(now)
        if s is None or s < self.min_rise:
            return None
        left = (target - temp) / s
        return left if left <= self.max_minutes else None
