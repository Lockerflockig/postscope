"""Network throttling in the Chromium test browser via the DevTools protocol (CDP).

In packet mode (setting throttle.packet_level, Linux) the presets run as packet simulation
profiles instead; the API applies them to the NetSim and only records the state here (backend "netem").

The browser is started with --remote-debugging-port (see browser.py). While throttling is
active we keep one DevTools connection per page tab open (emulation ends when the session
closes) and apply Network.emulateNetworkConditions to it. New tabs are picked up by polling.
Firefox is not supported.
"""
from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import logging
import time
import urllib.request
from typing import Awaitable, Callable

from websockets.asyncio.client import ClientConnection, connect

from .i18n import tr

log = logging.getLogger("postscope.throttle")
Broadcast = Callable[[dict], Awaitable[None]]

# Same values as Chrome DevTools' presets (throughput in bytes/s)
PRESETS: dict[str, dict] = {
    "offline": {"offline": True, "latency": 0, "downloadThroughput": 0, "uploadThroughput": 0},
    "slow3g": {"offline": False, "latency": 2000, "downloadThroughput": 50 * 1024, "uploadThroughput": 50 * 1024},
    "fast3g": {"offline": False, "latency": 562.5, "downloadThroughput": 180 * 1024, "uploadThroughput": 84 * 1024},
}
NONE = {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1}
POLL_S = 1.5


def custom_conditions(c: dict) -> dict:
    kbs = lambda v: int(float(v) * 1024) if float(v) > 0 else -1  # noqa: E731 - 0 = unlimited
    return {
        "offline": False,
        "latency": max(0.0, float(c.get("latency_ms", 0))),
        "downloadThroughput": kbs(c.get("down_kbs", 0)),
        "uploadThroughput": kbs(c.get("up_kbs", 0)),
    }


class _Tab:
    def __init__(self, ws: ClientConnection):
        self.ws = ws
        self.ids = itertools.count(1)
        self.waiting: dict[int, asyncio.Future] = {}
        self.reader = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        # Network.enable produces events: drop them, only resolve replies to our commands
        with contextlib.suppress(Exception):
            async for raw in self.ws:
                msg = json.loads(raw)
                fut = self.waiting.pop(msg.get("id"), None)
                if fut and not fut.done():
                    fut.set_result(msg)

    async def send(self, method: str, params: dict | None = None, timeout: float = 3) -> dict:
        """Send a command and wait for Chrome's reply (raises on CDP error)."""
        mid = next(self.ids)
        fut = asyncio.get_running_loop().create_future()
        self.waiting[mid] = fut
        await self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        reply = await asyncio.wait_for(fut, timeout)
        if "error" in reply:
            raise RuntimeError(f"{method}: {reply['error'].get('message')}")
        return reply

    async def close(self) -> None:
        self.reader.cancel()
        with contextlib.suppress(Exception):
            await self.ws.close()


class Throttle:
    def __init__(self, port_getter: Callable[[], int], broadcast: Broadcast | None = None):
        self.port_getter = port_getter
        self.broadcast = broadcast
        self.preset = "off"
        self.conditions: dict | None = None
        self.tabs: dict[str, _Tab] = {}
        self.error: str | None = None
        self.notice: str | None = None  # e.g. packet level failed, the preset runs via CDP instead
        self.backend = "cdp"  # cdp | netem
        self.netem_profile: dict | None = None  # profile applied for the preset in packet mode
        self.netsim_before: dict | None = None  # packet simulation profile that ran before (restored on "off")
        self.offline_until = 0.0  # monotonic; a rule's flight mode (see offline_for), on top of the preset
        self._task: asyncio.Task | None = None
        # _sync runs from set() and from the poll loop: never attach twice to the same tab
        self._lock = asyncio.Lock()

    def status(self) -> dict:
        return {"preset": self.preset, "conditions": self.conditions, "tabs": len(self.tabs), "error": self.error,
                "backend": self.backend, "offline_s": round(self._offline_left(), 1), "notice": self.notice}

    def _offline_left(self) -> float:
        return max(0.0, self.offline_until - time.monotonic())

    def _effective(self) -> dict | None:
        """Conditions the tabs get: the flight mode wins over the preset; None = no emulation."""
        return PRESETS["offline"] if self._offline_left() else self.conditions

    async def _push(self) -> None:
        eff = self._effective() or NONE
        for tab in list(self.tabs.values()):
            with contextlib.suppress(Exception):
                await tab.send("Network.emulateNetworkConditions", eff)

    def _ensure_loop(self) -> None:
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def offline_for(self, seconds: float) -> None:
        """Flight mode for the test browser (rule outage "offline"): navigator.onLine turns false and
        the page gets the offline event, afterwards the preset (or nothing) applies again.
        Works with CDP and in packet mode (the netem profile keeps running underneath)."""
        if seconds <= 0:
            return
        self.offline_until = max(self.offline_until, time.monotonic() + seconds)
        await self._push()
        self._ensure_loop()
        await self._sync()
        await self._changed()

    async def _end_offline(self) -> None:
        self.offline_until = 0.0
        if self.conditions is None:
            await self._detach_all()
            self.error = None
        else:
            await self._push()
        await self._changed()

    async def _detach_all(self) -> None:
        async with self._lock:
            tabs = list(self.tabs.values())
            self.tabs.clear()
        for tab in tabs:
            try:
                await tab.send("Network.emulateNetworkConditions", NONE)
                await tab.send("Network.disable")
            except Exception as e:  # noqa: BLE001
                log.warning("CDP reset failed: %s", e)
            await tab.close()

    async def _changed(self) -> None:
        if self.broadcast:
            await self.broadcast({"type": "throttle", "throttle": self.status()})

    async def set_packet(self, preset: str, profile: dict | None) -> dict:
        """Record a preset that runs as packet simulation profile ("off": back to CDP mode)."""
        if self.conditions is not None or self.tabs:
            await self.set("off", None)
        self.notice = None
        self.preset = preset
        self.backend = "netem" if preset != "off" else "cdp"
        self.netem_profile = profile if preset != "off" else None
        if preset == "off":
            self.netsim_before = None
        await self._changed()
        return self.status()

    async def set(self, preset: str, conditions: dict | None) -> dict:
        self.notice = None
        self.backend = "cdp"
        self.netem_profile = None
        self.preset = preset
        self.conditions = conditions
        if conditions is None and not self._offline_left():
            if self._task:
                self._task.cancel()
                self._task = None
            await self._detach_all()
            self.error = None
        else:
            await self._push()  # during a flight mode it stays offline, the preset follows afterwards
            self._ensure_loop()
            await self._sync()
        await self._changed()
        return self.status()

    def _targets(self) -> list[dict]:
        port = self.port_getter()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy
        with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as r:
            return json.loads(r.read())

    async def _sync(self) -> None:
        async with self._lock:
            await self._sync_locked()

    async def _sync_locked(self) -> None:
        """Attach to new page tabs, forget closed ones."""
        try:
            targets = await asyncio.to_thread(self._targets)
            self.error = None
        except Exception:  # noqa: BLE001
            self.error = (
                tr("No Chromium with debug port {port} reachable. Start the browser via PostScope "
                   "(Chromium/Chrome/Edge). Firefox is not supported.", port=self.port_getter())
            )
            targets = []
        pages = {t["id"]: t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")}
        for tid in list(self.tabs):
            if tid not in pages or self.tabs[tid].reader.done():
                await self.tabs.pop(tid).close()
        for tid, t in pages.items():
            eff = self._effective()
            if tid in self.tabs or eff is None:
                continue
            try:
                ws = await connect(t["webSocketDebuggerUrl"], max_size=None, proxy=None, open_timeout=3)
                tab = _Tab(ws)
                await tab.send("Network.enable")
                await tab.send("Network.emulateNetworkConditions", eff)
                self.tabs[tid] = tab
            except Exception as e:  # noqa: BLE001
                log.warning("CDP attach failed for %s: %s", t.get("url"), e)

    async def _loop(self) -> None:
        last = None
        while self._effective() is not None or self.offline_until:
            if self.offline_until and not self._offline_left():
                await self._end_offline()
                if self.conditions is None:
                    break
            await self._sync()
            now = (len(self.tabs), self.error)
            if now != last:
                last = now
                await self._changed()
            left = self._offline_left()
            await asyncio.sleep(min(POLL_S, left) if left else POLL_S)
