"""Resend captured requests (optionally edited) through the proxy pipeline.

Uses mitmproxy's ReplayHandler directly: the request passes the Rules and Capture addons like
one from the browser, so it is captured (always, regardless of the capture filter) and rules
apply. Several copies can be sent at once or with an interval (double-submit tests)."""
from __future__ import annotations

import asyncio
import base64
import logging
import time
from typing import Any
from urllib.parse import urlsplit

from mitmproxy import connection, ctx, http
from mitmproxy.addons.clientplayback import ReplayHandler

from .i18n import tr

log = logging.getLogger("postscope")

# recalculated or meaningless for a new request; the stored body is already decoded
_DROP = {"content-length", "transfer-encoding", "content-encoding", "connection", "proxy-connection", "keep-alive"}

MAX_COUNT = 100


def build_request(src: dict, edits: dict | None) -> http.Request:
    """Request from a stored flow (dict from Store.get_flow) with optional edits:
    {method, url, headers: [[k, v]], body: str | None, body_b64: str | None}."""
    edits = edits or {}
    method = (edits.get("method") or src["method"]).upper().strip()
    if not method or method.startswith("WS"):
        raise ValueError(tr("WebSocket messages can't be resent"))
    if edits.get("url"):
        url = edits["url"].strip()
    else:
        default = (src["scheme"] == "https" and src["port"] == 443) or (src["scheme"] == "http" and src["port"] == 80)
        url = f"{src['scheme']}://{src['host']}{'' if default else ':' + str(src['port'])}{src['path']}" \
              + (f"?{src['query']}" if src["query"] else "")
    if not url.startswith(("http://", "https://")):
        raise ValueError(tr("URL must start with http:// or https://"))
    headers = edits["headers"] if edits.get("headers") is not None else src["req_headers"]
    if edits.get("body_b64") is not None:
        body = base64.b64decode(edits["body_b64"])
    elif edits.get("body") is not None:
        body = str(edits["body"]).encode("utf-8")
    else:
        body = src["req_body"] or b""
    hdrs = [(str(k).encode(), str(v).encode()) for k, v in headers
            if str(k).strip() and not str(k).startswith(":") and str(k).lower() not in _DROP]
    try:
        req = http.Request.make(method, url, b"", hdrs)
    except ValueError as e:
        raise ValueError(tr("Invalid URL: {err}", err=e)) from e
    # Host header must exist and match the (possibly edited) URL
    netloc = urlsplit(url).netloc.rsplit("@", 1)[-1]
    if "host" in req.headers:
        req.headers["host"] = netloc
    else:
        req.headers.insert(0, "Host", netloc)
    req.content = body
    if body and "content-length" not in req.headers:
        req.headers["content-length"] = str(len(body))
    req.timestamp_start = time.time()
    return req


def _flow(req: http.Request, src_id: int) -> http.HTTPFlow:
    client = connection.Client(peername=("127.0.0.1", 0), sockname=("127.0.0.1", 0), timestamp_start=time.time())
    server = connection.Server(address=(req.host, req.port))
    f = http.HTTPFlow(client, server)
    f.request = req
    f.is_replay = "request"
    f.metadata["postscope_replay"] = src_id
    return f


async def _send_one(req: http.Request, src_id: int) -> None:
    f = _flow(req.copy(), src_id)
    f.request.timestamp_start = time.time()
    try:
        await ReplayHandler(f, ctx.options).replay()
    except Exception:  # noqa: BLE001
        log.exception("resend failed")


async def resend(src: dict, edits: dict | None, count: int = 1, interval_ms: int = 0) -> dict[str, Any]:
    """Starts sending in the background and returns right away; results arrive as normal flows.
    interval_ms = 0: all copies at the same moment (parallel), otherwise one after another with
    that pause between the starts."""
    req = build_request(src, edits)
    count = max(1, min(MAX_COUNT, int(count or 1)))
    interval = max(0, int(interval_ms or 0)) / 1000

    async def run() -> None:
        if interval == 0:
            await asyncio.gather(*(_send_one(req, src["id"]) for _ in range(count)))
            return
        tasks = []
        for i in range(count):
            if i:
                await asyncio.sleep(interval)
            tasks.append(asyncio.create_task(_send_one(req, src["id"])))
        await asyncio.gather(*tasks)

    task = asyncio.create_task(run())
    _running.add(task)
    task.add_done_callback(_running.discard)
    return {"started": count, "url": req.pretty_url, "method": req.method}


_running: set[asyncio.Task] = set()
