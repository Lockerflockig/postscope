"""mitmproxy addon: filters flows, stores them and notifies the UI."""
from __future__ import annotations

import fnmatch
import re
import time
from typing import Awaitable, Callable

from mitmproxy import http

from .config import Config
from .fingerprint import fingerprint
from .ws import classify, is_ping
from .store import Store
from .graphql import operation as graphql_operation
from .i18n import tr
from .lan import is_local_client

# Path segments that look like IDs get replaced by {id} so that
# /user/123/orders and /user/456/orders count as the same endpoint.
_ID_PATTERNS = [
    re.compile(r"^\d+$"),
    re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"),
    re.compile(r"^[0-9a-fA-F]{16,}$"),
    # long opaque tokens: letters and digits mixed, >= 24 chars
    re.compile(r"^(?=.*\d)(?=.*[A-Za-z])[A-Za-z0-9_\-]{24,}$"),
]


def normalize_path(path: str) -> str:
    parts = path.split("/")
    out = []
    for p in parts:
        if p and any(rx.match(p) for rx in _ID_PATTERNS):
            out.append("{id}")
        else:
            out.append(p)
    return "/".join(out) or "/"


def match_pattern(pattern: str, url: str, host_path: str) -> bool:
    pattern = pattern.strip()
    if not pattern:
        return False
    if pattern.startswith("re:"):
        try:
            return re.search(pattern[3:], url) is not None
        except re.error:
            return False
    # Plain text without wildcards = substring match (most intuitive for "/api/login")
    if not any(c in pattern for c in "*?["):
        return pattern in url
    return fnmatch.fnmatchcase(host_path, pattern) or fnmatch.fnmatchcase(url, pattern)


def flow_matches(cfg: dict, method: str | None, url: str, host_path: str) -> bool:
    """method=None skips the method filter (WebSocket messages)."""
    methods = [m.upper() for m in cfg.get("methods", []) if m]
    if method is not None and methods and method.upper() not in methods:
        return False
    include = [p for p in cfg.get("include", []) if p.strip()]
    exclude = [p for p in cfg.get("exclude", []) if p.strip()]
    if include and not any(match_pattern(p, url, host_path) for p in include):
        return False
    if any(match_pattern(p, url, host_path) for p in exclude):
        return False
    return True


def _headers(h: http.Headers) -> list[list[str]]:
    return [[k, v] for k, v in h.items(multi=True)]


def _body(msg: http.Message, limit: int) -> tuple[bytes, int, bool]:
    try:
        raw = msg.get_content(strict=False) or b""
    except ValueError:
        raw = msg.raw_content or b""
    size = len(raw)
    if size > limit:
        return raw[:limit], size, True
    return raw, size, False


def timings(flow: http.HTTPFlow, first_on_conn: bool) -> dict | None:
    """Phases of one request in ms, from mitmproxy's timestamps.

    connect = TCP connect to the server incl. DNS, tls = TLS handshake: both belong to the first
    request on a server connection (first_on_conn), later ones get reused=True. mitmproxy opens
    HTTPS connections eagerly at CONNECT time, so this can't be decided by comparing timestamps.
    upload = reading the request from the browser, blocked = time in PostScope before the server
    connection was opened (rules, held requests), wait = request complete / connection ready until
    the first response byte (server + network), download = response body."""
    req, sc, resp = flow.request, flow.server_conn, flow.response
    if not req or not req.timestamp_start:
        return None
    ms = lambda a, b: round((b - a) * 1000, 1) if a and b and b >= a else None  # noqa: E731
    t: dict = {"upload": ms(req.timestamp_start, req.timestamp_end)}
    connected = bool(sc and sc.timestamp_start)
    t["reused"] = connected and not first_on_conn
    ready = req.timestamp_end or req.timestamp_start
    if connected and first_on_conn:
        t["blocked"] = ms(req.timestamp_end or req.timestamp_start, sc.timestamp_start)  # None if opened earlier
        t["connect"] = ms(sc.timestamp_start, sc.timestamp_tcp_setup)
        t["tls"] = ms(sc.timestamp_tcp_setup, sc.timestamp_tls_setup)
        ready = max(ready, sc.timestamp_tls_setup or sc.timestamp_tcp_setup or sc.timestamp_start)
    if resp is not None and resp.timestamp_start:
        t["wait"] = ms(ready, resp.timestamp_start)
        t["download"] = ms(resp.timestamp_start, resp.timestamp_end)
    return {k: v for k, v in t.items() if v is not None}


def is_own_api(req: http.Request, api_port: int) -> bool:
    """Requests to PostScope's own API/UI are never recorded or manipulated."""
    return req.port == api_port and req.host in ("127.0.0.1", "localhost", "::1")


def _client(flow: http.HTTPFlow) -> str | None:
    """Sender IP, only when it isn't this PC (other devices in LAN mode)."""
    peer = flow.client_conn.peername[0] if flow.client_conn and flow.client_conn.peername else ""
    if not peer or flow.is_replay or is_local_client(peer):
        return None
    return peer.removeprefix("::ffff:")


Broadcast = Callable[[dict], Awaitable[None]]


class Capture:
    def __init__(self, config: Config, store: Store, broadcast: Broadcast):
        self.config = config
        self.store = store
        self.broadcast = broadcast
        self._conns_seen: dict[str, None] = {}  # server connection ids that already had a request

    def _timings(self, flow: http.HTTPFlow) -> dict | None:
        sc = flow.server_conn
        first = False
        if sc is not None and sc.timestamp_start and sc.id not in self._conns_seen:
            first = True
            self._conns_seen[sc.id] = None
            if len(self._conns_seen) > 10000:  # keep it bounded (insertion order = oldest first)
                for k in list(self._conns_seen)[:5000]:
                    del self._conns_seen[k]
        return timings(flow, first)

    async def request(self, flow: http.HTTPFlow) -> None:
        fid = flow.metadata.get("postscope_id")
        if fid is not None:
            # recorded early by a rule (cut_upload): only update rules/error now
            if flow.error is not None:
                self.store.update_error(fid, flow.error.msg)
            summary = self._with_rules(flow, fid)
            if summary:
                await self.broadcast({"type": "flow", "flow": summary})
            return
        cap = self.config["capture"]
        if not cap.get("enabled", True):
            return
        req = flow.request
        # Don't record traffic to our own API/UI
        if is_own_api(req, self.config["api_port"]):
            return
        host_path = f"{req.pretty_host}{req.path.split('?', 1)[0]}"
        url = req.pretty_url
        method = req.method
        orig = flow.metadata.get("postscope_original", {}).get("request")
        if orig:
            # edited while intercepted: filter on what the browser sent, not on the edit
            method, url = orig["method"], orig["url"]
            host_path = url.split("://", 1)[-1].split("?", 1)[0]
        replay_of = flow.metadata.get("postscope_replay")
        if replay_of is not None:
            # resent from PostScope: always captured, marked like a rule
            flow.metadata.setdefault("postscope_rules", []).insert(0, tr("↻ resend of #{id}", id=replay_of))
        elif not flow_matches(cap, method, url, host_path):
            return

        body, size, truncated = _body(req, cap.get("max_body_bytes", 20 * 1024 * 1024))
        path_only, _, query = req.path.partition("?")
        endpoint = f"{req.method} {req.pretty_host}{normalize_path(path_only)}"
        if cap.get("graphql", True):
            op = graphql_operation(req.method, path_only, query, req.headers.get("content-type", ""), body)
            if op:
                endpoint += f" · {op}"
        summary = self.store.insert_request(
            {
                "ts": req.timestamp_start or time.time(),
                "method": req.method,
                "scheme": req.scheme,
                "host": req.pretty_host,
                "port": req.port,
                "path": path_only,
                "query": query,
                "endpoint": endpoint,
                "http_version": req.http_version,
                "headers": _headers(req.headers),
                "ctype": req.headers.get("content-type", ""),
                "body": body,
                "size": size,
                "truncated": truncated,
                "fp": fingerprint(body, req.headers.get("content-type", ""), query, self.config["repeat"]),
                "client": _client(flow),
            }
        )
        flow.metadata["postscope_id"] = summary["id"]
        if flow.error is not None:
            # killed by a rule before we got here: no error hook follows
            self.store.update_error(summary["id"], flow.error.msg)
        summary = self._with_rules(flow, summary["id"]) or summary
        await self.broadcast({"type": "flow", "flow": summary})

    def _with_rules(self, flow: http.HTTPFlow, fid: int) -> dict | None:
        """Store rules that fired + unedited originals (set by the Rules addon), return fresh summary."""
        applied = flow.metadata.get("postscope_rules")
        original = flow.metadata.get("postscope_original")
        if applied or original:
            self.store.set_flow_meta(fid, applied, original)
        return self.store.get_summary(fid)

    async def response(self, flow: http.HTTPFlow) -> None:
        await self._late_request(flow)
        fid = flow.metadata.get("postscope_id")
        if fid is None or flow.response is None:
            return
        if flow.error is not None:
            # response dropped while intercepted
            self.store.update_error(fid, flow.error.msg)
            summary = self._with_rules(flow, fid)
            if summary:
                await self.broadcast({"type": "flow", "flow": summary})
            return
        cap = self.config["capture"]
        resp = flow.response
        if cap.get("store_responses", True):
            body, size, truncated = _body(resp, cap.get("max_body_bytes", 20 * 1024 * 1024))
        else:
            body, size, truncated = None, len(resp.raw_content or b""), False
        start = flow.request.timestamp_start or time.time()
        end = resp.timestamp_end or time.time()
        self.store.set_timings(fid, self._timings(flow))
        summary = self.store.update_response(
            fid,
            {
                "status": resp.status_code,
                "reason": resp.reason,
                "headers": _headers(resp.headers),
                "ctype": resp.headers.get("content-type", ""),
                "body": body,
                "size": size,
                "truncated": truncated,
                "ts": end,
                "duration_ms": (end - start) * 1000,
            },
        )
        if summary:
            summary = self._with_rules(flow, fid) or summary
            await self.broadcast({"type": "flow", "flow": summary})

    async def websocket_message(self, flow: http.HTTPFlow) -> None:
        ws = flow.websocket
        if ws is None or not ws.messages:
            return
        msg = ws.messages[-1]
        try:
            await self._ws_message(flow, msg)
        finally:
            # mitmproxy keeps every message of a socket in memory; we stored it, keep only the last
            if len(ws.messages) > 1:
                del ws.messages[:-1]

    async def _ws_message(self, flow: http.HTTPFlow, msg) -> None:
        cap = self.config["capture"]
        if not cap.get("enabled", True) or not cap.get("websocket", True):
            return
        dirs = cap.get("ws_directions", "both")
        if (dirs == "client" and not msg.from_client) or (dirs == "server" and msg.from_client):
            return
        req = flow.request
        if is_own_api(req, self.config["api_port"]):
            return
        path_only, _, query = req.path.partition("?")
        if not flow_matches(cap, None, req.pretty_url, f"{req.pretty_host}{path_only}"):
            return
        content = msg.content or b""
        if cap.get("ws_skip_ping", True) and is_ping(content, msg.is_text):
            return

        limit = cap.get("max_body_bytes", 20 * 1024 * 1024)
        body, size, truncated = (content[:limit], len(content), True) if len(content) > limit else (content, len(content), False)
        ctype, label = classify(content, msg.is_text)
        method = "WS↑" if msg.from_client else "WS↓"
        endpoint = f"{method} {req.pretty_host}{normalize_path(path_only)}" + (f" · {label}" if label else "")
        summary = self.store.insert_request(
            {
                "ts": msg.timestamp or time.time(),
                "method": method,
                "scheme": "wss" if req.scheme == "https" else "ws",
                "host": req.pretty_host,
                "port": req.port,
                "path": path_only,
                "query": query,
                "endpoint": endpoint,
                "http_version": req.http_version,
                "headers": _headers(req.headers),
                "resp_headers": _headers(flow.response.headers) if flow.response else [],
                "ctype": ctype,
                "body": body,
                "size": size,
                "truncated": truncated,
                "fp": fingerprint(body, ctype, query, self.config["repeat"]),
                "kind": "ws",
                "ws_conn": flow.id,
            }
        )
        await self.broadcast({"type": "flow", "flow": summary})

    async def _late_request(self, flow: http.HTTPFlow) -> None:
        """A streamed upload reaches the server before the request hook, which never comes if the
        connection fails meanwhile (or comes after an early response): record the request now."""
        if flow.metadata.get("postscope_id") is None and flow.metadata.get("postscope_streamed_request"):
            await self.request(flow)

    async def error(self, flow: http.HTTPFlow) -> None:
        if flow.metadata.get("postscope_id") is None and flow.metadata.get("postscope_streamed_request"):
            await self._late_request(flow)  # stores the error as well
            fid = flow.metadata.get("postscope_id")
            if fid is not None:
                self.store.set_timings(fid, self._timings(flow))
            return
        fid = flow.metadata.get("postscope_id")
        if fid is None or flow.error is None:
            return
        self.store.set_timings(fid, self._timings(flow))
        summary = self.store.update_error(fid, flow.error.msg)
        if summary:
            summary = self._with_rules(flow, fid) or summary
            await self.broadcast({"type": "flow", "flow": summary})
