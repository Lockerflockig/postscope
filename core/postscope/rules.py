"""Rule engine: manipulate matching HTTP flows (block, fake response, delay, failures, truncate, intercept).

Rules live in SQLite (table `rules`) and are cached here. The addon runs before the
Capture addon, so captured flows already show the manipulated result, and the names of
the rules that fired are put into flow.metadata["postscope_rules"] for the UI.

Intercept holds the flow inside the hook (see intercept.py) until the UI decides.
"""
from __future__ import annotations

import asyncio
import random
from typing import Any

from mitmproxy import http

from .capture import _match_one
from .config import Config
from .intercept import Interceptor
from .store import Store

ACTIONS = ("intercept", "block", "respond", "delay", "bandwidth", "fail", "drop_response", "truncate")
PHASES = ("request", "response")

DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    # hold request (phase request) or response (phase response) until released/edited in the UI
    "intercept": {},
    # drop the connection, the browser sees a network error
    "block": {},
    # answer without contacting the server
    "respond": {"status": 200, "headers": "Content-Type: application/json", "body": "{}"},
    # wait before forwarding the request (phase request) or the response (phase response)
    "delay": {"ms": 1000, "jitter_ms": 0},
    # simulate a slow line: hold the body for size / rate (upload = phase request, download = response).
    # Delivered in one piece at the end (no progressive loading; for that use Chromium throttling)
    "bandwidth": {"kbs": 50},
    # fail a percentage of requests: drop the connection or answer with a status code
    "fail": {"percent": 50, "mode": "kill", "status": 503},
    # the server gets and processes the request, its response never reaches the browser:
    # "kill" = connection error right away, "hang" = no answer until hang_s, then disconnect
    "drop_response": {"percent": 100, "mode": "kill", "hang_s": 120},
    # cut the response body after N bytes or to N percent
    "truncate": {"mode": "percent", "value": 50},
}
# Phase is fixed for most actions
FIXED_PHASE = {"block": "request", "respond": "request", "fail": "request", "drop_response": "response", "truncate": "response"}


def normalize_rule(data: dict) -> dict:
    """Validate and complete a rule coming from the API. Raises ValueError."""
    action = data.get("action")
    if action not in ACTIONS:
        raise ValueError(f"Unbekannte Aktion: {action}")
    phase = FIXED_PHASE.get(action) or data.get("phase") or "request"
    if phase not in PHASES:
        raise ValueError(f"Unbekannte Phase: {phase}")
    params = {**DEFAULT_PARAMS[action], **(data.get("params") or {})}
    methods = [str(m).upper() for m in (data.get("methods") or []) if str(m).strip()]
    return {
        "name": (data.get("name") or "").strip() or action,
        "enabled": bool(data.get("enabled", True)),
        "methods": methods,
        "pattern": (data.get("pattern") or "").strip(),
        "phase": phase,
        "action": action,
        "params": params,
    }


def rule_matches(rule: dict, method: str, url: str, host_path: str) -> bool:
    if not rule["enabled"]:
        return False
    if rule["methods"] and method.upper() not in rule["methods"]:
        return False
    return not rule["pattern"] or _match_one(rule["pattern"], url, host_path)


def _parse_headers(text: str) -> list[tuple[bytes, bytes]]:
    out = []
    for line in (text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip():
                out.append((k.strip().encode(), v.strip().encode()))
    return out


def _mark(flow: http.HTTPFlow, rule: dict, detail: str = "") -> None:
    applied = flow.metadata.setdefault("postscope_rules", [])
    applied.append(rule["name"] + (f" ({detail})" if detail else ""))


def _transfer_delay(size: int, kbs: float) -> float:
    """Seconds a body of `size` bytes takes at `kbs` KB/s."""
    return size / (kbs * 1024) if kbs > 0 else 0.0


_DECISION_TEXT = {"resume": "freigegeben", "edited": "bearbeitet", "drop": "verworfen", "timeout": "Timeout, unverändert"}


class Rules:
    def __init__(self, store: Store, config: Config, interceptor: Interceptor):
        self.store = store
        self.config = config
        self.interceptor = interceptor
        self.rules: list[dict] = []
        self.reload()

    def reload(self) -> None:
        self.rules = self.store.list_rules()

    def _matching(self, flow: http.HTTPFlow, phase: str) -> list[dict]:
        req = flow.request
        if req.host in ("127.0.0.1", "localhost") and req.port == self.config["api_port"]:
            return []
        host_path = f"{req.pretty_host}{req.path.split('?', 1)[0]}"
        url = req.pretty_url
        return [r for r in self.rules if r["phase"] == phase and rule_matches(r, req.method, url, host_path)]

    async def _intercept(self, flow: http.HTTPFlow, phase: str, rule: dict) -> bool:
        """Hold the flow; returns True if it was dropped."""
        timeout = float(self.config["intercept_timeout_s"] or 0)
        decision = await self.interceptor.hold(flow, phase, rule["name"], timeout)
        _mark(flow, rule, "angehalten, " + _DECISION_TEXT.get(decision, decision))
        return decision == "drop"

    async def request(self, flow: http.HTTPFlow) -> None:
        for rule in self._matching(flow, "request"):
            p = rule["params"]
            a = rule["action"]
            if a == "intercept":
                if await self._intercept(flow, "request", rule):
                    return
            elif a == "bandwidth":
                size = len(flow.request.raw_content or b"")
                s = _transfer_delay(size, float(p.get("kbs", 0)))
                _mark(flow, rule, f"Upload {size} B @ {p.get('kbs')} KB/s = +{s * 1000:.0f} ms")
                await asyncio.sleep(s)
            elif a == "delay":
                ms = max(0, float(p.get("ms", 0)) + random.uniform(0, max(0, float(p.get("jitter_ms", 0)))))
                _mark(flow, rule, f"+{ms:.0f} ms")
                await asyncio.sleep(ms / 1000)
            elif a == "block":
                _mark(flow, rule, "Verbindung getrennt")
                flow.kill()
                return
            elif a == "respond":
                status = int(p.get("status", 200))
                flow.response = http.Response.make(status, str(p.get("body", "")).encode(), _parse_headers(p.get("headers", "")))
                _mark(flow, rule, f"Antwort {status}")
                return
            elif a == "fail":
                if random.uniform(0, 100) < float(p.get("percent", 0)):
                    if p.get("mode") == "status":
                        status = int(p.get("status", 503))
                        flow.response = http.Response.make(status, b"", [(b"Content-Type", b"text/plain")])
                        _mark(flow, rule, f"Fehler {status}")
                    else:
                        _mark(flow, rule, "Verbindung getrennt")
                        flow.kill()
                    return

    async def response(self, flow: http.HTTPFlow) -> None:
        if flow.response is None:
            return
        for rule in self._matching(flow, "response"):
            p = rule["params"]
            a = rule["action"]
            if a == "intercept":
                if await self._intercept(flow, "response", rule):
                    return
            elif a == "bandwidth":
                size = len(flow.response.raw_content or b"")
                s = _transfer_delay(size, float(p.get("kbs", 0)))
                _mark(flow, rule, f"Download {size} B @ {p.get('kbs')} KB/s = +{s * 1000:.0f} ms")
                await asyncio.sleep(s)
            elif a == "delay":
                ms = max(0, float(p.get("ms", 0)) + random.uniform(0, max(0, float(p.get("jitter_ms", 0)))))
                _mark(flow, rule, f"+{ms:.0f} ms")
                await asyncio.sleep(ms / 1000)
            elif a == "drop_response":
                if random.uniform(0, 100) >= float(p.get("percent", 100)):
                    continue
                if p.get("mode") == "hang":
                    hang = max(0.0, float(p.get("hang_s", 120)))
                    _mark(flow, rule, f"Antwort zurückgehalten, nach {hang:.0f} s getrennt")
                    await asyncio.sleep(hang)
                else:
                    _mark(flow, rule, "Antwort verworfen, Verbindung getrennt")
                flow.kill()
                return
            elif a == "truncate":
                content = flow.response.get_content(strict=False) or b""
                value = float(p.get("value", 0))
                n = int(len(content) * value / 100) if p.get("mode") == "percent" else int(value)
                n = max(0, min(n, len(content)))
                if n < len(content):
                    # store decoded, cut body; mitmproxy fixes Content-Length / drops Content-Encoding
                    flow.response.headers.pop("content-encoding", None)
                    flow.response.content = content[:n]
                    _mark(flow, rule, f"{n} von {len(content)} B")

