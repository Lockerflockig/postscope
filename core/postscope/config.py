"""Settings handling. Stored as config.json in the data directory."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

APP_NAME = "PostScope"
VERSION = "0.2.4"

DEFAULTS: dict[str, Any] = {
    "config_version": 2,  # 2: packet-level presets are the Linux default
    "proxy_port": 8080,
    "api_port": 8081,
    # Accept invalid/self-signed certificates of upstream servers (local test servers)
    "upstream_insecure": False,
    # Forward everything through another proxy (corporate proxy): "http://host:port", empty = direct
    "upstream_proxy": "",
    # Credentials for that proxy, "user:password" (sent as Proxy-Authorization: Basic)
    "upstream_auth": "",
    # Proxy also reachable from devices in the local network (phones, other PCs); API stays local
    "lan_access": False,
    "capture": {
        "enabled": True,
        # Empty list = all methods
        "methods": ["POST"],
        # Patterns: glob on "host/path" or full URL, or "re:<regex>". Empty = everything.
        "include": [],
        "exclude": [],
        "store_responses": True,
        # WebSocket messages (include/exclude apply to the socket URL, methods don't)
        "websocket": True,
        "ws_directions": "both",  # both | client | server
        "ws_skip_ping": True,
        # GraphQL: one endpoint per operation ("POST host/graphql · mutation CreateOrder")
        "graphql": True,
        "max_body_bytes": 20 * 1024 * 1024,
    },
    "browser": {
        "kind": "chromium",  # chromium | firefox
        "path": "",  # empty = auto detect
        "profile_dir": "",  # empty = <data_dir>/profiles/<kind>
        "extra_args": "",
        "start_url": "about:blank",
        # Chromium: DevTools port for network throttling (127.0.0.1 only). 0 = off
        "cdp_port": 9333,
        # proxy: through mitmproxy (rules, every browser); direct: Chromium without proxy, recorded
        # via DevTools, realistic connection behaviour (QUIC, DNS, pooling), no rules
        "mode": "proxy",
    },
    # Network presets in the top bar. "Custom" values: 0 = unlimited.
    # packet_level (Linux): the presets become packet simulation profiles (tc netem) instead of
    # Chromium throttling via CDP. Works with every browser; asks for the root password once.
    # Default on Linux; without the tools or when the password prompt is cancelled the presets fall
    # back to the Chromium throttling.
    "throttle": {"latency_ms": 300, "down_kbs": 100, "up_kbs": 50, "packet_level": sys.platform.startswith("linux")},
    # Pass bodies through while they arrive instead of buffering them (mitmproxy buffers by default):
    # the browser loads progressively, server-sent events arrive live, uploads reach the server
    # piece by piece. Flows matched by a rule of that phase stay buffered (rules need the whole body).
    # *_min_kb: only bodies above this size (or of unknown length); 0 = all. Small uploads stay
    # buffered: they go out in one piece anyway, and the capture keeps their body even if the
    # server can't be reached (a streamed body is only stored once it went through completely)
    "streaming": {"responses": True, "responses_min_kb": 0, "requests": True, "requests_min_kb": 64},
    # Repeated requests: same endpoint + same body/query as the previous request
    "repeat": {
        "highlight": True,
        # Values that look like timestamps don't count as a difference
        "ignore_timestamps": True,
        # Keys (any depth, body and query, case-insensitive) that don't count as a difference
        "ignore_keys": ["t", "ts", "_", "timestamp", "nonce", "requestid", "request_id"],
    },
    # Phase 2: how long intercepted flows are held before auto release (0 = never)
    "intercept_timeout_s": 60,
    "ui": {
        "mask_headers": True,
        "mask_list": [
            "authorization",
            "proxy-authorization",
            "cookie",
            "set-cookie",
            "x-api-key",
        ],
        "tree_expand_depth": 3,
        # UI + core messages: "en" (default) or "de"
        "language": "en",
        # date/time display (UI and reports): "local", "UTC" or an IANA zone like "Europe/Berlin"
        "time_zone": "local",
        "date_format": "iso",  # iso (2026-11-30 14:03:22) | eu (30.11.2026) | us (11/30/2026 02:03:22 PM)
        "show_ms": True,
    },
}


def default_data_dir() -> Path:
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "de.postscope.app"


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = v
    return out


class Config:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.path = data_dir / "config.json"
        self.values: dict[str, Any] = copy.deepcopy(DEFAULTS)
        # top-level values set for this run only (command line), with the value to save instead
        self._temporary: dict[str, tuple[Any, Any]] = {}
        self.load()

    def load(self) -> None:
        if self.path.exists():
            try:
                stored = json.loads(self.path.read_text(encoding="utf-8"))
                self.values = _merge(DEFAULTS, stored)
                if int(stored.get("config_version") or 1) < 2 and sys.platform.startswith("linux"):
                    # packet level became the Linux default in 0.2.4; until then it was saved as off
                    self.values["throttle"]["packet_level"] = True
            except (OSError, ValueError):
                # Broken config: keep defaults, don't crash the app
                self.values = copy.deepcopy(DEFAULTS)

    def set_temporary(self, key: str, value: Any) -> None:
        """Use `value` for this run without writing it to config.json (e.g. --api-port: the
        desktop app reads api_port from that file). Changing it in the settings makes it permanent."""
        self._temporary[key] = (value, self.values[key])
        self.values[key] = value

    def save(self) -> None:
        data = dict(self.values)
        for key, (temp, stored) in self._temporary.items():
            if data[key] == temp:
                data[key] = stored
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def update(self, new_values: dict) -> dict:
        self.values = _merge(self.values, new_values)
        self.save()
        return self.values

    def __getitem__(self, key: str) -> Any:
        return self.values[key]
