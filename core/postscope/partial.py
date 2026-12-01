"""Send a request to the server only partially (dead zone in the middle of the upload).

mitmproxy reads a request completely before forwarding it, so a half-sent request can't be
produced through it. Here PostScope opens its own connection to the server (directly, or through
the configured upstream proxy, TLS like the original), sends the request line, the headers with
the FULL Content-Length and only the first n bytes of the body. Then the connection stays silent
(no more bytes, no FIN), like a phone in a dead zone, until `hold_s` is over and it is reset.
Whatever the server does meanwhile (answers, closes) is reported back."""
from __future__ import annotations

import asyncio
import base64
import ssl
import time
from urllib.parse import urlsplit

from mitmproxy import http

from .i18n import tr

_SKIP = {"transfer-encoding", "content-length", "connection", "proxy-connection", "keep-alive", "upgrade", "te"}


def raw_head(req: http.Request, body_len: int, absolute: bool) -> bytes:
    """HTTP/1.1 request head; absolute-form target when talking to an http upstream proxy."""
    target = req.pretty_url if absolute else (req.path or "/")
    lines = [f"{req.method} {target} HTTP/1.1"]
    host = req.headers.get("host") or req.host_header or req.pretty_host
    lines.append(f"Host: {host}")
    for k, v in req.headers.items(multi=True):
        if k.lower() in _SKIP or k.lower() == "host" or k.startswith(":"):
            continue
        lines.append(f"{k}: {v}")
    lines.append(f"Content-Length: {body_len}")
    lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace")


def _ssl_context(insecure: bool) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.set_alpn_protocols(["http/1.1"])
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


async def _open(req: http.Request, upstream: str, upstream_auth: str, insecure: bool, timeout: float):
    """(reader, writer, absolute_form) to the server, TLS done."""
    tls = req.scheme == "https"
    ctx = _ssl_context(insecure) if tls else None
    if not upstream:
        r, w = await asyncio.wait_for(
            asyncio.open_connection(req.host, req.port, ssl=ctx, server_hostname=req.pretty_host if tls else None),
            timeout)
        return r, w, False
    up = urlsplit(upstream)
    up_ctx = _ssl_context(insecure) if up.scheme == "https" else None
    r, w = await asyncio.wait_for(
        asyncio.open_connection(up.hostname, up.port, ssl=up_ctx, server_hostname=up.hostname if up_ctx else None),
        timeout)
    if not tls:
        return r, w, True  # absolute-form request; credentials go into the head (send_partial)
    auth = f"Proxy-Authorization: Basic {base64.b64encode(upstream_auth.encode()).decode()}\r\n" if upstream_auth else ""
    w.write(f"CONNECT {req.host}:{req.port} HTTP/1.1\r\nHost: {req.host}:{req.port}\r\n{auth}\r\n".encode())
    await w.drain()
    status = await asyncio.wait_for(r.readline(), timeout)
    if b" 200" not in status:
        raise ConnectionError(tr("Upstream proxy refused CONNECT: {line}", line=status.decode("latin-1").strip()))
    while (await asyncio.wait_for(r.readline(), timeout)) not in (b"\r\n", b"\n", b""):
        pass
    await w.start_tls(ctx, server_hostname=req.pretty_host)
    return r, w, False


async def send_partial(req: http.Request, n: int, hold_s: float, *, upstream: str = "", upstream_auth: str = "",
                       insecure: bool = False, connect_timeout: float = 15) -> str:
    """Send head + first n body bytes, keep the connection silent for hold_s, then reset it.
    Returns a short report of what the server did."""
    body = req.raw_content or b""
    n = max(0, min(n, len(body)))
    t0 = time.monotonic()
    try:
        r, w, absolute = await _open(req, upstream, upstream_auth, insecure, connect_timeout)
    except (OSError, asyncio.TimeoutError, ssl.SSLError, ConnectionError) as e:
        return tr("server not reachable: {err}", err=str(e) or type(e).__name__)
    head = raw_head(req, len(body), absolute)
    if absolute and upstream_auth:
        auth = f"Proxy-Authorization: Basic {base64.b64encode(upstream_auth.encode()).decode()}\r\n"
        head = head.replace(b"\r\n", b"\r\n" + auth.encode(), 1)
    try:
        w.write(head + body[:n])
        await w.drain()
    except OSError as e:
        w.transport.abort()
        return tr("sending failed: {err}", err=e)

    # silent until the dead zone is over; note what the server does meanwhile
    report = ""
    try:
        first = await asyncio.wait_for(r.readline(), hold_s)
        took = time.monotonic() - t0
        if first:
            report = tr("server answered after {s:.1f} s: {line}", s=took, line=first.decode("latin-1").strip()[:80])
        else:
            report = tr("server closed the connection after {s:.1f} s", s=took)
    except asyncio.TimeoutError:
        report = tr("server kept waiting for the rest of the body ({s:.0f} s)", s=hold_s)
    except (OSError, ssl.SSLError) as e:
        report = tr("server reset the connection after {s:.1f} s ({err})", s=time.monotonic() - t0, err=type(e).__name__)
    except (ValueError, asyncio.LimitOverrunError, asyncio.IncompleteReadError):
        # answer line longer than the stream limit: the server did answer
        report = tr("server answered after {s:.1f} s: {line}", s=time.monotonic() - t0, line="(…)")
    finally:
        w.transport.abort()  # RST, no clean close: the "network" is just gone
    return report
