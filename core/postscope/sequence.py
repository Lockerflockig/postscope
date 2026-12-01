"""Scenario sequence: play several scenario files one after another (e.g. dead-zone tests P1-P7).

Activating a scenario replaces the rules (hit counters start at 0), clears running outages,
applies the throttling preset and optionally the settings, switches the packet simulation
(started on the first scenario that has a profile: one password prompt; changed without prompt
afterwards; stopped for scenarios without a profile) and records into a new session per scenario.
Stopping restores the rules and the session from before the start.

Automatic mode: per scenario run a recorded test script once, wait `wait_s` (dead zone, retries),
then go to the next scenario."""
from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from . import scenario
from .i18n import tr
from .rules import normalize_rule

if TYPE_CHECKING:
    from .main import Core

log = logging.getLogger("postscope")


class Sequence:
    def __init__(self, core: "Core", apply_settings: Callable[[dict], Awaitable[Any]],
                 apply_throttle: Callable[[str], Awaitable[Any]], rules_changed: Callable[[], Awaitable[Any]]):
        self.core = core
        self.apply_settings = apply_settings
        self.apply_throttle = apply_throttle
        self.rules_changed = rules_changed
        self.items: list[dict] = []  # {name, note, parsed}
        self.index = -1
        self.running = False
        self.use_settings = False
        self.auto: dict | None = None  # {script_id, wait_s}
        self.sessions: dict[int, int] = {}  # item index -> session id
        self.notes: dict[int, list[str]] = {}  # item index -> problems/notes while activating
        self.busy = False
        self.error: str | None = None
        self._saved_rules: list[dict] = []
        self._saved_session: int | None = None
        self._netsim_by_us = False
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    # ---------- state ----------
    def status(self) -> dict:
        return {
            "items": [{"name": it["name"], "note": it["note"], "rules": len(it["parsed"].get("rules") or []),
                       "netsim": bool(it["parsed"].get("netsim")), "throttle": it["parsed"].get("throttle"),
                       "settings": bool(it["parsed"].get("settings"))} for it in self.items],
            "index": self.index,
            "running": self.running,
            "busy": self.busy,
            "use_settings": self.use_settings,
            "auto": self.auto,
            "sessions": {str(k): v for k, v in self.sessions.items()},
            "notes": {str(k): v for k, v in self.notes.items()},
            "error": self.error,
        }

    async def _changed(self) -> None:
        await self.core.hub.broadcast({"type": "sequence", "sequence": self.status()})

    def load(self, items: list[dict], use_settings: bool) -> dict:
        if self.running:
            raise RuntimeError(tr("Stop the running sequence first"))
        loaded = []
        for i, it in enumerate(items or []):
            try:
                parsed = scenario.parse(it.get("scenario"))
            except ValueError as e:
                raise ValueError(tr("Item {n}: {err}", n=i + 1, err=e)) from e
            name = str(it.get("name") or parsed["name"] or f"#{i + 1}").strip()
            loaded.append({"name": name, "note": parsed["note"], "parsed": parsed})
        self.items = loaded
        self.use_settings = bool(use_settings)
        self.index = -1
        self.sessions, self.notes = {}, {}
        self.error = None
        return self.status()

    # ---------- control ----------
    async def start(self, index: int = 0, auto: dict | None = None, use_settings: bool | None = None) -> dict:
        if self.running:
            raise RuntimeError(tr("Sequence is already running"))
        if not self.items:
            raise RuntimeError(tr("No scenarios loaded"))
        if auto:
            sid = int(auto.get("script_id") or 0)
            if not self.core.store.get_script(sid):
                raise RuntimeError(tr("Test not found"))
            auto = {"script_id": sid, "wait_s": max(0.0, float(auto.get("wait_s") or 0))}
        if use_settings is not None:
            self.use_settings = bool(use_settings)
        store = self.core.store
        self._saved_rules = store.list_rules()
        self._saved_session = store.current_session_id
        self._netsim_by_us = False
        self.running, self.auto, self.error = True, auto, None
        self.sessions, self.notes = {}, {}
        index = max(0, min(int(index or 0), len(self.items) - 1))
        if auto:
            self._task = asyncio.create_task(self._auto_loop(index))
        else:
            await self.goto(index)
        return self.status()

    async def goto(self, index: int) -> dict:
        if not self.running:
            raise RuntimeError(tr("Sequence is not running"))
        if not 0 <= index < len(self.items):
            raise RuntimeError(tr("No such scenario in the sequence"))
        await self._activate(index)
        return self.status()

    async def next(self) -> dict:
        if not self.running:
            raise RuntimeError(tr("Sequence is not running"))
        if self.index + 1 >= len(self.items):
            return await self.stop()
        return await self.goto(self.index + 1)

    async def stop(self) -> dict:
        task, self._task = self._task, None
        if task and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            if self.core.automation.mode == "running":
                await self.core.automation.stop_run()
        if not self.running:
            return self.status()
        async with self._lock:
            store = self.core.store
            for r in store.list_rules():
                store.delete_rule(r["id"])
            for r in self._saved_rules:
                try:
                    store.save_rule(normalize_rule(r))
                except ValueError:
                    pass
            self.core.rules.outages.clear()
            await self.rules_changed()
            if self._netsim_by_us and self.core.netsim.running:
                try:
                    await self.core.netsim.stop()
                except Exception as e:  # noqa: BLE001
                    log.warning("sequence: netsim stop failed: %s", e)
            if self._saved_session is not None and any(s["id"] == self._saved_session for s in store.list_sessions()):
                store.set_current_session(self._saved_session)
                await self.core.hub.broadcast({"type": "sessions"})
            self.running = False
            self.index = -1
            self.busy = False
        await self._changed()
        return self.status()

    # ---------- activation ----------
    async def _activate(self, i: int) -> None:
        async with self._lock:
            self.busy = True
            self.index = i
            await self._changed()
            it = self.items[i]
            p = it["parsed"]
            notes: list[str] = [m for _, m in p.get("problems", [])]
            core, store = self.core, self.core.store
            try:
                # rules: replace, hit counters start at 0; outages of the previous scenario end
                for r in store.list_rules():
                    store.delete_rule(r["id"])
                for r in p.get("rules") or []:
                    store.save_rule(r)
                core.rules.outages.clear()
                await self.rules_changed()

                if self.use_settings and p.get("settings"):
                    res = await self.apply_settings(p["settings"])
                    notes += res.get("notes", []) if isinstance(res, dict) else []
                if p.get("throttle"):
                    try:
                        await self.apply_throttle(p["throttle"])
                    except Exception as e:  # noqa: BLE001
                        notes.append(tr("Browser throttling not applied: {err}", err=getattr(e, "detail", e)))

                # packet simulation (Linux): password prompt only when the helper isn't running yet
                if p.get("netsim"):
                    if core.netsim.missing():
                        notes.append(tr("Packet simulation skipped: {what}", what=", ".join(core.netsim.missing())))
                    else:
                        was_running = core.netsim.running
                        try:
                            await core.netsim.apply(p["netsim"])
                            if not was_running:
                                self._netsim_by_us = True
                        except Exception as e:  # noqa: BLE001
                            notes.append(tr("Packet simulation not started: {err}", err=e))
                elif core.netsim.running and self._netsim_by_us:
                    await core.netsim.stop()
                    self._netsim_by_us = False

                # own session per scenario
                sid = store.create_session(f"{i + 1}/{len(self.items)} {it['name']}")
                self.sessions[i] = sid
                await core.hub.broadcast({"type": "sessions"})
            except Exception as e:  # noqa: BLE001
                log.exception("sequence: activating %s failed", it["name"])
                notes.append(tr("error: {err}", err=e))
            self.notes[i] = notes
            self.busy = False
        await self._changed()

    # ---------- automatic mode ----------
    async def _auto_loop(self, start: int) -> None:
        auto = self.auto or {}
        try:
            for i in range(start, len(self.items)):
                if not self.running:
                    return
                await self._activate(i)
                cfg = {"repeat": 1, "session_per_run": False, "stop_on_error": False}
                try:
                    await self.core.automation.start_run(auto["script_id"], cfg)
                except Exception as e:  # noqa: BLE001
                    self.error = tr("Test could not be started: {err}", err=e)
                    await self._changed()
                    return  # stays on this scenario; the user can continue by hand or stop
                while self.core.automation.mode == "running":
                    await asyncio.sleep(0.5)
                await asyncio.sleep(auto.get("wait_s", 0))
            self._task = None
            await self.stop()
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("sequence auto mode failed")
            self.error = str(e)
            await self._changed()
