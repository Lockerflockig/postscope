"""HAR 1.2 import (into a new session) and export.

Import reads what browsers' DevTools write: request/response headers and bodies (text or
base64), timings, and Chrome's `_webSocketMessages` (stored as WebSocket message flows).
Export writes HTTP flows; WebSocket messages are attached to their connection's entry as
`_webSocketMessages` when that entry (the handshake) is exported, otherwise skipped.
"""
from __future__ import annotations

import base64
import json
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from .capture import normalize_path
from .config import APP_NAME, VERSION
from .fingerprint import fingerprint
from .i18n import tr
from .store import Store
from .ws import classify


def _ts(iso: str) -> float:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0.0


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _headers(h: list[dict] | None) -> list[list[str]]:
    # HTTP/2 pseudo headers (":authority" ...) are not real headers
    return [[x.get("name", ""), x.get("value", "")] for x in (h or []) if not str(x.get("name", "")).startswith(":")]


def _header(h: list[list[str]], name: str) -> str:
    return next((v for k, v in h if k.lower() == name), "")


def _content(text: str | None, encoding: str | None) -> bytes | None:
    if text is None:
        return None
    if encoding == "base64":
        try:
            return base64.b64decode(text)
        except ValueError:
            return text.encode("utf-8", "replace")
    return text.encode("utf-8")


# ---------- import ----------
# HAR timing name <-> ours (HAR: -1 = not applicable; "ssl" is included in "connect")
_HAR_PHASES = {"blocked": "blocked", "connect": "connect", "ssl": "tls", "send": "upload", "wait": "wait", "receive": "download"}


def timings_from_har(t: Any) -> dict | None:
    if not isinstance(t, dict):
        return None
    out: dict = {}
    for har_key, ours in _HAR_PHASES.items():
        try:
            v = float(t.get(har_key, -1))
        except (TypeError, ValueError):
            continue
        if v >= 0:
            out[ours] = round(v, 1)
    if "connect" in out and "tls" in out:
        out["connect"] = round(max(0.0, out["connect"] - out["tls"]), 1)
    if "wait" in out and "connect" not in out and "tls" not in out:
        out["reused"] = True  # browsers write connect = -1 for an already open connection
    return out or None


def timings_to_har(t: dict | None, duration: float | None) -> dict:
    if not t:
        return {"send": 0, "wait": duration or 0, "receive": 0}
    connect, tls = t.get("connect"), t.get("tls")
    return {
        "blocked": t.get("blocked", -1), "dns": -1,
        "connect": round((connect or 0) + (tls or 0), 1) if connect is not None else -1,
        "ssl": tls if tls is not None else -1,
        "send": t.get("upload", 0), "wait": t.get("wait", duration or 0), "receive": t.get("download", 0),
    }


def import_har(store: Store, data: dict, name: str, repeat_opts: dict) -> tuple[int, int]:
    """Create a session with all entries. Returns (session id, number of flows)."""
    try:
        entries = data["log"]["entries"]
    except (KeyError, TypeError) as e:
        raise ValueError(tr("Not a HAR file (log.entries missing)")) from e
    prev_current = store.current_session_id
    sid = store.create_session(name)
    count = 0
    try:
        for e in sorted(entries, key=lambda x: _ts(x.get("startedDateTime", "")) if isinstance(x, dict) else 0.0):
            count += _import_entry(store, e, repeat_opts)
    finally:
        store.set_current_session(prev_current)
    return sid, count


def _import_entry(store: Store, e: dict, repeat_opts: dict) -> int:
    if not isinstance(e, dict):
        return 0
    req = e.get("request") or {}
    resp = e.get("response") or {}
    url = req.get("url", "")
    u = urlsplit(url)
    if u.scheme not in ("http", "https", "ws", "wss") or not u.hostname:
        return 0
    method = (req.get("method") or "GET").upper()
    ts = _ts(e.get("startedDateTime", ""))
    req_headers = _headers(req.get("headers"))
    pd = req.get("postData") or {}
    if "text" in pd:
        body = _content(pd.get("text"), pd.get("encoding"))
    elif pd.get("params"):
        body = urlencode([(p.get("name", ""), p.get("value", "")) for p in pd["params"]]).encode()
    else:
        body = b""
    ctype = pd.get("mimeType") or _header(req_headers, "content-type")
    port = u.port or (443 if u.scheme in ("https", "wss") else 80)
    path = u.path or "/"
    scheme = {"ws": "http", "wss": "https"}.get(u.scheme, u.scheme)
    summary = store.insert_request({
        "ts": ts, "method": method, "scheme": scheme, "host": u.hostname, "port": port, "path": path,
        "query": u.query, "endpoint": f"{method} {u.hostname}{normalize_path(path)}",
        "http_version": req.get("httpVersion", ""), "headers": req_headers, "ctype": ctype, "body": body or b"",
        "size": len(body or b""), "truncated": False, "fp": fingerprint(body, ctype, u.query, repeat_opts),
    })
    fid = summary["id"]
    try:
        status = int(resp.get("status") or 0)
    except (TypeError, ValueError):
        status = 0
    if status > 0:
        content = resp.get("content") or {}
        rbody = _content(content.get("text"), content.get("encoding"))
        rheaders = _headers(resp.get("headers"))
        store.update_response(fid, {
            "status": status, "reason": resp.get("statusText", ""), "headers": rheaders,
            "ctype": content.get("mimeType") or _header(rheaders, "content-type"), "body": rbody,
            "size": len(rbody) if rbody is not None else int(content.get("size") or 0), "truncated": False,
            "ts": ts + float(e.get("time") or 0) / 1000, "duration_ms": float(e.get("time") or 0),
        })
    else:
        store.update_error(fid, (resp.get("_error") or tr("no response in the HAR file"))[:300])
    store.set_timings(fid, timings_from_har(e.get("timings")))
    n = 1
    # Chrome: WebSocket frames of this connection
    for m in e.get("_webSocketMessages") or []:
        raw = _content(m.get("data", ""), "base64" if m.get("opcode") == 2 else None) or b""
        is_text = m.get("opcode", 1) == 1
        mctype, label = classify(raw, is_text)
        out = m.get("type") == "send"
        wmethod = "WS↑" if out else "WS↓"
        store.insert_request({
            "ts": float(m.get("time") or ts), "method": wmethod, "scheme": "wss" if scheme == "https" else "ws",
            "host": u.hostname, "port": port, "path": path, "query": u.query,
            "endpoint": f"{wmethod} {u.hostname}{normalize_path(path)}" + (f" · {label}" if label else ""),
            "http_version": "", "headers": req_headers, "resp_headers": _headers(resp.get("headers")),
            "ctype": mctype, "body": raw, "size": len(raw), "truncated": False,
            "fp": fingerprint(raw, mctype, u.query, repeat_opts), "kind": "ws", "ws_conn": f"har-{fid}",
        })
        n += 1
    return n


# ---------- export ----------
def _body_out(raw: bytes | None, ctype: str) -> dict:
    raw = raw or b""
    try:
        return {"text": raw.decode("utf-8"), "mimeType": ctype or ""}
    except UnicodeDecodeError:
        return {"text": base64.b64encode(raw).decode(), "encoding": "base64", "mimeType": ctype or ""}


def export_har(store: Store, flow_ids: list[int], mask: set[str] | None) -> dict:
    masked = "•••• (" + tr("masked") + ")"

    def hdrs(h: list[list[str]]) -> list[dict]:
        return [{"name": k, "value": masked if mask and k.lower() in mask else v} for k, v in h]

    flows = [f for f in (store.get_flow(i) for i in flow_ids) if f]
    ws_by_conn: dict[str, list[dict]] = {}
    for f in flows:
        if f["kind"] == "ws":
            ws_by_conn.setdefault(f["ws_conn"] or "", []).append(f)
    entries = []
    for f in flows:
        if f["kind"] == "ws":
            continue
        default_port = (f["scheme"] == "https" and f["port"] == 443) or (f["scheme"] == "http" and f["port"] == 80)
        url = f"{f['scheme']}://{f['host']}{'' if default_port else ':' + str(f['port'])}{f['path']}" + (f"?{f['query']}" if f["query"] else "")
        req: dict[str, Any] = {
            "method": f["method"], "url": url, "httpVersion": f["http_version"] or "HTTP/1.1", "cookies": [],
            "headers": hdrs(f["req_headers"]), "queryString": [{"name": k, "value": v} for k, v in parse_qsl(f["query"] or "", keep_blank_values=True)],
            "headersSize": -1, "bodySize": f["req_size"] or 0,
        }
        if f["req_body"]:
            req["postData"] = _body_out(f["req_body"], f["req_ctype"])
        resp: dict[str, Any] = {
            "status": f["status"] or 0, "statusText": f["reason"] or "", "httpVersion": f["http_version"] or "HTTP/1.1",
            "cookies": [], "headers": hdrs(f["resp_headers"]), "redirectURL": "", "headersSize": -1,
            "bodySize": f["resp_size"] if f["resp_size"] is not None else -1,
            "content": {"size": f["resp_size"] or 0, **_body_out(f["resp_body"], f["resp_ctype"] or "")},
        }
        if f["error"]:
            resp["_error"] = f["error"]
        entry: dict[str, Any] = {
            "startedDateTime": _iso(f["ts"]), "time": f["duration_ms"] or 0, "request": req, "response": resp,
            "cache": {}, "timings": timings_to_har(f.get("timings"), f["duration_ms"]),
        }
        if f.get("comment"):
            entry["comment"] = f["comment"]
        entries.append(entry)
    # WebSocket messages: as Chrome does, attached to the handshake entry (status 101) of their socket
    # if it is exported too (imported HAR: ws_conn "har-<flow id>"; live capture: same host/path/query)
    handshakes = {}
    for f, e in zip([f for f in flows if f["kind"] != "ws"], entries):
        if f["status"] == 101:
            handshakes[f"har-{f['id']}"] = e
            handshakes.setdefault((f["host"], f["path"], f["query"]), e)
    for conn, msgs in ws_by_conn.items():
        m0 = msgs[0]
        url = f"{m0['scheme']}://{m0['host']}{m0['path']}" + (f"?{m0['query']}" if m0["query"] else "")
        target = handshakes.get(conn) or handshakes.get((m0["host"], m0["path"], m0["query"]))
        frames = []
        for m in msgs:
            text = (m["req_body"] or b"")
            is_bin = m["req_ctype"] == "application/octet-stream"
            frames.append({"type": "send" if m["method"] == "WS↑" else "receive", "time": m["ts"],
                           "opcode": 2 if is_bin else 1,
                           "data": base64.b64encode(text).decode() if is_bin else text.decode("utf-8", "replace")})
        if target is not None:
            target.setdefault("_webSocketMessages", []).extend(frames)
            target["_resourceType"] = "websocket"
            continue
        entries.append({
            "startedDateTime": _iso(m0["ts"]), "time": 0, "_resourceType": "websocket",
            "request": {"method": "GET", "url": url, "httpVersion": "HTTP/1.1", "cookies": [], "headers": hdrs(m0["req_headers"]),
                        "queryString": [], "headersSize": -1, "bodySize": 0},
            "response": {"status": 101, "statusText": "Switching Protocols", "httpVersion": "HTTP/1.1", "cookies": [],
                         "headers": hdrs(m0["resp_headers"]), "redirectURL": "", "headersSize": -1, "bodySize": 0,
                         "content": {"size": 0, "mimeType": ""}},
            "cache": {}, "timings": {"send": 0, "wait": 0, "receive": 0}, "_webSocketMessages": frames,
        })
    entries.sort(key=lambda x: x["startedDateTime"])
    return {"log": {"version": "1.2", "creator": {"name": APP_NAME, "version": VERSION}, "pages": [], "entries": entries}}


def dumps(har: dict) -> bytes:
    return json.dumps(har, ensure_ascii=False, indent=2).encode("utf-8")
