"""Turn raw bodies into something the UI can render."""
from __future__ import annotations

import base64
import json
from urllib.parse import parse_qsl

from mitmproxy.net.http import multipart

MAX_BINARY_PREVIEW = 2 * 1024 * 1024


def _is_text(data: bytes) -> str | None:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _reject_constant(name: str) -> None:
    raise ValueError(f"not JSON: {name}")


def _json(text: str):
    """Strict JSON: NaN/Infinity are rejected (the body is then shown as text), because the
    API's JSON encoder can't send them to the UI."""
    return json.loads(text, parse_constant=_reject_constant)


def _form_to_obj(pairs: list[tuple[str, str]]) -> dict:
    out: dict = {}
    for k, v in pairs:
        if k in out:
            if not isinstance(out[k], list):
                out[k] = [out[k]]
            out[k].append(v)
        else:
            out[k] = v
    return out


def body_view(data: bytes | None, ctype: str, truncated: bool = False) -> dict:
    ctype_l = (ctype or "").lower()
    if data is None:
        return {"kind": "not_stored"}
    size = len(data)
    if size == 0:
        return {"kind": "empty"}
    base = {"size": size, "ctype": ctype, "truncated": truncated}

    text = _is_text(data)

    # socket.io frame: 42["event", {...}] -> JSON tree of the payload
    if text is not None and "socketio" in ctype_l:
        from .ws import strip_socketio

        prefix, payload = strip_socketio(text)
        try:
            return {**base, "kind": "json", "data": _json(payload), "text": text, "prefix": prefix}
        except ValueError:
            pass

    # JSON (also when content-type lies)
    if text is not None and ("json" in ctype_l or text.lstrip()[:1] in ("{", "[")):
        try:
            return {**base, "kind": "json", "data": _json(text), "text": text}
        except ValueError:
            pass

    if "x-www-form-urlencoded" in ctype_l and text is not None:
        obj = _form_to_obj(parse_qsl(text, keep_blank_values=True))
        # values that are JSON strings get expanded
        for k, v in obj.items():
            if isinstance(v, str) and v[:1] in ("{", "["):
                try:
                    obj[k] = _json(v)
                except ValueError:
                    pass
        return {**base, "kind": "form", "data": obj, "text": text}

    if "multipart/" in ctype_l:
        try:
            parts = multipart.decode_multipart(ctype, data)
            obj: dict = {}
            for name, value in parts:
                key = name.decode("utf-8", "replace")
                t = _is_text(value)
                obj[key] = t if t is not None else "data:application/octet-stream;base64," + base64.b64encode(value).decode()
            return {**base, "kind": "multipart", "data": obj}
        except Exception:  # noqa: BLE001 - malformed multipart, fall back to raw
            pass

    if ctype_l.startswith("image/"):
        return {**base, "kind": "image", "base64": base64.b64encode(data).decode()}

    if text is not None:
        return {**base, "kind": "text", "text": text}

    return {
        **base,
        "kind": "binary",
        "base64": base64.b64encode(data[:MAX_BINARY_PREVIEW]).decode(),
        "preview_truncated": size > MAX_BINARY_PREVIEW,
    }
