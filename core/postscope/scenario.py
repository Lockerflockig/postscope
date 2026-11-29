"""Scenario files: rules, portable settings, packet-sim profile, throttle preset and test scripts
in one JSON file (.postscope.json) for sharing a test setup between machines."""
from __future__ import annotations

import copy
import time
from typing import Any

from .config import DEFAULTS, VERSION
from .i18n import tr
from .netsim.profile import normalize as normalize_netsim
from .rules import normalize_rule

MARKER = "postscope_scenario"
PARTS = ("rules", "settings", "netsim", "throttle", "tests")
THROTTLE_PRESETS = ("off", "offline", "slow3g", "fast3g", "custom")

# Settings that make sense on another machine. Ports, browser path/profile folder and the
# DevTools port are machine specific; capture on/off is a live toggle, not part of a setup.
PORTABLE: dict[str, Any] = {
    "upstream_insecure": True,
    "capture": {k: True for k in DEFAULTS["capture"] if k != "enabled"},
    "browser": {"kind": True, "extra_args": True, "start_url": True},
    "throttle": True,
    "repeat": True,
    "intercept_timeout_s": True,
    "ui": True,
}


def _pick(values: dict, spec: dict) -> dict:
    out: dict = {}
    for k, sub in spec.items():
        if k not in values:
            continue
        if isinstance(sub, dict):
            if isinstance(values[k], dict):
                picked = _pick(values[k], sub)
                if picked:
                    out[k] = picked
        else:
            out[k] = copy.deepcopy(values[k])
    return out


def portable_settings(values: dict) -> dict:
    """Only the portable part of a settings dict (also used to filter imported files)."""
    return _pick(values, PORTABLE)


def _rule_out(r: dict) -> dict:
    return {k: r[k] for k in ("name", "enabled", "methods", "pattern", "phase", "action", "params", "max_hits")}


def build(*, name: str, note: str, parts: list[str], rules: list[dict], settings: dict,
          netsim_profile: dict | None, throttle_preset: str, scripts: list[dict]) -> dict:
    data: dict[str, Any] = {
        MARKER: 1,
        "name": name or "Scenario",
        "note": note or "",
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "app_version": VERSION,
    }
    if "rules" in parts:
        data["rules"] = [_rule_out(r) for r in rules]
    if "settings" in parts:
        data["settings"] = portable_settings(settings)
    if "netsim" in parts and netsim_profile:
        data["netsim"] = netsim_profile
    if "throttle" in parts:
        data["throttle"] = throttle_preset
    if "tests" in parts:
        data["tests"] = [{"name": s["name"], "settings": s["settings"], "steps": s["steps"]} for s in scripts]
    return data


def parse(data: Any) -> dict:
    """Validate a scenario file. Returns the cleaned parts plus problems (never raises for single
    bad entries, only for files that aren't scenarios at all)."""
    if not isinstance(data, dict) or data.get(MARKER) != 1:
        raise ValueError(tr("Not a PostScope scenario file"))
    problems: list[tuple[str, str]] = []  # (part, message)
    out: dict[str, Any] = {"name": str(data.get("name") or ""), "note": str(data.get("note") or ""),
                           "created": str(data.get("created") or ""), "app_version": str(data.get("app_version") or "")}

    if isinstance(data.get("rules"), list):
        rules = []
        for i, r in enumerate(data["rules"]):
            try:
                if not isinstance(r, dict):
                    raise ValueError(tr("not an object"))
                rules.append(normalize_rule(r))
            except (ValueError, TypeError) as e:
                problems.append(("rules", tr("Rule {n} skipped: {err}", n=i + 1, err=e)))
        out["rules"] = rules

    if isinstance(data.get("settings"), dict):
        out["settings"] = portable_settings(data["settings"])

    if isinstance(data.get("netsim"), dict):
        try:
            out["netsim"] = normalize_netsim(data["netsim"])
        except (ValueError, TypeError) as e:
            problems.append(("netsim", tr("Packet simulation profile skipped: {err}", err=e)))

    if "throttle" in data:
        if data["throttle"] in THROTTLE_PRESETS:
            out["throttle"] = data["throttle"]
        else:
            problems.append(("throttle", tr("Unknown profile: {name}", name=data["throttle"])))

    if isinstance(data.get("tests"), list):
        tests = []
        for i, s in enumerate(data["tests"]):
            if isinstance(s, dict) and isinstance(s.get("steps"), list):
                tests.append({"name": str(s.get("name") or f"Test {i + 1}").strip(),
                              "settings": s.get("settings") if isinstance(s.get("settings"), dict) else {},
                              "steps": s["steps"]})
            else:
                problems.append(("tests", tr("Test {n} skipped: no steps", n=i + 1)))
        out["tests"] = tests

    out["problems"] = problems
    return out


def summary(parsed: dict) -> dict:
    """What the import preview shows."""
    s = parsed.get("settings")
    return {
        "name": parsed["name"],
        "note": parsed["note"],
        "created": parsed["created"],
        "app_version": parsed["app_version"],
        "rules": [{"name": r["name"], "action": r["action"], "pattern": r["pattern"], "enabled": r["enabled"],
                   "methods": r["methods"], "max_hits": r["max_hits"]} for r in parsed.get("rules", [])]
        if "rules" in parsed else None,
        "settings": sorted(s.keys()) if s else None,
        "netsim": parsed.get("netsim"),
        "throttle": parsed.get("throttle"),
        "tests": [t["name"] for t in parsed["tests"]] if "tests" in parsed else None,
        "problems": [m for _, m in parsed["problems"]],
    }
