"""Helpers for WebSocket messages: content type, message label, ping detection."""
from __future__ import annotations

import json
import re

# Keys whose value names the kind of a JSON message ({"type": "subscribe", ...})
TYPE_KEYS = ("type", "event", "op", "action", "cmd", "command", "method", "channel", "topic", "kind")
# socket.io / engine.io: packet type digits followed by JSON, e.g. 42["chat",{"text":"hi"}]
_SIO = re.compile(r"^(\d+)(?=[\[{])")
SOCKETIO_CTYPE = "application/x-socketio+json"
_PING_WORDS = {"ping", "pong", "heartbeat", "hb", "keepalive", "keep-alive"}


def strip_socketio(text: str) -> tuple[str, str]:
    """Return (prefix, payload) for socket.io frames, ("", text) otherwise."""
    m = _SIO.match(text)
    return (m.group(1), text[m.end():]) if m else ("", text)


def _label_of(data: object) -> str:
    if isinstance(data, dict):
        for k in TYPE_KEYS:
            v = data.get(k)
            if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v):
                return f"{k}:{str(v)[:40]}"
    if isinstance(data, list) and data and isinstance(data[0], str):
        return data[0][:40]
    return ""


def classify(content: bytes, is_text: bool) -> tuple[str, str]:
    """Content type to store + short label used in the endpoint name."""
    if not is_text:
        return "application/octet-stream", "binary"
    text = content.decode("utf-8", "replace").strip()
    prefix, payload = strip_socketio(text)
    if payload[:1] in ("{", "["):
        try:
            data = json.loads(payload)
        except ValueError:
            return "text/plain; charset=utf-8", ""
        return (SOCKETIO_CTYPE if prefix else "application/json"), _label_of(data)
    return "text/plain; charset=utf-8", ""


def is_ping(content: bytes, is_text: bool) -> bool:
    """engine.io ping/pong frames and JSON heartbeats."""
    if not is_text:
        return False
    text = content.decode("utf-8", "replace").strip()
    if text in ("2", "3", "2probe", "3probe") or text.lower() in _PING_WORDS:
        return True
    _, payload = strip_socketio(text)
    if payload[:1] != "{":
        return False
    try:
        data = json.loads(payload)
    except ValueError:
        return False
    if not isinstance(data, dict):
        return False
    return any(isinstance(data.get(k), str) and data[k].lower() in _PING_WORDS for k in TYPE_KEYS)
