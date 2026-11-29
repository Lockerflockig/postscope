"""Intercept: hold matching flows until the UI releases (optionally edited) or drops them.

The Rules addon calls `Interceptor.hold()` from inside its request/response hook and awaits
it. Because the Rules addon runs before Capture, the captured flow already contains the
edits; the unedited original is kept in flow.metadata for the "compare with original" diff.
"""
from __future__ import annotations

import asyncio
import base64
import itertools
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from mitmproxy import http

Broadcast = Callable[[dict], Awaitable[None]]


def _body_text(msg: http.Message) -> tuple[str | None, bool]:
    """Decoded body as text for the editor; (None, True) for binary content."""
    try:
        raw = msg.get_content(strict=False) or b""
    except ValueError:
        raw = msg.raw_content or b""
    try:
        return raw.decode("utf-8"), False
    except UnicodeDecodeError:
        return None, True


def snapshot(flow: http.HTTPFlow, phase: str) -> dict:
    """Serializable copy of the part that is about to be edited (stored as 'original')."""
    msg = flow.request if phase == "request" else flow.response
    assert msg is not None
    try:
        raw = msg.get_content(strict=False) or b""
    except ValueError:
        raw = msg.raw_content or b""
    d = {
        "headers": [[k, v] for k, v in msg.headers.items(multi=True)],
        "ctype": msg.headers.get("content-type", ""),
        "body_b64": base64.b64encode(raw).decode(),
    }
    if phase == "request":
        d.update(method=flow.request.method, url=flow.request.pretty_url)
    else:
        d.update(status=flow.response.status_code, reason=flow.response.reason)
    return d


@dataclass
class Pending:
    id: int
    flow: http.HTTPFlow
    phase: str
    rule: str
    created: float
    timeout_s: float
    event: asyncio.Event = field(default_factory=asyncio.Event)
    decision: str = "timeout"  # resume | drop | timeout
    edits: dict | None = None

    def to_json(self) -> dict:
        f = self.flow
        msg = f.request if self.phase == "request" else f.response
        body, binary = _body_text(msg)
        d = {
            "id": self.id,
            "phase": self.phase,
            "rule": self.rule,
            "created": self.created,
            "timeout_s": self.timeout_s,
            "method": f.request.method,
            "url": f.request.pretty_url,
            "headers": [[k, v] for k, v in msg.headers.items(multi=True)],
            "body": body,
            "binary": binary,
            "size": len(msg.raw_content or b""),
        }
        if self.phase == "response":
            d.update(status=f.response.status_code, reason=f.response.reason)
        return d


class Interceptor:
    def __init__(self, broadcast: Broadcast | None = None):
        self.broadcast = broadcast
        self.pending: dict[int, Pending] = {}
        self._ids = itertools.count(1)

    def list(self) -> list[dict]:
        return [p.to_json() for p in self.pending.values()]

    async def _changed(self) -> None:
        if self.broadcast:
            await self.broadcast({"type": "intercepts", "intercepts": self.list()})

    async def hold(self, flow: http.HTTPFlow, phase: str, rule: str, timeout_s: float) -> str:
        """Block until released, dropped or timed out. Returns the decision."""
        p = Pending(next(self._ids), flow, phase, rule, time.time(), timeout_s)
        self.pending[p.id] = p
        await self._changed()
        try:
            if timeout_s > 0:
                await asyncio.wait_for(p.event.wait(), timeout_s)
            else:
                await p.event.wait()
        except asyncio.TimeoutError:
            p.decision = "timeout"
        finally:
            self.pending.pop(p.id, None)
            await self._changed()

        if p.decision == "drop":
            flow.kill()
        elif p.decision == "resume" and p.edits:
            flow.metadata.setdefault("postscope_original", {})[phase] = snapshot(flow, phase)
            apply_edits(flow, phase, p.edits)
            if not _same(flow.metadata["postscope_original"][phase], snapshot(flow, phase)):
                return "edited"
            del flow.metadata["postscope_original"][phase]
        return p.decision

    def decide(self, pid: int, decision: str, edits: dict | None = None) -> bool:
        p = self.pending.get(pid)
        if not p:
            return False
        p.decision = decision
        p.edits = edits
        p.event.set()
        return True

    def release_all(self) -> None:
        for p in list(self.pending.values()):
            p.decision = "resume"
            p.edits = None
            p.event.set()


def _same(a: dict, b: dict) -> bool:
    return a == b


def apply_edits(flow: http.HTTPFlow, phase: str, edits: dict) -> None:
    msg = flow.request if phase == "request" else flow.response
    assert msg is not None
    if phase == "request":
        if edits.get("method"):
            flow.request.method = str(edits["method"]).upper()
        if edits.get("url") and edits["url"] != flow.request.pretty_url:
            flow.request.url = str(edits["url"])
    else:
        if edits.get("status"):
            flow.response.status_code = int(edits["status"])
        if edits.get("reason") is not None:
            flow.response.reason = str(edits["reason"])
    if edits.get("headers") is not None:
        msg.headers = http.Headers([(str(k).encode(), str(v).encode()) for k, v in edits["headers"] if str(k).strip()])
    if edits.get("body") is not None:
        # .text/.content re-encode according to Content-Encoding and fix Content-Length
        msg.content = str(edits["body"]).encode("utf-8")
