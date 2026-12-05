"""Minimal Chrome DevTools Protocol client: commands with replies + event callbacks."""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import urllib.request
from typing import Any, Callable

from websockets.asyncio.client import ClientConnection, connect

from .i18n import tr


class CdpError(RuntimeError):
    pass


def list_targets(port: int) -> list[dict]:
    """Targets of a Chromium started with --remote-debugging-port (blocking, never via a proxy)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
        return json.loads(r.read())


def first_page(port: int) -> dict:
    """The page tab to work in: Chromium lists the most recently used tab first."""
    try:
        targets = list_targets(port)
    except Exception as e:  # noqa: BLE001
        raise CdpError(tr(
            "No Chromium with DevTools port {port} reachable. Start the test browser via PostScope "
            "(Chromium/Chrome/Edge, Settings → Browser).", port=port
        )) from e
    pages = [t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")
             and not t.get("url", "").startswith("devtools://")]
    if not pages:
        raise CdpError(tr("No tab is open in the test browser."))
    return pages[0]


class CdpSession:
    def __init__(self, ws: ClientConnection):
        self.ws = ws
        self._ids = itertools.count(1)
        self._waiting: dict[int, asyncio.Future] = {}
        self._handlers: dict[str, list[Callable[[dict], Any]]] = {}
        self._tasks: set[asyncio.Task] = set()  # running async event handlers
        self._reader = asyncio.create_task(self._read())
        self.closed = asyncio.Event()

    @classmethod
    async def open(cls, ws_url: str) -> "CdpSession":
        ws = await connect(ws_url, max_size=None, proxy=None, open_timeout=5)
        return cls(ws)

    def on(self, method: str, handler: Callable[[dict], Any]) -> None:
        self._handlers.setdefault(method, []).append(handler)

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                msg = json.loads(raw)
                if "id" in msg:
                    fut = self._waiting.pop(msg["id"], None)
                    if fut and not fut.done():
                        fut.set_result(msg)
                    continue
                for h in self._handlers.get(msg.get("method", ""), []):
                    try:
                        r = h(msg.get("params", {}))
                        if asyncio.iscoroutine(r):
                            task = asyncio.create_task(r)
                            self._tasks.add(task)
                            task.add_done_callback(self._tasks.discard)
                    except Exception:  # noqa: BLE001 - a broken handler must not kill the session
                        pass
        except Exception:  # noqa: BLE001
            pass
        finally:
            self.closed.set()
            for fut in self._waiting.values():
                if not fut.done():
                    fut.set_exception(CdpError(tr("DevTools connection closed (tab or browser closed?)")))

    async def send(self, method: str, params: dict | None = None, timeout: float = 15) -> dict:
        if self.closed.is_set():
            raise CdpError(tr("DevTools connection closed (tab or browser closed?)"))
        mid = next(self._ids)
        fut = asyncio.get_running_loop().create_future()
        self._waiting[mid] = fut
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        try:
            reply = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError as e:
            self._waiting.pop(mid, None)
            raise CdpError(tr("{method}: no answer from the browser", method=method)) from e
        if "error" in reply:
            raise CdpError(f"{method}: {reply['error'].get('message')}")
        return reply.get("result", {})

    async def evaluate(self, expression: str, timeout: float = 15) -> Any:
        """Run JS in the page, return the JSON value; raises CdpError on a JS exception."""
        r = await self.send("Runtime.evaluate", {"expression": expression, "awaitPromise": True,
                                                 "returnByValue": True}, timeout)
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            text = (d.get("exception") or {}).get("description") or d.get("text") or "JS error"
            raise CdpError(text.splitlines()[0])
        return (r.get("result") or {}).get("value")

    async def close(self) -> None:
        self._reader.cancel()
        with contextlib.suppress(Exception):
            await self.ws.close()
