"""Direct mode: record the Chromium test browser through DevTools instead of the proxy.

The browser talks to the servers itself (real QUIC/HTTP3, DNS, connection pooling, retries and
timeouts); the packet simulation shapes its processes (cgroup). One DevTools connection to the
browser target, flattened sessions for every page, service/shared worker and (auto-attached)
iframe and dedicated worker; their Network events become the same flow entries the proxy writes.
Rules don't apply here (no proxy in between).
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import itertools
import json
import logging
import time
import urllib.request
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from websockets.asyncio.client import connect

from .capture import flow_matches, normalize_path
from .config import Config
from .fingerprint import fingerprint
from .graphql import operation as graphql_operation
from .i18n import tr
from .store import Store
from .ws import classify, is_ping

log = logging.getLogger("postscope.direct")
Broadcast = Callable[[dict], Awaitable[None]]

RETRY_S = 2.0  # look for the browser again
ATTACH_TYPES = ("page", "service_worker", "shared_worker")  # iframes/workers come via auto-attach
BUFFER = {"maxTotalBufferSize": 200 * 1024 * 1024, "maxResourceBufferSize": 50 * 1024 * 1024}
_HTTP_VERSIONS = {"h2": "HTTP/2.0", "h3": "HTTP/3", "http/1.1": "HTTP/1.1", "http/1.0": "HTTP/1.0", "h3-29": "HTTP/3"}


def _headers(h: dict | None) -> list[list[str]]:
    """CDP header objects; several values of one header are joined with newlines."""
    out: list[list[str]] = []
    for k, v in (h or {}).items():
        for part in str(v).split("\n"):
            out.append([k, part])
    return out


def _get(headers: list[list[str]], name: str) -> str:
    name = name.lower()
    return next((v for k, v in headers if k.lower() == name), "")


def split_url(url: str) -> tuple[str, str, int, str, str] | None:
    """(scheme, host, port, path, query) or None for URLs we don't record (data:, blob:, …)."""
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        return None
    if u.scheme not in ("http", "https", "ws", "wss") or not u.hostname:
        return None
    host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
    return u.scheme, host, port or (443 if u.scheme in ("https", "wss") else 80), u.path or "/", u.query


def cdp_timings(response: dict, started: float, finished: float | None) -> dict | None:
    """Phases in ms from a CDP response's timing (offsets in ms from timing.requestTime, -1 = n/a)."""
    tm = response.get("timing")
    if not tm:
        return None

    def span(a: str, b: str) -> float | None:
        x, y = tm.get(a, -1), tm.get(b, -1)
        return round(y - x, 1) if x is not None and y is not None and x >= 0 and y >= x else None

    t: dict[str, Any] = {"reused": bool(response.get("connectionReused"))}
    first = next((tm[k] for k in ("dnsStart", "connectStart", "sendStart") if tm.get(k, -1) >= 0), 0)
    queued = (tm["requestTime"] - started) * 1000 + first
    if queued >= 0:
        t["queued"] = round(queued, 1)
    t["dns"] = span("dnsStart", "dnsEnd")
    tls = span("sslStart", "sslEnd")
    conn = span("connectStart", "connectEnd")
    t["connect"] = round(conn - (tls or 0), 1) if conn is not None else None
    t["tls"] = tls
    t["upload"] = span("sendStart", "sendEnd")
    head = tm.get("receiveHeadersStart", -1)
    head = head if head is not None and head >= 0 else tm.get("receiveHeadersEnd", -1)
    if head is not None and head >= 0 and tm.get("sendEnd", -1) >= 0:
        t["wait"] = round(head - tm["sendEnd"], 1)
    if finished is not None and tm.get("receiveHeadersEnd", -1) >= 0:
        dl = (finished - tm["requestTime"]) * 1000 - tm["receiveHeadersEnd"]
        if dl >= 0:
            t["download"] = round(dl, 1)
    return {k: v for k, v in t.items() if v is not None}


class DirectCapture:
    def __init__(self, config: Config, store: Store, broadcast: Broadcast):
        self.config = config
        self.store = store
        self.broadcast = broadcast
        # recording runs while a browser started in direct mode may be open (not for a proxy-mode
        # browser on the same DevTools port: that one is recorded by the proxy already)
        self.active = False
        self.connected = False
        self._wake = asyncio.Event()
        self._task: asyncio.Task | None = None
        self._ws = None
        self._ids = itertools.count(1)
        self._waiting: dict[int, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()
        self._targets: set[str] = set()  # attached target ids
        self._pending: dict[tuple[str, str], dict] = {}  # (session, requestId) -> request state
        self._extra: dict[tuple[str, str], list] = {}  # request headers that came before the request
        self._sockets: dict[tuple[str, str], dict] = {}  # WebSockets
        self._wall_offset = 0.0  # wall clock - CDP monotonic timestamp
        self.start_url: str | None = None  # opened in the first tab once the recording is attached

    # ---------- lifecycle ----------
    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._run())

    def wake(self, active: bool = True, start_url: str | None = None) -> None:
        """A browser was started (direct: record it; proxy mode: stop recording through DevTools)."""
        self.active = active
        self.start_url = start_url if active else None
        self._wake.set()
        if not active and self._ws is not None:
            self._spawn(self._ws.close())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None

    def status(self) -> dict:
        return {"active": self.active, "connected": self.connected}

    def _port(self) -> int:
        return int(self.config["browser"].get("cdp_port") or 0)

    async def _run(self) -> None:
        while True:
            if self.active and self.config["browser"].get("mode") == "direct" and self._port():
                try:
                    await self._session()
                except Exception as e:  # noqa: BLE001 - browser closed / not started yet
                    log.debug("direct capture: %r", e)
                finally:
                    if self.connected:
                        self.connected = False
                        await self.broadcast({"type": "direct", "direct": self.status()})
            self._wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._wake.wait(), RETRY_S)

    def _browser_ws(self) -> str:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{self._port()}/json/version", timeout=2) as r:
            return json.loads(r.read())["webSocketDebuggerUrl"]

    async def _session(self) -> None:
        url = await asyncio.to_thread(self._browser_ws)
        async with connect(url, max_size=None, proxy=None, open_timeout=5) as ws:
            self._ws = ws
            self._targets.clear()
            self._pending.clear()
            self._extra.clear()
            self._sockets.clear()
            reader = asyncio.create_task(self._read(ws))
            try:
                await self._send("Target.setDiscoverTargets", {"discover": True})
                for info in (await self._send("Target.getTargets")).get("targetInfos", []):
                    await self._attach(info)
                self.connected = True
                await self.broadcast({"type": "direct", "direct": self.status()})
                await reader
            finally:
                reader.cancel()
                self._ws = None
                for fut in self._waiting.values():
                    if not fut.done():
                        fut.cancel()
                self._waiting.clear()

    # ---------- protocol ----------
    async def _send(self, method: str, params: dict | None = None, session: str | None = None, timeout: float = 15) -> dict:
        ws = self._ws
        if ws is None:
            raise ConnectionError("not connected")
        mid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._waiting[mid] = fut
        msg: dict[str, Any] = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        await ws.send(json.dumps(msg))
        try:
            reply = await asyncio.wait_for(fut, timeout)
        finally:
            self._waiting.pop(mid, None)
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error'].get('message')}")
        return reply.get("result", {})

    def _spawn(self, coro: Awaitable) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _read(self, ws) -> None:  # noqa: ANN001
        async for raw in ws:
            msg = json.loads(raw)
            if "id" in msg:
                fut = self._waiting.get(msg["id"])
                if fut and not fut.done():
                    fut.set_result(msg)
                continue
            handler = getattr(self, "_on_" + msg.get("method", "").replace(".", "_"), None)
            if handler:
                self._spawn(self._guarded(handler, msg.get("params", {}), msg.get("sessionId", "")))

    async def _guarded(self, handler, params: dict, session: str) -> None:  # noqa: ANN001
        try:
            await handler(params, session)
        except Exception:  # noqa: BLE001 - one odd event must not stop the recording
            log.exception("direct capture event failed")

    async def _attach(self, info: dict) -> None:
        if info.get("type") in ATTACH_TYPES and info.get("targetId") not in self._targets and not info.get("attached"):
            with contextlib.suppress(Exception):
                await self._send("Target.attachToTarget", {"targetId": info["targetId"], "flatten": True})

    # ---------- targets ----------
    async def _on_Target_targetCreated(self, p: dict, _s: str) -> None:
        await self._attach(p.get("targetInfo", {}))

    async def _on_Target_attachedToTarget(self, p: dict, _s: str) -> None:
        info, sid = p.get("targetInfo", {}), p["sessionId"]
        if info.get("targetId") in self._targets:
            return
        self._targets.add(info.get("targetId"))
        with contextlib.suppress(Exception):
            await self._send("Network.enable", BUFFER, sid)
        if info.get("type") == "page" and self.start_url:
            url, self.start_url = self.start_url, None
            with contextlib.suppress(Exception):
                await self._send("Page.navigate", {"url": url}, sid)
        if info.get("type") in ("page", "iframe"):
            # out-of-process iframes and dedicated workers of this page
            with contextlib.suppress(Exception):
                await self._send("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False,
                                                          "flatten": True}, sid)

    async def _on_Target_detachedFromTarget(self, p: dict, _s: str) -> None:
        self._targets.discard(p.get("targetId"))

    # ---------- HTTP ----------
    def _wall(self, ts: float) -> float:
        return ts + self._wall_offset if self._wall_offset else time.time()

    async def _on_Network_requestWillBeSent(self, p: dict, sid: str) -> None:
        if p.get("wallTime"):
            self._wall_offset = p["wallTime"] - p["timestamp"]
        key = (sid, p["requestId"])
        prev = self._pending.pop(key, None)
        if prev and p.get("redirectResponse"):
            await self._finish(prev, p["redirectResponse"], p["timestamp"], body=b"")
        req = p["request"]
        url = req.get("url", "").split("#", 1)[0]
        parts = split_url(url)
        if not parts or parts[0] not in ("http", "https"):
            return
        scheme, host, port_n, path_only, query = parts
        cap = self.config["capture"]
        if not cap.get("enabled", True):
            return
        api_port = int(self.config["api_port"])
        if port_n in (api_port, self._port()) and host in ("127.0.0.1", "localhost", "[::1]"):
            return
        method = req.get("method", "GET")
        if not flow_matches(cap, method, url, f"{host}{path_only}"):
            return
        headers = self._extra.pop(key, None) or _headers(req.get("headers"))
        body = await self._post_data(req, p["requestId"], sid)
        limit = cap.get("max_body_bytes", 20 * 1024 * 1024)
        size, truncated = len(body), len(body) > limit
        body = body[:limit]
        ctype = _get(headers, "content-type")
        endpoint = f"{method} {host}{normalize_path(path_only)}"
        if cap.get("graphql", True):
            op = graphql_operation(method, path_only, query, ctype, body)
            if op:
                endpoint += f" · {op}"
        summary = self.store.insert_request({
            "ts": self._wall(p["timestamp"]), "method": method, "scheme": scheme, "host": host, "port": port_n,
            "path": path_only, "query": query, "endpoint": endpoint, "http_version": "",
            "headers": headers, "ctype": ctype, "body": body, "size": size, "truncated": truncated,
            "fp": fingerprint(body, ctype, query, self.config["repeat"]), "client": None,
        })
        self._pending[key] = {"fid": summary["id"], "t0": p["timestamp"], "response": None, "notes": []}
        await self.broadcast({"type": "flow", "flow": summary})

    async def _post_data(self, req: dict, request_id: str, sid: str) -> bytes:
        entries = req.get("postDataEntries")
        if entries:
            out = b""
            for e in entries:
                with contextlib.suppress(ValueError, TypeError):
                    out += base64.b64decode(e.get("bytes") or "")
            if out:
                return out
        if req.get("postData") is not None:
            return str(req["postData"]).encode("utf-8", "surrogateescape")
        if req.get("hasPostData"):
            with contextlib.suppress(Exception):
                r = await self._send("Network.getRequestPostData", {"requestId": request_id}, sid, timeout=5)
                return str(r.get("postData", "")).encode("utf-8", "surrogateescape")
        return b""

    async def _on_Network_requestWillBeSentExtraInfo(self, p: dict, sid: str) -> None:
        key = (sid, p["requestId"])
        headers = _headers(p.get("headers"))
        st = self._pending.get(key)
        if st:
            self.store.update_request_extra(st["fid"], headers=headers)
        else:
            self._extra[key] = headers
            if len(self._extra) > 2000:  # requests that were never reported (filtered schemes)
                for k in list(self._extra)[:1000]:
                    del self._extra[k]

    async def _on_Network_requestServedFromCache(self, p: dict, sid: str) -> None:
        st = self._pending.get((sid, p["requestId"]))
        if st:
            st["notes"].append(tr("from the browser cache (no network)"))

    async def _on_Network_responseReceived(self, p: dict, sid: str) -> None:
        st = self._pending.get((sid, p["requestId"]))
        if st:
            st["response"] = p["response"]
            if p["response"].get("fromServiceWorker"):
                st["notes"].append(tr("answered by the service worker"))
            elif p["response"].get("fromDiskCache") or p["response"].get("fromPrefetchCache"):
                st["notes"].append(tr("from the browser cache (no network)"))

    async def _on_Network_loadingFinished(self, p: dict, sid: str) -> None:
        st = self._pending.pop((sid, p["requestId"]), None)
        if not st or not st["response"]:
            return
        body = None
        if self.config["capture"].get("store_responses", True):
            body = b""
            with contextlib.suppress(Exception):
                r = await self._send("Network.getResponseBody", {"requestId": p["requestId"]}, sid, timeout=10)
                body = base64.b64decode(r["body"]) if r.get("base64Encoded") else str(r.get("body", "")).encode("utf-8", "surrogateescape")
        await self._finish(st, st["response"], p["timestamp"], body=body)

    async def _finish(self, st: dict, response: dict, finished: float, body: bytes | None) -> None:
        cap = self.config["capture"]
        limit = cap.get("max_body_bytes", 20 * 1024 * 1024)
        headers = _headers(response.get("headers"))
        size = len(body) if body is not None else 0
        truncated = body is not None and size > limit
        fid = st["fid"]
        proto = _HTTP_VERSIONS.get(str(response.get("protocol", "")).lower(), str(response.get("protocol", "")).upper())
        self.store.update_request_extra(fid, http_version=proto)
        self.store.set_timings(fid, cdp_timings(response, st["t0"], finished))
        if st["notes"]:
            self.store.set_flow_meta(fid, st["notes"], None)
        summary = self.store.update_response(fid, {
            "status": int(response.get("status") or 0), "reason": response.get("statusText") or "",
            "headers": headers, "ctype": _get(headers, "content-type") or response.get("mimeType", ""),
            "body": body[:limit] if body is not None else None, "size": size, "truncated": truncated,
            "ts": self._wall(finished), "duration_ms": max(0.0, (finished - st["t0"]) * 1000),
        })
        if summary:
            await self.broadcast({"type": "flow", "flow": summary})

    async def _on_Network_loadingFailed(self, p: dict, sid: str) -> None:
        st = self._pending.pop((sid, p["requestId"]), None)
        if not st:
            return
        err = p.get("errorText") or "failed"
        if p.get("canceled"):
            err += " (" + tr("canceled by the page") + ")"
        if st["response"]:
            self.store.set_timings(st["fid"], cdp_timings(st["response"], st["t0"], p.get("timestamp")))
        if st["notes"]:
            self.store.set_flow_meta(st["fid"], st["notes"], None)
        summary = self.store.update_error(st["fid"], err)
        if summary:
            await self.broadcast({"type": "flow", "flow": summary})

    # ---------- WebSockets ----------
    async def _on_Network_webSocketCreated(self, p: dict, sid: str) -> None:
        self._sockets[(sid, p["requestId"])] = {"url": p.get("url", ""), "req": [], "resp": [], "id": f"cdp-{sid[:8]}-{p['requestId']}"}

    async def _on_Network_webSocketWillSendHandshakeRequest(self, p: dict, sid: str) -> None:
        s = self._sockets.get((sid, p["requestId"]))
        if s:
            s["req"] = _headers(p.get("request", {}).get("headers"))
        if p.get("wallTime"):
            self._wall_offset = p["wallTime"] - p["timestamp"]

    async def _on_Network_webSocketHandshakeResponseReceived(self, p: dict, sid: str) -> None:
        s = self._sockets.get((sid, p["requestId"]))
        if s:
            s["resp"] = _headers(p.get("response", {}).get("headers"))

    async def _on_Network_webSocketClosed(self, p: dict, sid: str) -> None:
        self._sockets.pop((sid, p["requestId"]), None)

    async def _on_Network_webSocketFrameSent(self, p: dict, sid: str) -> None:
        await self._frame(p, sid, from_client=True)

    async def _on_Network_webSocketFrameReceived(self, p: dict, sid: str) -> None:
        await self._frame(p, sid, from_client=False)

    async def _frame(self, p: dict, sid: str, from_client: bool) -> None:
        s = self._sockets.get((sid, p["requestId"]))
        frame = p.get("response") or {}
        opcode = frame.get("opcode")
        if not s or opcode not in (1, 2):
            return  # control frames (close, ping, pong)
        cap = self.config["capture"]
        if not cap.get("enabled", True) or not cap.get("websocket", True):
            return
        dirs = cap.get("ws_directions", "both")
        if (dirs == "client" and not from_client) or (dirs == "server" and from_client):
            return
        parts = split_url(s["url"])
        if not parts:
            return
        scheme, host, port, path_only, query = parts
        if not flow_matches(cap, None, s["url"], f"{host}{path_only}"):
            return
        is_text = opcode == 1
        data = frame.get("payloadData", "")
        content = data.encode("utf-8", "surrogateescape") if is_text else base64.b64decode(data or "")
        if cap.get("ws_skip_ping", True) and is_ping(content, is_text):
            return
        limit = cap.get("max_body_bytes", 20 * 1024 * 1024)
        ctype, label = classify(content, is_text)
        method = "WS↑" if from_client else "WS↓"
        summary = self.store.insert_request({
            "ts": self._wall(p.get("timestamp", 0)), "method": method, "scheme": scheme,
            "host": host, "port": port,
            "path": path_only, "query": query,
            "endpoint": f"{method} {host}{normalize_path(path_only)}" + (f" · {label}" if label else ""),
            "http_version": "", "headers": s["req"], "resp_headers": s["resp"], "ctype": ctype,
            "body": content[:limit], "size": len(content), "truncated": len(content) > limit,
            "fp": fingerprint(content[:limit], ctype, query, self.config["repeat"]), "kind": "ws", "ws_conn": s["id"],
        })
        await self.broadcast({"type": "flow", "flow": summary})
