"""Request fingerprints for detecting repeated requests.

Two requests of the same endpoint count as a repeat when their fingerprints are equal.
The fingerprint covers query parameters and the request body, but ignores configured
keys (e.g. "t", "ts", "nonce") and, optionally, any value that looks like a timestamp.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from urllib.parse import parse_qsl

from .bodies import body_view

S_MIN = 946684800  # 2000-01-01
S_MAX = 4102444800  # 2100-01-01
_TS_STR = re.compile(r"^(\d{10}(\.\d{1,9})?|\d{13}|\d{16}|\d{19})$")
_ISO_STR = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_PLACEHOLDER = "<ts>"


def is_timestamp(v: Any) -> bool:
    """Same heuristic as the UI (src/util/detect.ts), plus ISO-8601 date-times."""
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        n = float(v)
    elif isinstance(v, str):
        if _ISO_STR.match(v):
            return True
        if not _TS_STR.match(v):
            return False
        n = float(v)
    else:
        return False
    if n <= 0:
        return False
    if S_MIN <= n <= S_MAX:
        return True
    if not n.is_integer():
        return False
    return any(S_MIN * f <= n <= S_MAX * f for f in (1e3, 1e6, 1e9))


def _normalize(v: Any, ignore: set[str], ignore_ts: bool) -> Any:
    if isinstance(v, dict):
        return {
            k: _normalize(x, ignore, ignore_ts)
            for k, x in v.items()
            if str(k).lower() not in ignore
        }
    if isinstance(v, list):
        return [_normalize(x, ignore, ignore_ts) for x in v]
    if ignore_ts and is_timestamp(v):
        return _PLACEHOLDER
    return v


def fingerprint(body: bytes | None, ctype: str, query: str, opts: dict) -> str:
    ignore = {k.strip().lower() for k in opts.get("ignore_keys", []) if k.strip()}
    ignore_ts = bool(opts.get("ignore_timestamps", True))

    view = body_view(body, ctype or "")
    kind = view["kind"]
    if kind in ("json", "form", "multipart"):
        payload: Any = _normalize(view["data"], ignore, ignore_ts)
    elif kind == "text":
        payload = view["text"]
    elif kind in ("empty", "not_stored"):
        payload = None
    else:  # image / binary: compare raw bytes
        payload = hashlib.sha1(body or b"").hexdigest()

    q: dict[str, list[str]] = {}
    for k, v in parse_qsl(query or "", keep_blank_values=True):
        q.setdefault(k, []).append(v)
    qn = _normalize(q, ignore, ignore_ts)

    blob = json.dumps({"k": kind, "b": payload, "q": qn}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:20]


def options_key(opts: dict) -> str:
    """Stable key of the options that influence fingerprints (to detect changes)."""
    return json.dumps(
        {
            "keys": sorted({k.strip().lower() for k in opts.get("ignore_keys", []) if k.strip()}),
            "ts": bool(opts.get("ignore_timestamps", True)),
        }
    )
