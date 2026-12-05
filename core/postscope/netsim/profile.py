"""Packet-level network simulation profiles (Linux tc netem)."""
from __future__ import annotations

from typing import Any

# Values are for the whole round trip; the Linux backend splits latency/jitter over both directions.
DEFAULT: dict[str, Any] = {
    "latency_ms": 0,  # added round-trip time
    "jitter_ms": 0,  # +- variation of the round-trip time
    "loss_pct": 0.0,  # packet loss per direction
    "burst": False,  # losses come in bursts (Gilbert-Elliott model) instead of independently
    "burst_len": 3.0,  # average packets lost in a row (with burst)
    "dup_pct": 0.0,  # duplicated packets
    "reorder_pct": 0.0,  # packets sent out of order (needs latency > 0)
    "rate_kbit": 0,  # bandwidth per direction, 0 = unlimited
    "outage_every_min_s": 0,  # outages (100 % loss): pause between them, random in [min, max]; 0 = off
    "outage_every_max_s": 0,
    "outage_min_s": 0,  # duration of one outage, random in [min, max]
    "outage_max_s": 0,
}

PRESETS: dict[str, dict[str, Any]] = {
    "light": {"latency_ms": 60, "jitter_ms": 20, "loss_pct": 0.5},
    "mobile_weak": {"latency_ms": 150, "jitter_ms": 80, "loss_pct": 2, "rate_kbit": 1500,
                    "outage_every_min_s": 30, "outage_every_max_s": 90, "outage_min_s": 1, "outage_max_s": 4},
    "train": {"latency_ms": 300, "jitter_ms": 200, "loss_pct": 5, "burst": True, "burst_len": 4, "rate_kbit": 800,
              "outage_every_min_s": 20, "outage_every_max_s": 40, "outage_min_s": 3, "outage_max_s": 10},
    "wifi_busy": {"latency_ms": 40, "jitter_ms": 60, "loss_pct": 1, "dup_pct": 0.5, "reorder_pct": 2},
}

# Network presets of the top bar in packet mode (see throttle.py for the Chromium values).
# Chromium's per-request latencies are scaled for whole requests; on packet level the round-trip
# times of the WebPageTest/Lighthouse profiles are used (Lighthouse factor 3.75).
THROTTLE_PROFILES: dict[str, dict[str, Any]] = {
    "offline": {"loss_pct": 100},
    "slow3g": {"latency_ms": 400, "rate_kbit": 400},
    "fast3g": {"latency_ms": 150, "rate_kbit": 1440},
}


def throttle_profile(preset: str, custom: dict) -> dict:
    """netem profile for a network preset; "custom" uses the custom throttle settings
    (latency as round trip, download rate for both directions: netem has one rate per profile)."""
    if preset == "custom":
        try:
            kbs = float(custom.get("down_kbs") or 0)
            latency = float(custom.get("latency_ms") or 0)
        except (TypeError, ValueError):
            kbs, latency = 0.0, 0.0
        return normalize({"latency_ms": latency, "rate_kbit": kbs * 8})
    return normalize(THROTTLE_PROFILES[preset])


_LIMITS = {
    "latency_ms": (0, 60_000), "jitter_ms": (0, 60_000), "loss_pct": (0, 100), "burst_len": (1, 1000),
    "dup_pct": (0, 100), "reorder_pct": (0, 100), "rate_kbit": (0, 10_000_000),
    "outage_every_min_s": (0, 86_400), "outage_every_max_s": (0, 86_400), "outage_min_s": (0, 3_600), "outage_max_s": (0, 3_600),
}


def normalize(p: dict | None) -> dict:
    """Complete and clamp a profile (values end up in root-run commands, so only numbers/bools pass)."""
    out = dict(DEFAULT)
    for k, v in (p or {}).items():
        if k not in DEFAULT:
            continue
        if isinstance(DEFAULT[k], bool):
            out[k] = bool(v)
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f != f:  # NaN
            continue
        lo, hi = _LIMITS[k]
        f = min(max(f, lo), hi)
        out[k] = int(f) if isinstance(DEFAULT[k], int) else round(f, 3)
    if out["outage_every_max_s"] < out["outage_every_min_s"]:
        out["outage_every_max_s"] = out["outage_every_min_s"]
    if out["outage_max_s"] < out["outage_min_s"]:
        out["outage_max_s"] = out["outage_min_s"]
    return out


def has_outages(p: dict) -> bool:
    return p["outage_every_min_s"] > 0 and p["outage_max_s"] > 0
