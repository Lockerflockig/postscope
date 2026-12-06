"""Packet-level network simulation profiles (Linux tc netem)."""
from __future__ import annotations

import fnmatch
import math
import random
import re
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
    "rate_kbit": 0,  # download bandwidth (server -> PostScope), 0 = unlimited
    "rate_up_kbit": 0,  # upload bandwidth; missing in older profiles = same as rate_kbit
    # jitter without reordering (packets keep their order, like on a real link); off = netem's
    # independent per-packet delays, which reorder heavily. Only matters without a rate limit.
    "keep_order": True,
    "slot_ms": 0,  # packets leave in bursts every slot_ms/2..slot_ms (Wi-Fi/LTE aggregation); 0 = off
    "buffer_ms": 1000,  # queue size as time at the current rate (bufferbloat); 0 = practically unlimited
    # bandwidth and latency drift: random walk within +-vary_pct %, new values every vary_every_s
    "vary_pct": 0,
    "vary_every_s": 1.0,
    # recorded network trace, replayed in a loop: {"step_ms": 100, "points": [[down_kbit, up_kbit,
    # rtt_ms, loss_pct], ...]}; -1 in a point = keep the profile value. None = off
    "trace": None,
    "outage_every_min_s": 0,  # outages (100 % loss): pause between them, random in [min, max]; 0 = off
    "outage_every_max_s": 0,
    "outage_min_s": 0,  # duration of one outage, random in [min, max]
    "outage_max_s": 0,
    # outage durations with a long tail (bounded Pareto: mostly short, now and then close to the
    # maximum) instead of evenly distributed
    "outage_longtail": False,
    # radio wake-up (mobile RRC promotion): after wake_idle_s without packets the first packets in
    # either direction wait wake_ms extra; 0 = off
    "wake_idle_s": 0.0,
    "wake_ms": 0,
    # single hosts with their own values (Linux, nft-cgroup mode): [{"pattern": "api.example.com",
    # "latency_ms", "jitter_ms", "loss_pct", "rate_kbit", "rate_up_kbit"}], at most MAX_HOSTS.
    # Traffic to these hosts gets these values instead of the ones above (the rest still applies)
    "hosts": [],
    # DNS faults (Linux, nft-cgroup / xt-cgroup): the DNS queries of the core and the test browser go
    # through a small resolver in the root helper, see DNS_DEFAULT. None = off
    "dns": None,
}

# delay_ms (+ up to jitter_ms) before a matching name is resolved; fail_pct of the matching queries
# fail: "nxdomain" (name does not exist), "servfail" (resolver error) or "timeout" (no answer at all);
# ttl_s > 0 caps the TTL of the answers (the browser asks again sooner); hosts: name patterns
# (fnmatch, e.g. "api.example.com", "*.cdn.net"), empty = every name
DNS_DEFAULT: dict[str, Any] = {"delay_ms": 0, "jitter_ms": 0, "fail_pct": 0.0, "fail_mode": "nxdomain",
                               "ttl_s": 0, "hosts": []}
DNS_FAIL_MODES = ("nxdomain", "servfail", "timeout")
DNS_MAX_PATTERNS = 20
_DNS_LIMITS = {"delay_ms": (0, 60_000), "jitter_ms": (0, 60_000), "fail_pct": (0, 100), "ttl_s": (0, 86_400)}

PRESETS: dict[str, dict[str, Any]] = {
    "light": {"latency_ms": 60, "jitter_ms": 20, "loss_pct": 0.5},
    "mobile_weak": {"latency_ms": 150, "jitter_ms": 80, "loss_pct": 2, "rate_kbit": 1500, "rate_up_kbit": 500,
                    "vary_pct": 30, "outage_every_min_s": 30, "outage_every_max_s": 90, "outage_min_s": 1, "outage_max_s": 4,
                    "outage_longtail": True, "wake_idle_s": 10, "wake_ms": 800},
    "train": {"latency_ms": 300, "jitter_ms": 200, "loss_pct": 5, "burst": True, "burst_len": 4, "rate_kbit": 800,
              "rate_up_kbit": 300, "vary_pct": 50, "outage_every_min_s": 20, "outage_every_max_s": 40, "outage_min_s": 3, "outage_max_s": 30,
              "outage_longtail": True, "wake_idle_s": 10, "wake_ms": 1200},
    "wifi_busy": {"latency_ms": 40, "jitter_ms": 60, "loss_pct": 1, "dup_pct": 0.5, "reorder_pct": 2, "slot_ms": 8},
}

# Network presets of the top bar in packet mode (see throttle.py for the Chromium values).
# Chromium's per-request latencies are scaled for whole requests; on packet level the round-trip
# times of the WebPageTest/Lighthouse profiles are used (Lighthouse factor 3.75).
THROTTLE_PROFILES: dict[str, dict[str, Any]] = {
    "offline": {"loss_pct": 100},
    "slow3g": {"latency_ms": 400, "rate_kbit": 400, "rate_up_kbit": 400, "wake_idle_s": 10, "wake_ms": 2000},
    "fast3g": {"latency_ms": 150, "rate_kbit": 1440, "rate_up_kbit": 675, "wake_idle_s": 10, "wake_ms": 1000},
}


def throttle_profile(preset: str, custom: dict) -> dict:
    """netem profile for a network preset; "custom" uses the custom throttle settings
    (latency as round trip, KB/s -> kbit/s per direction)."""
    if preset == "custom":
        try:
            down = float(custom.get("down_kbs") or 0)
            up = float(custom.get("up_kbs") or 0)
            latency = float(custom.get("latency_ms") or 0)
        except (TypeError, ValueError):
            down, up, latency = 0.0, 0.0, 0.0
        return normalize({"latency_ms": latency, "rate_kbit": down * 8, "rate_up_kbit": up * 8})
    return normalize(THROTTLE_PROFILES[preset])


_LIMITS = {
    "latency_ms": (0, 60_000), "jitter_ms": (0, 60_000), "loss_pct": (0, 100), "burst_len": (1, 1000),
    "dup_pct": (0, 100), "reorder_pct": (0, 100), "rate_kbit": (0, 10_000_000), "rate_up_kbit": (0, 10_000_000),
    "slot_ms": (0, 1000), "buffer_ms": (0, 60_000), "vary_pct": (0, 90), "vary_every_s": (0.1, 600),
    "outage_every_min_s": (0, 86_400), "outage_every_max_s": (0, 86_400), "outage_min_s": (0, 3_600), "outage_max_s": (0, 3_600),
    "wake_idle_s": (0, 3_600), "wake_ms": (0, 10_000),
}


def normalize(p: dict | None) -> dict:
    """Complete and clamp a profile (values end up in root-run commands, so only numbers/bools pass)."""
    out = dict(DEFAULT)
    p = p or {}
    if "rate_up_kbit" not in p and "rate_kbit" in p:
        p = {**p, "rate_up_kbit": p["rate_kbit"]}  # profiles from before separate rates
    for k, v in p.items():
        if k not in DEFAULT:
            continue
        if k == "trace":
            out[k] = normalize_trace(v)
            continue
        if k == "hosts":
            out[k] = normalize_hosts(v)
            continue
        if k == "dns":
            out[k] = normalize_dns(v)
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


MAX_HOSTS = 4
HOST_KEYS = ("latency_ms", "jitter_ms", "loss_pct", "rate_kbit", "rate_up_kbit")
_HOST_PATTERN = re.compile(r"^[a-z0-9*?.:\[\]-]{1,253}$")


def normalize_hosts(v: Any) -> list[dict]:
    """Host entries (values end up in root-run commands: numbers only, patterns only matched in the core)."""
    out: list[dict] = []
    if not isinstance(v, list):
        return out
    for h in v:
        if not isinstance(h, dict):
            continue
        pattern = str(h.get("pattern") or "").strip().lower()
        if not _HOST_PATTERN.match(pattern):
            continue
        entry: dict[str, Any] = {"pattern": pattern}
        for k in HOST_KEYS:
            try:
                f = float(h.get(k) or 0)
            except (TypeError, ValueError):
                f = 0.0
            lo, hi = _LIMITS[k]
            f = min(max(f if f == f else 0.0, lo), hi)
            entry[k] = int(f) if isinstance(DEFAULT[k], int) else round(f, 3)
        out.append(entry)
        if len(out) >= MAX_HOSTS:
            break
    return out


def normalize_dns(v: Any) -> dict | None:
    """DNS fault settings; None when nothing would change (no resolver, no redirect)."""
    if not isinstance(v, dict):
        return None
    out = dict(DNS_DEFAULT)
    for k, (lo, hi) in _DNS_LIMITS.items():
        try:
            f = float(v.get(k) or 0)
        except (TypeError, ValueError):
            f = 0.0
        f = min(max(f if f == f else 0.0, lo), hi)
        out[k] = int(f) if isinstance(DNS_DEFAULT[k], int) else round(f, 3)
    out["fail_mode"] = v.get("fail_mode") if v.get("fail_mode") in DNS_FAIL_MODES else "nxdomain"
    raw = v.get("hosts") or []
    if isinstance(raw, str):
        raw = raw.replace(",", "\n").splitlines()
    pats = []
    for x in raw if isinstance(raw, list) else []:
        x = str(x).strip().lower().rstrip(".")
        if _HOST_PATTERN.match(x) and x not in pats:
            pats.append(x)
    out["hosts"] = pats[:DNS_MAX_PATTERNS]
    return out if (out["delay_ms"] or out["jitter_ms"] or out["fail_pct"] or out["ttl_s"]) else None


def dns_match(cfg: dict, name: str) -> bool:
    name = (name or "").lower().rstrip(".")
    return not cfg.get("hosts") or any(fnmatch.fnmatchcase(name, pat) for pat in cfg["hosts"])


def host_slot(p: dict, hostname: str) -> int | None:
    """Index of the first host entry whose pattern matches the host name (or IP), None = none."""
    name = (hostname or "").lower().rstrip(".")
    for i, h in enumerate(p.get("hosts") or []):
        if fnmatch.fnmatchcase(name, h["pattern"]):
            return i
    return None


def host_profile(p: dict, h: dict | None) -> dict:
    """Profile for a host band: the host's values over the (current) general ones. The radio
    wake-up extra applies to every band."""
    if not h:
        return p
    out = {**p, **{k: h[k] for k in HOST_KEYS}}
    out["latency_ms"] += 2 * int(p.get("wake_extra_ms") or 0)
    return out


def has_outages(p: dict) -> bool:
    return p["outage_every_min_s"] > 0 and p["outage_max_s"] > 0


PARETO_ALPHA = 1.2  # tail of the long-tailed outage durations (smaller = heavier)


def outage_duration(p: dict, rnd: random.Random | None = None) -> float:
    """Seconds one outage lasts: uniform in [min, max], or bounded Pareto (outage_longtail)."""
    rnd = rnd or random
    lo, hi = p["outage_min_s"], p["outage_max_s"]
    if not p.get("outage_longtail") or hi <= lo:
        return rnd.uniform(lo, hi)
    lo = max(lo, 0.2)  # Pareto needs a positive minimum
    if hi <= lo:
        return hi
    # inverse CDF of the Pareto distribution truncated to [lo, hi]
    u = rnd.random()
    a = PARETO_ALPHA
    ratio = (lo / hi) ** a
    return lo / (1 - u * (1 - ratio)) ** (1 / a)


class Radio:
    """Mobile radio wake-up (RRC promotion), driven by the packet counters of the netem qdiscs.

    After wake_idle_s without packets the radio "sleeps": the qdiscs get wake_ms extra latency in
    both directions, so the first packets after the pause (a request, a server push) wait for the
    wake-up. Once packets flow again the extra stays for wake_ms more (the promotion), then the
    normal values apply. Packets already queued keep their delay (netem stamps them on enqueue)."""

    def __init__(self, profile: dict, now: float):
        self.idle_s = float(profile.get("wake_idle_s") or 0)
        self.ms = int(profile.get("wake_ms") or 0)
        self.last_packets: int | None = None
        self.last_traffic = now
        self.asleep = False
        self.waking_until: float | None = None

    @property
    def enabled(self) -> bool:
        return self.idle_s > 0 and self.ms > 0

    @property
    def extra_ms(self) -> int:
        return self.ms if self.asleep or self.waking_until is not None else 0

    def update(self, now: float, packets: int | None) -> bool:
        """Feed the current packet count; True = extra_ms changed (re-apply the qdiscs)."""
        if not self.enabled:
            return False
        before = self.extra_ms
        if packets is not None and packets != self.last_packets:
            if self.last_packets is not None:
                self.last_traffic = now
                if self.asleep:
                    self.asleep = False
                    self.waking_until = now + self.ms / 1000
            self.last_packets = packets
        if self.waking_until is not None and now >= self.waking_until:
            self.waking_until = None
        if not self.asleep and self.waking_until is None and now - self.last_traffic >= self.idle_s:
            self.asleep = True
        return self.extra_ms != before

    def apply_to(self, p: dict) -> dict:
        """Profile with the wake-up latency added (profile latency is round trip: +2x = +ms per direction)."""
        if not self.extra_ms:
            return p
        return {**p, "latency_ms": p["latency_ms"] + 2 * self.extra_ms, "wake_extra_ms": self.extra_ms}


MAX_TRACE_POINTS = 36_000  # 1 hour at 100 ms
_TRACE_LIMITS = ((0, 10_000_000), (0, 10_000_000), (0, 60_000), (0, 100))


def normalize_trace(t: Any) -> dict | None:
    """Clamp a trace (values end up in root-run commands): numbers only, -1 = keep the profile value."""
    if not isinstance(t, dict) or not isinstance(t.get("points"), list):
        return None
    try:
        step = float(t.get("step_ms") or 100)
    except (TypeError, ValueError):
        step = 100.0
    step = min(max(step if step == step else 100.0, 50.0), 10_000.0)
    points = []
    for row in t["points"][:MAX_TRACE_POINTS]:
        if not isinstance(row, (list, tuple)):
            continue
        vals = []
        for i, (lo, hi) in enumerate(_TRACE_LIMITS):
            try:
                f = float(row[i]) if i < len(row) and row[i] is not None else -1.0
            except (TypeError, ValueError):
                f = -1.0
            vals.append(-1.0 if f != f or f < 0 else round(min(max(f, lo), hi), 3))
        points.append(vals)
    return {"step_ms": step, "points": points} if points else None


class Dynamics:
    """Values that change over time (trace replay, random drift), computed by the root helper."""

    def __init__(self, profile: dict, now: float):
        self.base = profile
        self.start = now
        self.factors = {"rate_kbit": 1.0, "rate_up_kbit": 1.0, "latency_ms": 1.0}
        self.next_vary = now

    @property
    def active(self) -> bool:
        return bool(self.base.get("trace")) or self.base["vary_pct"] > 0

    def interval(self) -> float:
        trace = self.base.get("trace")
        steps = [trace["step_ms"] / 1000] if trace else []
        if self.base["vary_pct"] > 0:
            steps.append(self.base["vary_every_s"])
        return min(steps) if steps else 1.0

    def current(self, now: float) -> dict:
        p = dict(self.base)
        trace = p.get("trace")
        if trace:
            i = int((now - self.start) * 1000 / trace["step_ms"]) % len(trace["points"])
            for key, v in zip(("rate_kbit", "rate_up_kbit", "latency_ms", "loss_pct"), trace["points"][i]):
                if v >= 0:
                    p[key] = v
        v = p["vary_pct"] / 100
        if v > 0:
            if now >= self.next_vary:
                self.next_vary = now + p["vary_every_s"]
                for k in self.factors:
                    # random walk inside [1-v, 1+v]: changes are gradual, like a moving receiver
                    self.factors[k] = min(1 + v, max(1 - v, self.factors[k] + random.uniform(-v, v) / 2))
            for k, f in self.factors.items():
                if p[k] > 0:
                    p[k] = round(p[k] * f, 3)
        p["latency_ms"] = int(round(p["latency_ms"]))
        p["rate_kbit"] = int(math.ceil(p["rate_kbit"])) if p["rate_kbit"] > 0 else 0
        p["rate_up_kbit"] = int(math.ceil(p["rate_up_kbit"])) if p["rate_up_kbit"] > 0 else 0
        return p
