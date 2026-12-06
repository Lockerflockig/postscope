"""Rule engine: manipulate matching HTTP flows (block, fake response, delay, failures, truncate, intercept).

Rules live in SQLite (table `rules`) and are cached here. The addon runs before the
Capture addon, so captured flows already show the manipulated result, and the names of
the rules that fired are put into flow.metadata["postscope_rules"] for the UI.

Intercept holds the flow inside the hook (see intercept.py) until the UI decides.

Browser retries: after a cut connection Chromium may silently send a request (also a POST)
again, sometimes several times, on a new connection (seen when the request went over a reused
connection), and the app then sees success. Such a retry is marked on the flow;
the rule's "retry" param decides whether it may go through ("allow", what a reset in a real
network does) or is cut as well, so the error reaches the app ("error").

Bodies are streamed (passed through while they arrive, see requestheaders/responseheaders)
unless a rule of that phase matches: rules need the whole body.

Direct mode (no proxy, see direct.py): requests paused through DevTools (Fetch domain) are wrapped
in a DirectFlow and go through the same rule code (direct_request / direct_response); the
result is turned into continue / fail / fulfill. What needs a connection the proxy owns (open
WebSockets, keep-alive connections, half a response body) is approximated there.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
import time
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from mitmproxy import http

from .capture import match_pattern, is_own_api
from .lan import is_local_client
from .config import Config
from .intercept import Interceptor
from .store import Store
from .i18n import tr
from .partial import send_partial

log = logging.getLogger("postscope")

ACTIONS = ("intercept", "block", "respond", "delay", "bandwidth", "fail", "drop_response", "truncate",
           "headers", "replace", "redirect", "cut_upload", "network_switch")
PHASES = ("request", "response")

DEFAULT_PARAMS: dict[str, dict[str, Any]] = {
    # hold request (phase request) or response (phase response) until released/edited in the UI
    "intercept": {},
    # drop the connection, the browser sees a network error
    "block": {"retry": "allow"},
    # answer without contacting the server
    "respond": {"status": 200, "headers": "Content-Type: application/json", "body": "{}"},
    # wait before forwarding the request (phase request) or the response (phase response)
    "delay": {"ms": 1000, "jitter_ms": 0},
    # simulate a slow line: hold the body for size / rate (upload = phase request, download = response).
    # Delivered in one piece at the end (no progressive loading; for that use Chromium throttling)
    "bandwidth": {"kbs": 50},
    # fail a percentage of requests: drop the connection or answer with a status code
    # burst_len > 1: failures come in phases (Gilbert-Elliott, like losses on a bad link): on average
    # `percent` of the requests fail, about burst_len of them in a row; 0/1 = each request on its own
    "fail": {"percent": 50, "mode": "kill", "status": 503, "retry": "allow", "burst_len": 0},
    # the server gets and processes the request, its response never reaches the browser:
    # "kill" = connection error right away, "hang" = no answer until hang_s, then disconnect
    # outage_s > 0: at the same moment the "network" fails for that long (see OUTAGE_DEFAULTS)
    # retry (also block, fail, cut_upload): "allow" = the browser's silent retry goes through,
    # "error" = it is cut as well and the app sees the error
    "drop_response": {"percent": 100, "mode": "kill", "hang_s": 120, "outage_s": 0, "retry": "error", "burst_len": 0,
                      "outage_mode": "silent", "outage_scope": "host"},
    # cut the response body after N bytes or to N percent. abort: announce the full length, send the
    # first part and cut the connection (download aborted, the browser sees a network error);
    # otherwise a complete, shorter response (Content-Length fixed). Rules saved before: no abort
    "truncate": {"mode": "percent", "value": 50, "abort": True},
    # rewrite headers: one per line, "Name: value" sets (replaces), "-Name" removes
    "headers": {"lines": ""},
    # find/replace text or regex in the body (request or response) or in the URL (request)
    "replace": {"find": "", "replace": "", "regex": False, "target": "body"},
    # send the request to another server: scheme://host[:port][/path prefix]; path + query stay
    "redirect": {"target": "", "keep_host": False},
    # dead zone in the middle of the upload: the server gets the headers and only part of the body
    # (mode percent|bytes, value), then both sides hang for hang_s and are cut; outage_s like drop_response
    "cut_upload": {"mode": "percent", "value": 50, "hang_s": 15, "outage_s": 15, "retry": "error",
                   "outage_mode": "silent", "outage_scope": "host"},
    # network switch (Wi-Fi -> mobile): the response is lost, every open connection through the proxy
    # (keep-alive, WebSockets, all hosts) is cut, the network is gone for offline_s (browser_offline:
    # the test browser also goes offline via CDP), afterwards optionally another latency
    # (after_latency_ms, -1 = unchanged; packet simulation profile or Chromium throttling)
    "network_switch": {"offline_s": 2, "browser_offline": True, "after_latency_ms": -1},
}
# Simulated outage of drop_response / cut_upload:
#   outage_mode "silent" = dead zone: new requests, responses and WebSocket messages hang until the
#                outage is over (then they go on, like TCP after a short dead zone); navigator.onLine stays true
#   outage_mode "reset"  = connection errors: new requests fail at once, open WebSockets are cut
#   outage_mode "offline" = flight mode: like reset, and the test browser goes offline via CDP for the
#                duration (navigator.onLine false, offline/online events; Chromium started by PostScope)
#   outage_scope "host" = only the rule's host, "all" = every host (CDN, auth, analytics fail too)
OUTAGE_MODES = ("silent", "reset", "offline")
RESET_MODES = ("reset", "offline")  # new requests fail at once, open WebSockets are cut
OUTAGE_SCOPES = ("host", "all")
ALL_HOSTS = "*"

# Phase is fixed for most actions
FIXED_PHASE = {"block": "request", "respond": "request", "fail": "request", "drop_response": "response", "truncate": "response",
               "redirect": "request", "cut_upload": "request", "network_switch": "response"}


def normalize_rule(data: dict) -> dict:
    """Validate and complete a rule coming from the API. Raises ValueError."""
    action = data.get("action")
    if action not in ACTIONS:
        raise ValueError(tr("Unknown action: {name}", name=action))
    phase = FIXED_PHASE.get(action) or data.get("phase") or "request"
    if phase not in PHASES:
        raise ValueError(tr("Unknown phase: {name}", name=phase))
    params = {**DEFAULT_PARAMS[action], **(data.get("params") or {})}
    if action == "replace":
        if not str(params.get("find") or ""):
            raise ValueError(tr("Find text is empty"))
        if params.get("regex"):
            try:
                re.compile(str(params["find"]))
            except re.error as e:
                raise ValueError(tr("Invalid regular expression: {err}", err=e)) from e
        if params.get("target") not in ("body", "url"):
            params["target"] = "body"
        if params["target"] == "url":
            phase = "request"
    if action == "cut_upload":
        if params.get("mode") not in ("percent", "bytes"):
            params["mode"] = "percent"
        for k in ("value", "hang_s", "outage_s"):
            try:
                params[k] = max(0.0, float(params.get(k) or 0))
            except (TypeError, ValueError) as e:
                raise ValueError(tr("{name} must be a number", name=k)) from e
    if "retry" in params and params["retry"] not in ("allow", "error"):
        params["retry"] = DEFAULT_PARAMS[action]["retry"]
    if action == "truncate":
        params["abort"] = bool(params.get("abort"))
    if "burst_len" in params:
        try:
            params["burst_len"] = min(1000.0, max(0.0, float(params.get("burst_len") or 0)))
        except (TypeError, ValueError) as e:
            raise ValueError(tr("{name} must be a number", name="burst_len")) from e
    if action == "network_switch":
        try:
            params["offline_s"] = min(3600.0, max(0.0, float(params.get("offline_s") or 0)))
            params["after_latency_ms"] = min(60_000.0, max(-1.0, float(params.get("after_latency_ms", -1))))
        except (TypeError, ValueError) as e:
            raise ValueError(tr("{name} must be a number", name="offline_s / after_latency_ms")) from e
        params["browser_offline"] = bool(params.get("browser_offline"))
    if "outage_mode" in params and params["outage_mode"] not in OUTAGE_MODES:
        params["outage_mode"] = "silent"
    if "outage_scope" in params and params["outage_scope"] not in OUTAGE_SCOPES:
        params["outage_scope"] = "host"
    if action == "redirect":
        target = str(params.get("target") or "").strip()
        sp = urlsplit(target)
        if sp.scheme not in ("http", "https") or not sp.hostname:
            raise ValueError(tr("Redirect target must be a URL like https://staging.example.com"))
        params["target"] = target
    methods = [str(m).upper() for m in (data.get("methods") or []) if str(m).strip()]
    return {
        "name": (data.get("name") or "").strip() or action,
        "enabled": bool(data.get("enabled", True)),
        "methods": methods,
        "pattern": (data.get("pattern") or "").strip(),
        "phase": phase,
        "action": action,
        "params": params,
        "max_hits": max(0, int(data.get("max_hits") or 0)),
    }


def rule_matches(rule: dict, method: str, url: str, host_path: str) -> bool:
    if not rule["enabled"]:
        return False
    if rule["methods"] and method.upper() not in rule["methods"]:
        return False
    return not rule["pattern"] or match_pattern(rule["pattern"], url, host_path)


def apply_header_lines(headers: http.Headers, text: str) -> list[str]:
    """Lines "Name: value" set (replace) a header, "-Name" removes it. Returns the changes."""
    changes = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("-"):
            name = line[1:].strip()
            if name and name in headers:
                del headers[name]
                changes.append(f"-{name}")
        elif ":" in line:
            k, v = line.split(":", 1)
            if k.strip():
                headers[k.strip()] = v.strip()
                changes.append(k.strip())
    return changes


def replace_text(text: str, p: dict) -> tuple[str, int]:
    find, repl = str(p.get("find") or ""), str(p.get("replace") or "")
    if not find:
        return text, 0
    if p.get("regex"):
        return re.subn(find, repl, text)
    return text.replace(find, repl), text.count(find)


def _replace_in_message(msg: http.Message, p: dict) -> int | None:
    """Find/replace in a decoded text body. None = binary body (skipped)."""
    content = msg.get_content(strict=False) or b""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return None
    new, n = replace_text(text, p)
    if n:
        msg.content = new.encode("utf-8")  # re-encoded per Content-Encoding, Content-Length updated
    return n


def _redirect(flow: http.HTTPFlow, target: str, keep_host: bool) -> str:
    sp = urlsplit(target)
    req = flow.request
    old_host_header = req.headers.get("host")
    flow.metadata.setdefault("postscope_redirected_from", req.pretty_url)
    req.scheme = sp.scheme
    req.host = sp.hostname or req.host
    req.port = sp.port or (443 if sp.scheme == "https" else 80)
    prefix = sp.path.rstrip("/")
    if prefix and not req.path.startswith(prefix + "/"):
        req.path = prefix + req.path
    if keep_host and old_host_header:
        req.headers["host"] = old_host_header
    else:
        default = (sp.scheme == "https" and req.port == 443) or (sp.scheme == "http" and req.port == 80)
        req.headers["host"] = req.host if default else f"{req.host}:{req.port}"
    return req.pretty_url


def _origin_host(flow: http.HTTPFlow) -> str:
    """Host the browser asked for (before a redirect rule): outages are keyed by it, because the
    outage check runs before any rule on the next request."""
    orig = flow.metadata.get("postscope_redirected_from")
    return (urlsplit(orig).hostname or flow.request.pretty_host) if orig else flow.request.pretty_host


def _parse_headers(text: str) -> list[tuple[bytes, bytes]]:
    out = []
    for line in (text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip():
                out.append((k.strip().encode(), v.strip().encode()))
    return out


# truncate with abort: time to get the first part out before the connection is cut
ABORT_AFTER_S = 0.5

# a silent retry of a cut request arrives within milliseconds (an app's own retry may as well, so
# the window alone doesn't tell them apart, see Rules._browser_retry)
RETRY_WINDOW_S = 2.0
# Chromium resends a request silently only when it failed on a reused connection (it was "proven"
# to work) before any response header arrived, and at most twice in a row (kMaxRetryAttempts)
MAX_BROWSER_RETRIES = 2


def _request_key(flow: http.HTTPFlow) -> tuple[str, str, str]:
    """Same request = method, URL the browser asked for (before a redirect rule) and body."""
    req = flow.request
    url = flow.metadata.get("postscope_redirected_from") or req.pretty_url
    return req.method, url, hashlib.sha1(req.raw_content or b"").hexdigest()


def _outage_text(p: dict) -> str:
    """Note for the flow that starts an outage ("" = none)."""
    seconds = max(0.0, float(p.get("outage_s", 0) or 0))
    if not seconds:
        return ""
    where = tr(" for all hosts") if p.get("outage_scope") == "all" else ""
    if p.get("outage_mode", "reset") == "silent":
        return tr(", silent outage {s:.0f} s{where} (requests and WebSocket messages hang)", s=seconds, where=where)
    if p.get("outage_mode") == "offline":
        return tr(", flight mode {s:.0f} s{where} (browser offline, WebSockets cut)", s=seconds, where=where)
    return tr(", outage {s:.0f} s{where} incl. WebSockets", s=seconds, where=where)


def _mark(flow: http.HTTPFlow, rule: dict, detail: str = "") -> None:
    applied = flow.metadata.setdefault("postscope_rules", [])
    applied.append(rule["name"] + (f" ({detail})" if detail else ""))


def _transfer_delay(size: int, kbs: float) -> float:
    """Seconds a body of `size` bytes takes at `kbs` KB/s."""
    return size / (kbs * 1024) if kbs > 0 else 0.0


def _abort_connection(flow: http.HTTPFlow) -> None:
    """Cut the flow's connections abruptly (no close handshake), like a dead network.

    flow.kill() can't stop a flow in transit, e.g. an idle WebSocket (mitmproxy issue #4711), so the
    transports are aborted through the proxy server's connection registry. Falls back to kill()."""
    try:
        from mitmproxy import ctx

        handler = ctx.master.addons.get("proxyserver").connections.get(flow.client_conn.id)
        if handler is not None:
            for io in list(handler.transports.values()):
                if io.writer is not None:
                    io.writer.transport.abort()
            return
    except Exception:  # noqa: BLE001 - internal API, keep the fallback
        pass
    if flow.killable:
        flow.kill()


def _set_reading(flow: http.HTTPFlow, on: bool) -> bool:
    """Pause or resume reading on both connections of a flow (browser and server side): a stream
    in a silent outage stalls, the data waits in the TCP buffers like in a dead zone."""
    try:
        from mitmproxy import ctx

        handler = ctx.master.addons.get("proxyserver").connections.get(flow.client_conn.id)
    except Exception:  # noqa: BLE001 - internal API
        return False
    if handler is None:
        return False
    for io in list(handler.transports.values()):
        transport = io.writer.transport if io.writer is not None else None
        if transport is None or transport.is_closing():
            continue
        try:
            transport.resume_reading() if on else transport.pause_reading()
        except (RuntimeError, AttributeError):
            pass
    return True


def _abort_all_connections() -> int:
    """Cut every client connection the proxy holds (keep-alive, WebSockets, all hosts). Returns how many."""
    try:
        from mitmproxy import ctx

        handlers = list(ctx.master.addons.get("proxyserver").connections.values())
    except Exception:  # noqa: BLE001 - internal API
        return 0
    n = 0
    for handler in handlers:
        for io in list(handler.transports.values()):
            if io.writer is not None:
                io.writer.transport.abort()
        n += 1
    return n


class DirectFlow:
    """Stand-in for an HTTPFlow in direct mode: a request (and response) paused by DevTools.
    kill() only marks it; the caller fails the paused request."""
    direct = True
    killable = True
    is_replay = False

    def __init__(self, request: http.Request, response: http.Response | None = None):
        self.request = request
        self.response = response
        self.metadata: dict = {}
        self.killed = False

    def kill(self) -> None:
        self.killed = True


def _req_state(r: http.Request) -> tuple:
    return r.method, r.pretty_url, tuple(r.headers.items(multi=True)), r.raw_content


def _resp_state(r: http.Response | None) -> tuple | None:
    return None if r is None else (r.status_code, r.reason, tuple(r.headers.items(multi=True)), r.raw_content)


_DECISION_TEXT = {"resume": "released", "edited": "edited", "drop": "dropped", "timeout": "timeout, unchanged"}


class Rules:
    def __init__(self, store: Store, config: Config, interceptor: Interceptor,
                 broadcast: Callable[[dict], Awaitable[None]] | None = None):
        self.store = store
        self.config = config
        self.interceptor = interceptor
        self.broadcast = broadcast
        # host (or ALL_HOSTS) -> (end of the simulated outage as unix time, outage mode)
        self.outages: dict[str, tuple[float, str]] = {}
        self.ws_flows: set[http.HTTPFlow] = set()  # open WebSockets (cut or held during an outage)
        self.rules: list[dict] = []
        # requests whose connection a rule cut: key -> (time, flow id, retry policy, retries seen)
        self._cut: dict[tuple[str, str, str], tuple[float, int | None, str, int]] = {}
        self._conn_requests: dict[str, int] = {}  # client connection id -> requests seen on it
        # responses / uploads passing through as a stream: an outage must reach them too
        self.streams: set[http.HTTPFlow] = set()
        self._bad: dict[int, bool] = {}  # rule id -> in a bad phase (failures in phases, burst_len)
        # Capture.request, set by the core: lets a rule record a flow before it finishes hanging
        self.capture_now: Callable[[http.HTTPFlow], Awaitable[None]] | None = None
        self._tasks: set[asyncio.Task] = set()  # running broadcasts (the loop only keeps weak references)
        # set by the core: response size in bytes above which responses are streamed, None = never
        self.stream_limit: Callable[[], int | None] | None = None
        self.stream_requests: Callable[[], int | None] | None = None  # upload size limit like stream_limit
        self.on_offline: Callable[[float], Awaitable[None]] | None = None  # flight mode of the test browser
        self.on_latency: Callable[[float], Awaitable[None]] | None = None  # network switch: new latency (ms)
        self.on_change: Callable[[], None] | None = None  # rules or outages changed (direct mode re-arms DevTools)
        self.reload()

    def reload(self) -> None:
        self.rules = self.store.list_rules()
        self._changed()

    def _changed(self) -> None:
        if self.on_change:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001 - direct mode problems must not break the proxy
                log.exception("rules change hook failed")

    def needs_interception(self) -> tuple[bool, bool]:
        """Direct mode: (pause requests, pause responses). Only while rules or an outage need it,
        every paused request costs a DevTools round trip."""
        now = time.time()
        outage = {m for until, m in self.outages.values() if until > now}
        on = [r for r in self.rules if r["enabled"]]
        req = bool(on) or bool(outage)
        resp = "silent" in outage or any(
            r["phase"] == "response" or (r["params"].get("outage_s") and r["params"].get("outage_mode") == "silent")
            for r in on)
        return req, resp

    def _matching(self, flow: http.HTTPFlow, phase: str) -> list[dict]:
        req = flow.request
        if is_own_api(req, self.config["api_port"]):
            return []
        host_path = f"{req.pretty_host}{req.path.split('?', 1)[0]}"
        url = req.pretty_url
        # after a redirect rule, later rules still match the URL the browser asked for
        orig = flow.metadata.get("postscope_redirected_from")
        orig_hp = orig.split("://", 1)[-1].split("?", 1)[0] if orig else ""
        return [r for r in self.rules if r["phase"] == phase and (
            rule_matches(r, req.method, url, host_path) or (orig and rule_matches(r, req.method, orig, orig_hp)))]

    async def _intercept(self, flow: http.HTTPFlow, phase: str, rule: dict) -> bool:
        """Hold the flow; returns True if it was dropped."""
        timeout = float(self.config["intercept_timeout_s"] or 0)
        self._fire(flow, rule)  # counts when it is held; the decision is appended below
        decision = await self.interceptor.hold(flow, phase, rule["name"], timeout)
        flow.metadata["postscope_rules"][-1] += " (" + tr("held, {decision}", decision=tr(_DECISION_TEXT.get(decision, decision))) + ")"
        return decision == "drop"

    def _roll(self, rule: dict, percent: float) -> bool:
        """Does this request fail? Independently with `percent`, or in phases (burst_len > 1):
        Gilbert-Elliott with a bad state that fails every request and a good one that fails none.
        Mean phase length = burst_len requests, share of failures = percent."""
        share = min(max(percent, 0.0), 100.0) / 100
        burst = float(rule["params"].get("burst_len") or 0)
        if burst <= 1 or share <= 0 or share >= 1:
            return random.random() < share
        leave_bad = 1 / burst
        enter_bad = min(1.0, share * leave_bad / (1 - share))
        rid = rule.get("id") or 0
        bad = self._bad.get(rid)
        if bad is None:
            bad = random.random() < share  # start in the stationary distribution
        else:
            bad = (random.random() >= leave_bad) if bad else (random.random() < enter_bad)
        self._bad[rid] = bad
        return bad

    # ---------- hits / auto-off ----------
    def _fire(self, flow: http.HTTPFlow, rule: dict, detail: str = "") -> None:
        """Rule applied to this flow: note it on the flow and count the hit (auto-off after max_hits).

        Counted right away (in memory), so a retry sent while the first request still hangs is
        already past the limit."""
        _mark(flow, rule, detail)
        rule["hits"] = int(rule.get("hits") or 0) + 1
        limit = int(rule.get("max_hits") or 0)
        off = bool(limit) and rule["hits"] >= limit
        if off:
            rule["enabled"] = False
        self.store.record_rule_hit(rule["id"], rule["hits"], off)
        if self.broadcast:
            self._spawn(self.broadcast({"type": "rules", "rules": self.store.list_rules()}))

    def _spawn(self, coro: Awaitable) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _cut_upload(self, flow: http.HTTPFlow, rule: dict, p: dict) -> None:
        """Dead zone during the upload (see partial.py). The browser's request hangs for hang_s and
        is then cut; the server got only part of the body and a silent connection."""
        body = flow.request.raw_content or b""
        value = max(0.0, float(p.get("value", 0) or 0))
        n = int(len(body) * min(value, 100) / 100) if p.get("mode", "percent") == "percent" else int(value)
        n = max(0, min(n, len(body)))
        hang = max(0.0, float(p.get("hang_s", 15) or 0))
        self._fire(flow, rule, tr("upload cut after {n} of {total} B, both sides hang {s:.0f} s{extra}",
                                  n=n, total=len(body), s=hang, extra=_outage_text(p)))
        await self._browser_offline(p)
        self._start_outage(flow, p)
        # the browser's request must never reach the server in full: kill in any case
        try:
            server = asyncio.get_running_loop().create_task(send_partial(
                flow.request.copy(), n, hang,
                upstream=str(self.config["upstream_proxy"] or ""), upstream_auth=str(self.config["upstream_auth"] or ""),
                insecure=bool(self.config["upstream_insecure"])))
            # show the request in the list right away, not only after the hang
            if self.capture_now and not getattr(flow, "direct", False):
                try:
                    await self.capture_now(flow)
                except Exception:  # noqa: BLE001 - capture problems must not change the simulation
                    log.exception("early capture failed")
            await asyncio.sleep(hang)
            try:
                report = await server
            except Exception as e:  # noqa: BLE001
                report = tr("error: {err}", err=e)
            flow.metadata.setdefault("postscope_rules", []).append(tr("server: {report}", report=report))
        finally:
            self._cut_flow(flow, p.get("retry", "error"))

    # ---------- browser retries ----------
    def _cut_flow(self, flow: http.HTTPFlow, policy: str = "allow") -> None:
        """Cut the flow and remember it, so the browser's silent retry can be recognized."""
        now = time.time()
        for k in [k for k, v in self._cut.items() if now - v[0] > RETRY_WINDOW_S]:
            del self._cut[k]
        # Chromium only resends silently what failed on a reused connection; a request that was
        # the first on its connection can only come again from the app itself
        if flow.metadata.get("postscope_conn_reused"):
            self._cut[_request_key(flow)] = (now, flow.metadata.get("postscope_id"), policy, 0)
        flow.kill()

    def _browser_retry(self, flow: http.HTTPFlow) -> bool:
        """Mark a browser retry of a cut request; True = cut it as well (policy "error").

        Only the browser's own silent resend is caught, then the entry is gone: the app's own retries
        afterwards reach the server like in a real network. Chromium resends again only if the
        retry failed on a reused connection as well, at most MAX_BROWSER_RETRIES times."""
        key = _request_key(flow)
        entry = self._cut.get(key)
        now = time.time()
        if not entry or now - entry[0] > RETRY_WINDOW_S:
            return False
        cut_at, fid, policy, seen = entry
        del self._cut[key]
        ref = f"#{fid}" if fid is not None else tr("a cut request")
        note = tr("browser retry of {ref}, {ms:.0f} ms after the cut", ref=ref, ms=(now - cut_at) * 1000)
        if policy == "error":
            note += tr(": cut as well, the error reaches the app")
            if flow.metadata.get("postscope_conn_reused") and seen + 1 < MAX_BROWSER_RETRIES:
                self._cut[key] = (now, fid, policy, seen + 1)
        flow.metadata.setdefault("postscope_rules", []).append(note)
        return policy == "error"

    def client_disconnected(self, client) -> None:  # noqa: ANN001 - mitmproxy hook
        self._conn_requests.pop(client.id, None)

    def error(self, flow: http.HTTPFlow) -> None:
        self.streams.discard(flow)

    # ---------- streams in an outage ----------
    def _outage_streams(self, key: str, mode: str) -> None:
        """An outage also hits what is passing through right now (SSE, big downloads, streamed
        uploads): reset/offline cut it, silent stalls it until the outage is over."""
        for f in list(self.streams):
            if key != ALL_HOSTS and f.request.pretty_host != key:
                continue
            if mode in RESET_MODES:
                self.streams.discard(f)
                f.metadata.setdefault("postscope_rules", []).append(tr("stream cut by the outage"))
                _abort_connection(f)
            elif not f.metadata.get("postscope_stalled"):
                self._spawn(self._stall(f))

    async def _stall(self, flow: http.HTTPFlow) -> None:
        flow.metadata["postscope_stalled"] = True
        try:
            if not _set_reading(flow, False):
                return
            try:
                waited = await self._wait_silent_outage(flow)
            finally:
                _set_reading(flow, True)
            flow.metadata.setdefault("postscope_rules", []).append(
                tr("stream stalled by a silent outage for {s:.1f} s", s=waited))
        finally:
            flow.metadata.pop("postscope_stalled", None)

    # ---------- simulated outage (drop_response / cut_upload with outage_s) ----------
    async def _browser_offline(self, p: dict) -> None:
        """Flight mode: switch the test browser offline before the connections fail (like the OS
        dropping the network first); a slow or missing browser does not hold up the rule."""
        seconds = max(0.0, float(p.get("outage_s", 0) or 0))
        if seconds and p.get("outage_mode") == "offline" and self.on_offline:
            try:
                await asyncio.wait_for(asyncio.shield(self.on_offline(seconds)), 1.5)
            except Exception:  # noqa: BLE001 - timeout or no browser: the outage still runs
                pass

    def _start_outage(self, flow: http.HTTPFlow, p: dict) -> None:
        seconds = max(0.0, float(p.get("outage_s", 0) or 0))
        if not seconds:
            return
        mode = p.get("outage_mode", "reset")
        key = ALL_HOSTS if p.get("outage_scope") == "all" else _origin_host(flow)
        until = time.time() + seconds
        if until > self.outages.get(key, (0.0, mode))[0]:
            self.outages[key] = (until, mode)
            self._changed()
        if mode in RESET_MODES:
            for f in list(self.ws_flows):
                if key == ALL_HOSTS or f.request.pretty_host == key:
                    _abort_connection(f)  # open WebSockets die with the "network"
        # silent: open WebSockets stay; their messages are held in websocket_message
        self._outage_streams(key, mode)

    async def _network_switch(self, flow: http.HTTPFlow, rule: dict, p: dict) -> None:
        offline = float(p.get("offline_s", 0) or 0)
        latency = float(p.get("after_latency_ms", -1))
        mode = "offline" if p.get("browser_offline") else "reset"
        detail = tr("network switch: response lost, all connections cut")
        if offline:
            detail += tr(", offline {s:.1f} s", s=offline)
        if latency >= 0:
            detail += tr(", then {ms:.0f} ms latency", ms=latency)
        self._fire(flow, rule, detail)
        outage = {"outage_s": offline, "outage_mode": mode, "outage_scope": "all"}
        await self._browser_offline(outage)
        self._start_outage(flow, outage)
        self._cut_flow(flow, "error")
        _abort_all_connections()
        if latency >= 0 and self.on_latency:
            async def later() -> None:
                await asyncio.sleep(offline)  # the new network appears after the gap
                await self.on_latency(latency)
            self._spawn(later())

    def _outage(self, flow: http.HTTPFlow) -> tuple[float, str]:
        """(seconds left, mode) of the outage that applies to this flow; (0, "") = none.
        Of a host and a global outage the one lasting longer counts."""
        if is_own_api(flow.request, self.config["api_port"]):
            return 0.0, ""
        now = time.time()
        best = (0.0, "")
        for key in (flow.request.pretty_host, ALL_HOSTS):
            until, mode = self.outages.get(key, (0.0, ""))
            if until - now > best[0]:
                best = (until - now, mode)
        return best

    async def _wait_silent_outage(self, flow: http.HTTPFlow) -> float:
        """Hold the flow while a silent outage applies to it (it can be extended meanwhile).
        Returns the seconds waited."""
        start = time.time()
        while True:
            left, mode = self._outage(flow)
            if not left or mode != "silent":
                return time.time() - start
            await asyncio.sleep(min(left, 0.5))

    async def websocket_message(self, flow: http.HTTPFlow) -> None:
        # silent outage: the message (and everything after it on this socket, both directions)
        # arrives only when the dead zone is over, like TCP retransmitting
        if self._outage(flow)[1] == "silent":
            await self._wait_silent_outage(flow)

    def websocket_start(self, flow: http.HTTPFlow) -> None:
        self.ws_flows.add(flow)

    def websocket_end(self, flow: http.HTTPFlow) -> None:
        self.ws_flows.discard(flow)

    # ---------- hooks ----------
    async def request(self, flow: http.HTTPFlow) -> None:
        if flow.metadata.get("postscope_streamed_request"):
            self.streams.discard(flow)  # the upload is through
            return  # already at the server; the checks ran in requestheaders
        if self._browser_retry(flow):
            flow.kill()
            return
        left, mode = self._outage(flow)
        if left and mode in RESET_MODES:
            flow.metadata.setdefault("postscope_rules", []).append(tr("outage simulated ({s:.1f} s left)", s=left))
            self._cut_flow(flow)
            return
        if left:
            waited = await self._wait_silent_outage(flow)
            flow.metadata.setdefault("postscope_rules", []).append(tr("request held by a silent outage for {s:.1f} s", s=waited))
        for rule in self._matching(flow, "request"):
            if not rule["enabled"]:
                continue  # reached max_hits while an earlier rule of this flow was waiting
            if await self._request_rule(flow, rule):
                return

    async def _request_rule(self, flow: http.HTTPFlow, rule: dict) -> bool:
        """Apply one request rule; True = stop processing this flow."""
        p = rule["params"]
        a = rule["action"]
        if a == "intercept":
            return await self._intercept(flow, "request", rule)
        if a == "bandwidth":
            size = len(flow.request.raw_content or b"")
            s = _transfer_delay(size, float(p.get("kbs", 0)))
            self._fire(flow, rule, f"Upload {size} B @ {p.get('kbs')} KB/s = +{s * 1000:.0f} ms")
            await asyncio.sleep(s)
        elif a == "delay":
            ms = max(0, float(p.get("ms", 0)) + random.uniform(0, max(0, float(p.get("jitter_ms", 0)))))
            self._fire(flow, rule, f"+{ms:.0f} ms")
            await asyncio.sleep(ms / 1000)
        elif a == "block":
            self._fire(flow, rule, tr("connection cut"))
            self._cut_flow(flow, p.get("retry", "allow"))
            return True
        elif a == "respond":
            status = int(p.get("status", 200))
            flow.response = http.Response.make(status, str(p.get("body", "")).encode(), _parse_headers(p.get("headers", "")))
            self._fire(flow, rule, tr("response {status}", status=status))
            return True
        elif a == "headers":
            changes = apply_header_lines(flow.request.headers, p.get("lines", ""))
            if changes:
                self._fire(flow, rule, ", ".join(changes))
        elif a == "replace":
            if p.get("target") == "url":
                new, n = replace_text(flow.request.pretty_url, p)
                if n:
                    try:
                        flow.request.url = new
                        self._fire(flow, rule, tr("{n}× in the URL", n=n))
                    except ValueError:
                        self._fire(flow, rule, tr("result is not a valid URL, unchanged"))
            else:
                n = _replace_in_message(flow.request, p)
                if n:
                    self._fire(flow, rule, tr("{n}× in the body", n=n))
        elif a == "redirect":
            self._fire(flow, rule, "→ " + _redirect(flow, p.get("target", ""), bool(p.get("keep_host"))))
        elif a == "cut_upload":
            await self._cut_upload(flow, rule, p)
            return True
        elif a == "fail":
            if self._roll(rule, float(p.get("percent", 0))):
                if p.get("mode") == "status":
                    status = int(p.get("status", 503))
                    flow.response = http.Response.make(status, b"", [(b"Content-Type", b"text/plain")])
                    self._fire(flow, rule, tr("error {status}", status=status))
                else:
                    self._fire(flow, rule, tr("connection cut"))
                    self._cut_flow(flow, p.get("retry", "allow"))
                return True
        return False

    def requestheaders(self, flow: http.HTTPFlow) -> None:
        """Stream the upload to the server instead of buffering it. The request hook (LAN guard,
        outage, browser retry, request rules, capture) then only runs after the body is through,
        so everything those may stop stays buffered."""
        # requests per browser connection: only a failure on a reused one is resent silently
        cid = flow.client_conn.id if flow.client_conn else ""
        n = self._conn_requests.get(cid, 0)
        flow.metadata["postscope_conn_reused"] = n > 0
        self._conn_requests[cid] = n + 1
        limit = self.stream_requests() if self.stream_requests else None
        if limit is None or flow.is_replay:
            return
        req = flow.request
        length = req.headers.get("content-length")
        if length is not None:
            try:
                if int(length) <= limit:
                    return
            except ValueError:
                return
        if req.method in ("GET", "HEAD", "CONNECT", "OPTIONS") or is_own_api(req, self.config["api_port"]):
            return
        if not is_local_client(flow.client_conn.peername[0] if flow.client_conn.peername else ""):
            return  # devices in the LAN: the guard decides in the request hook
        if self._outage(flow)[0]:
            return
        url = flow.metadata.get("postscope_redirected_from") or req.pretty_url
        now = time.time()
        if any(k[0] == req.method and k[1] == url and now - v[0] <= RETRY_WINDOW_S for k, v in self._cut.items()):
            return  # may be a browser retry (decided by the body in the request hook)
        if any(r["enabled"] for r in self._matching(flow, "request")):
            return
        req.stream = True
        flow.metadata["postscope_streamed_request"] = True
        self.streams.add(flow)

    def responseheaders(self, flow: http.HTTPFlow) -> None:
        """Stream the response body to the browser instead of buffering it (packet simulation)."""
        limit = self.stream_limit() if self.stream_limit else None
        resp = flow.response
        if limit is None or resp is None or flow.request.method in ("HEAD", "CONNECT") or resp.status_code in (101, 204, 304):
            return
        if any(r["enabled"] for r in self._matching(flow, "response")):
            return  # response rules work on the complete body
        if self._outage(flow)[1] == "silent":
            return  # held in the response hook until the dead zone is over
        length = resp.headers.get("content-length")
        if length is not None:
            try:
                if int(length) <= limit:
                    return
            except ValueError:
                return
        # known size above the limit, or unknown size (chunked, server-sent events)
        resp.stream = True
        flow.metadata["postscope_streamed"] = True
        self.streams.add(flow)

    async def response(self, flow: http.HTTPFlow) -> None:
        self.streams.discard(flow)
        if flow.response is None or flow.metadata.get("postscope_streamed"):
            return  # a streamed body has already reached the browser
        if self._outage(flow)[1] == "silent":
            waited = await self._wait_silent_outage(flow)
            flow.metadata.setdefault("postscope_rules", []).append(tr("response held by a silent outage for {s:.1f} s", s=waited))
        for rule in self._matching(flow, "response"):
            if not rule["enabled"]:
                continue
            if await self._response_rule(flow, rule):
                return

    async def _response_rule(self, flow: http.HTTPFlow, rule: dict) -> bool:
        """Apply one response rule; True = stop processing this flow."""
        p = rule["params"]
        a = rule["action"]
        if a == "intercept":
            return await self._intercept(flow, "response", rule)
        if a == "bandwidth":
            size = len(flow.response.raw_content or b"")
            s = _transfer_delay(size, float(p.get("kbs", 0)))
            self._fire(flow, rule, f"Download {size} B @ {p.get('kbs')} KB/s = +{s * 1000:.0f} ms")
            await asyncio.sleep(s)
        elif a == "delay":
            ms = max(0, float(p.get("ms", 0)) + random.uniform(0, max(0, float(p.get("jitter_ms", 0)))))
            self._fire(flow, rule, f"+{ms:.0f} ms")
            await asyncio.sleep(ms / 1000)
        elif a == "drop_response":
            if not self._roll(rule, float(p.get("percent", 100))):
                return False
            extra = _outage_text(p)
            if p.get("mode") == "hang":
                hang = max(0.0, float(p.get("hang_s", 120)))
                self._fire(flow, rule, tr("response held back, disconnected after {s:.0f} s{extra}", s=hang, extra=extra))
                await self._browser_offline(p)
                self._start_outage(flow, p)
                await asyncio.sleep(hang)
            else:
                self._fire(flow, rule, tr("response dropped, connection cut{extra}", extra=extra))
                await self._browser_offline(p)
                self._start_outage(flow, p)
            self._cut_flow(flow, p.get("retry", "error"))
            return True
        elif a == "network_switch":
            await self._network_switch(flow, rule, p)
            return True
        elif a == "headers":
            changes = apply_header_lines(flow.response.headers, p.get("lines", ""))
            if changes:
                self._fire(flow, rule, ", ".join(changes))
        elif a == "replace":
            n = _replace_in_message(flow.response, p)
            if n:
                self._fire(flow, rule, tr("{n}× in the body", n=n))
        elif a == "truncate" and p.get("abort", False):
            # as sent on the wire (compressed bodies stay compressed: an aborted gzip download)
            raw = flow.response.raw_content or b""
            value = float(p.get("value", 0))
            n = int(len(raw) * value / 100) if p.get("mode") == "percent" else int(value)
            n = max(0, min(n, len(raw)))
            if n < len(raw):
                resp = flow.response
                resp.headers.pop("transfer-encoding", None)
                resp.headers["content-length"] = str(len(raw))  # the full length stays announced
                resp.raw_content = raw[:n]  # (the raw setter leaves the headers alone)
                self._fire(flow, rule, tr("{n} of {total} B sent, then the connection was cut", n=n, total=len(raw)))
                if getattr(flow, "direct", False):
                    flow.metadata["postscope_abort"] = True  # see direct_response
                else:
                    # cut once the part is out; the browser still waits for the rest
                    asyncio.get_running_loop().call_later(ABORT_AFTER_S, _abort_connection, flow)
        elif a == "truncate":
            content = flow.response.get_content(strict=False) or b""
            value = float(p.get("value", 0))
            n = int(len(content) * value / 100) if p.get("mode") == "percent" else int(value)
            n = max(0, min(n, len(content)))
            if n < len(content):
                # store decoded, cut body; mitmproxy fixes Content-Length / drops Content-Encoding
                flow.response.headers.pop("content-encoding", None)
                flow.response.content = content[:n]
                self._fire(flow, rule, tr("{n} of {total} B", n=n, total=len(content)))
        return False

    # ---------- direct mode (requests paused through DevTools) ----------
    async def direct_request(self, flow: DirectFlow) -> str:
        """Request stage. Returns "continue" (flow.request may be changed), "fulfill" (flow.response
        set), "fail" or "offline" (fail the request: connection error / no network)."""
        if is_own_api(flow.request, self.config["api_port"]):
            return "continue"
        left, mode = self._outage(flow)
        if left and mode in RESET_MODES:
            flow.metadata.setdefault("postscope_rules", []).append(tr("outage simulated ({s:.1f} s left)", s=left))
            return "offline" if mode == "offline" else "fail"
        if left:
            waited = await self._wait_silent_outage(flow)
            flow.metadata.setdefault("postscope_rules", []).append(tr("request held by a silent outage for {s:.1f} s", s=waited))
        for rule in self._matching(flow, "request"):
            if not rule["enabled"]:
                continue
            if rule["action"] == "redirect" and rule["params"].get("keep_host"):
                flow.metadata.setdefault("postscope_rules", []).append(
                    tr("direct mode: the Host header can't be kept, the browser sets it from the URL"))
            stop = await self._request_rule(flow, rule)
            if flow.killed:
                return "fail"
            if stop:
                return "fulfill" if flow.response is not None else "fail"
        return "continue"

    async def direct_response(self, flow: DirectFlow) -> str:
        """Response stage. Returns "continue" (unchanged), "fulfill" (flow.response changed) or "fail"."""
        if is_own_api(flow.request, self.config["api_port"]):
            return "continue"
        if self._outage(flow)[1] == "silent":
            waited = await self._wait_silent_outage(flow)
            flow.metadata.setdefault("postscope_rules", []).append(tr("response held by a silent outage for {s:.1f} s", s=waited))
        before = _resp_state(flow.response)
        for rule in self._matching(flow, "response"):
            if not rule["enabled"]:
                continue
            stop = await self._response_rule(flow, rule)
            if flow.killed:
                return "fail"
            if stop:
                break
        if flow.metadata.get("postscope_abort"):
            # DevTools can't hand out half a body and then cut: the browser gets the error right away
            flow.metadata["postscope_rules"].append(tr("direct mode: the browser gets the connection error without the first part"))
            return "fail"
        return "fulfill" if _resp_state(flow.response) != before else "continue"

    def direct_response_rules(self, flow: DirectFlow) -> bool:
        """Does a response rule match (then the body is fetched before the rules run)?"""
        return any(r["enabled"] for r in self._matching(flow, "response"))
