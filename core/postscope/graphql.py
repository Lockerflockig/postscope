"""GraphQL: name the operation of a request ("mutation CreateOrder"), so requests to the one
/graphql endpoint are grouped (and diffed, repeat-checked) per operation."""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qs

_OP = re.compile(r"^\s*(?:#[^\n]*\n\s*)*(query|mutation|subscription)\b\s*([_A-Za-z][_0-9A-Za-z]*)?", re.S)
_MAX = 1_000_000  # don't parse huge bodies


def _from_query(text: str, op_name: str | None) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    m = _OP.match(text)
    if m:
        kind, name = m.group(1), op_name or m.group(2)
    elif text.lstrip().startswith("{"):
        kind, name = "query", op_name  # shorthand query "{ user { id } }"
    else:
        return None
    return f"{kind} {name}" if name else f"{kind} (anonymous)"


def _from_obj(obj: object) -> str | None:
    if not isinstance(obj, dict):
        return None
    op_name = obj.get("operationName") if isinstance(obj.get("operationName"), str) else None
    q = obj.get("query")
    if isinstance(q, str):
        return _from_query(q, op_name)
    # persisted query (only a hash is sent)
    ext = obj.get("extensions")
    if op_name and isinstance(ext, dict) and "persistedQuery" in ext:
        return f"{op_name} (persisted)"
    return None


def operation(method: str, path: str, query: str, ctype: str, body: bytes | None) -> str | None:
    """Operation label or None if this isn't a GraphQL request."""
    ctype = (ctype or "").lower()
    if method == "GET":
        if "query=" not in query:
            return None
        qs = parse_qs(query)
        q = (qs.get("query") or [None])[0]
        op = (qs.get("operationName") or [None])[0]
        if q is None and op and "extensions" in qs:
            return f"{op} (persisted)"
        return _from_query(q, op) if q else None
    if not body or len(body) > _MAX:
        return None
    if "application/graphql" in ctype:
        return _from_query(body.decode("utf-8", "replace"), None)
    head = body[:200].lstrip()
    if head[:1] not in (b"{", b"[") or (b'"query"' not in body and b'"operationName"' not in body):
        return None
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    if isinstance(data, list):  # batched operations
        ops = [o for o in (_from_obj(x) for x in data) if o]
        if not ops:
            return None
        names = ", ".join(o.split(" ", 1)[-1] for o in ops[:3]) + (" …" if len(ops) > 3 else "")
        return f"batch[{len(data)}] {names}"
    return _from_obj(data)
