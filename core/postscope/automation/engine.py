"""Record and replay test scripts in the Chromium test browser via CDP.

Only for testing your own / permitted sites. Deliberately NOT included: human-like mouse
paths or typing rhythm, randomized timing, fingerprint spoofing, CAPTCHA solving or other
bot-detection bypasses. Steps run with the fixed pauses the user configures.

Step format (JSON, also stored in the DB):
  {"action": "goto", "url": "..."}                      {"action": "wait", "ms": 500}
  {"action": "click", "selectors": [...], "count": 1}   {"action": "type", "selectors": [...], "text": "..."}
  {"action": "select", "selectors": [...], "value": ""} {"action": "press", "key": "Enter", "mods": ["ctrl"]}
  {"action": "clear", "selectors": [...]}               {"action": "hover", "selectors": [...]}
  {"action": "scroll", "y": 400}  (absolute position)   {"action": "scroll_to", "selectors": [...]}
  {"action": "read", "selectors": [...]}                {"action": "read_attr", "selectors": [...], "attr": "href"}
  {"action": "eval", "script": "document.title"}        {"action": "assert", "selectors": [...], "text": "optional"}
Selectors: CSS, or XPath when starting with "/" or "(". Tried in order (fallbacks).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..cdp import CdpError, CdpSession, first_page
from ..store import Store
from ..i18n import tr

log = logging.getLogger("postscope.automation")
Broadcast = Callable[[dict], Awaitable[None]]

RECORDER_JS = (Path(__file__).parent / "recorder.js").read_text(encoding="utf-8")
ELEMENT_ACTIONS = {"click", "type", "select", "clear", "hover", "scroll_to", "read", "read_attr", "assert"}
# navigations within this time after a click/press/select are its result, not a separate "goto"
NAV_AFTER_ACTION_S = 2.5

DEFAULT_RUN = {
    "repeat": 1,
    "pause_ms": 1000,  # between runs
    "step_delay_ms": 300,  # between steps
    "timeout_ms": 10000,  # wait for elements / page loads
    "stop_on_error": True,  # abort the remaining steps and runs on the first error
    "session_per_run": True,  # each run records into its own PostScope session
}

# ---------- key handling for "press" ----------
_KEYS = {
    "Enter": (13, "Enter", "\r"), "Tab": (9, "Tab", ""), "Escape": (27, "Escape", ""),
    "Backspace": (8, "Backspace", ""), "Delete": (46, "Delete", ""),
    "ArrowUp": (38, "ArrowUp", ""), "ArrowDown": (40, "ArrowDown", ""),
    "ArrowLeft": (37, "ArrowLeft", ""), "ArrowRight": (39, "ArrowRight", ""),
    "PageUp": (33, "PageUp", ""), "PageDown": (34, "PageDown", ""), "Home": (36, "Home", ""), "End": (35, "End", ""),
    "Space": (32, "Space", " "),
}
_MOD_BITS = {"alt": 1, "ctrl": 2, "meta": 4, "shift": 8}

# find + remember the element (window.__psEl) and report where it is
_FIND_JS = """
((sels, scroll) => {
  for (let i = 0; i < sels.length; i++) {
    const s = sels[i];
    let el = null;
    try {
      el = (s.startsWith('/') || s.startsWith('('))
        ? document.evaluate(s, document, null, XPathResult.FIRST_ORDERED_NODE_TYPE, null).singleNodeValue
        : document.querySelector(s);
    } catch (e) {}
    if (!el) continue;
    if (scroll) el.scrollIntoView({block: 'center', inline: 'center'});
    const r = el.getBoundingClientRect();
    window.__psEl = el;
    return {index: i, x: r.left + r.width / 2, y: r.top + r.height / 2, visible: r.width > 0 && r.height > 0};
  }
  return null;
})(%s, %s)
"""


def describe_step(step: dict) -> str:
    a = step.get("action", "?")
    target = (step.get("label") or (step.get("selectors") or [""])[0])[:60]
    if a == "goto":
        return f"goto {step.get('url')}"
    if a == "type":
        return f"type {target} = {'••••' if step.get('secret') else repr(step.get('text', ''))[:40]}"
    if a == "press":
        return "press " + "+".join([*step.get("mods", []), step.get("key", "")])
    if a in ELEMENT_ACTIONS:
        return f"{a} {target}"
    if a == "wait":
        return f"wait {step.get('ms')} ms"
    if a == "scroll":
        return f"scroll y={step.get('y')}"
    if a == "eval":
        return f"eval {step.get('script', '')[:50]}"
    return a


# ---------- recording ----------
class Recorder:
    def __init__(self, port: int, on_step: Callable[[dict], Awaitable[None]]):
        self.port = port
        self.on_step = on_step
        self.session: CdpSession | None = None
        self.script_id: str | None = None
        self.last_action_ts = 0.0

    async def start(self, add_start_url: bool) -> None:
        page = await asyncio.to_thread(first_page, self.port)
        s = self.session = await CdpSession.open(page["webSocketDebuggerUrl"])
        s.on("Runtime.bindingCalled", self._binding)
        s.on("Page.frameNavigated", self._navigated)
        await s.send("Runtime.enable")
        await s.send("Page.enable")
        await s.send("Runtime.addBinding", {"name": "__psRec"})
        self.script_id = (await s.send("Page.addScriptToEvaluateOnNewDocument", {"source": RECORDER_JS}))["identifier"]
        await s.evaluate("window.__psRecStopped = false; true")
        await s.evaluate(RECORDER_JS + "; true")
        if add_start_url:
            url = await s.evaluate("location.href")
            if url and url.startswith("http"):
                await self.on_step({"action": "goto", "url": url})

    async def _binding(self, params: dict) -> None:
        if params.get("name") != "__psRec":
            return
        try:
            step = json.loads(params.get("payload") or "{}")
        except ValueError:
            return
        if step.get("action") in ("click", "press", "select"):
            self.last_action_ts = time.time()
        await self.on_step(step)

    async def _navigated(self, params: dict) -> None:
        frame = params.get("frame", {})
        if frame.get("parentId"):
            return  # iframe
        url = frame.get("url", "")
        if not url.startswith("http") or time.time() - self.last_action_ts < NAV_AFTER_ACTION_S:
            return  # result of a recorded click/press, replay will follow it by itself
        await self.on_step({"action": "goto", "url": url})

    async def stop(self) -> None:
        s = self.session
        if not s:
            return
        try:
            await s.evaluate("window.__psRecStopped = true; true", timeout=3)
            if self.script_id:
                await s.send("Page.removeScriptToEvaluateOnNewDocument", {"identifier": self.script_id}, timeout=3)
            await s.send("Runtime.removeBinding", {"name": "__psRec"}, timeout=3)
        except Exception as e:  # noqa: BLE001 - tab may already be gone
            log.info("recorder stop: %s", e)
        await s.close()
        self.session = None


# ---------- replay ----------
class StepError(Exception):
    pass


class Player:
    def __init__(self, session: CdpSession, cfg: dict):
        self.s = session
        self.cfg = cfg

    @property
    def timeout(self) -> float:
        return max(0.5, float(self.cfg.get("timeout_ms", 10000)) / 1000)

    async def _wait_loaded(self) -> None:
        end = time.time() + self.timeout
        while time.time() < end:
            try:
                if await self.s.evaluate("document.readyState", timeout=3) == "complete":
                    return
            except CdpError:
                pass  # context destroyed during navigation
            await asyncio.sleep(0.15)
        raise StepError(tr("Page doesn't finish loading (timeout)"))

    async def _find(self, step: dict, need_visible: bool, scroll: bool = True) -> dict:
        sels = step.get("selectors") or []
        if not sels:
            raise StepError(tr("No selector"))
        js = _FIND_JS % (json.dumps(sels), "true" if scroll else "false")
        end = time.time() + self.timeout
        last = None
        while time.time() < end:
            try:
                last = await self.s.evaluate(js, timeout=5)
            except CdpError:
                last = None  # navigation in progress
            if last and (last["visible"] or not need_visible):
                return last
            await asyncio.sleep(0.15)
        raise StepError(tr("Element not visible") if last else tr("Element not found: {sel}", sel=sels[0]))

    async def _mouse(self, kind: str, x: float, y: float, **extra: Any) -> None:
        await self.s.send("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, **extra})

    async def _key(self, key: str, mods: list[str]) -> None:
        bits = sum(_MOD_BITS.get(m, 0) for m in mods)
        if key in _KEYS:
            vk, code, text = _KEYS[key]
        elif len(key) == 1:
            vk, code = ord(key.upper()), ("Key" + key.upper() if key.isalpha() else "Digit" + key if key.isdigit() else "")
            text = key if not (bits & 7) else ""  # no text with ctrl/alt/meta
        else:
            raise StepError(tr("Unknown key: {key}", key=key))
        base = {"key": key, "code": code, "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk, "modifiers": bits}
        await self.s.send("Input.dispatchKeyEvent", {"type": "keyDown" if text else "rawKeyDown", "text": text, **base})
        await self.s.send("Input.dispatchKeyEvent", {"type": "keyUp", **base})

    async def run_step(self, step: dict) -> Any:
        a = step.get("action")
        if a == "goto":
            await self.s.send("Page.navigate", {"url": step["url"]})
            await asyncio.sleep(0.1)
            await self._wait_loaded()
        elif a == "wait":
            await asyncio.sleep(float(step.get("ms", 0)) / 1000)
        elif a == "click":
            el = await self._find(step, need_visible=True)
            for i in range(max(1, int(step.get("count", 1)))):
                if i:
                    await asyncio.sleep(float(self.cfg.get("step_delay_ms", 300)) / 1000)
                    el = await self._find(step, need_visible=True)
                await self._mouse("mouseMoved", el["x"], el["y"])
                await self._mouse("mousePressed", el["x"], el["y"], button="left", clickCount=1)
                await self._mouse("mouseReleased", el["x"], el["y"], button="left", clickCount=1)
            await self._settle()
        elif a == "hover":
            el = await self._find(step, need_visible=True)
            await self._mouse("mouseMoved", el["x"], el["y"])
        elif a in ("type", "clear"):
            await self._find(step, need_visible=True)
            await self.s.evaluate("(() => { const el = window.__psEl; el.focus(); if (el.select) el.select(); "
                                  "else document.execCommand('selectAll'); return true })()")
            text = str(step.get("text", "")) if a == "type" else ""
            if text:
                await self.s.send("Input.insertText", {"text": text})
            else:
                await self._key("Backspace", [])
        elif a == "select":
            await self._find(step, need_visible=True)
            await self.s.evaluate("(v => { const el = window.__psEl; el.value = v; "
                                  "el.dispatchEvent(new Event('input', {bubbles: true})); "
                                  "el.dispatchEvent(new Event('change', {bubbles: true})); return el.value === v })"
                                  f"({json.dumps(str(step.get('value', '')))})")
        elif a == "press":
            await self._key(step.get("key", ""), step.get("mods") or [])
            await self._settle()
        elif a == "scroll":
            await self.s.evaluate(f"window.scrollTo(0, {int(step.get('y', 0))}); true")
        elif a == "scroll_to":
            await self._find(step, need_visible=False, scroll=True)
        elif a == "read":
            await self._find(step, need_visible=False, scroll=False)
            return await self.s.evaluate("(window.__psEl.innerText ?? window.__psEl.value ?? '').trim()")
        elif a == "read_attr":
            await self._find(step, need_visible=False, scroll=False)
            return await self.s.evaluate(f"window.__psEl.getAttribute({json.dumps(step.get('attr', ''))})")
        elif a == "assert":
            await self._find(step, need_visible=False, scroll=False)
            want = str(step.get("text") or "")
            if want:
                got = await self.s.evaluate("(window.__psEl.innerText ?? window.__psEl.value ?? '')")
                if want not in (got or ""):
                    raise StepError(tr('Text "{want}" not found (is: {got})', want=want, got=repr(str(got)[:80])))
            return "ok"
        elif a == "eval":
            return await self.s.evaluate(str(step.get("script", "")), timeout=self.timeout + 5)
        else:
            raise StepError(tr("Unknown action: {name}", name=a))
        return None

    async def _settle(self) -> None:
        """After a click/key: give a triggered navigation the chance to start, then wait for load."""
        await asyncio.sleep(0.15)
        await self._wait_loaded()

    async def screenshot(self) -> str | None:
        try:
            return (await self.s.send("Page.captureScreenshot", {"format": "jpeg", "quality": 60}, timeout=5))["data"]
        except Exception:  # noqa: BLE001
            return None


# ---------- manager used by the API ----------
class Automation:
    def __init__(self, store: Store, port_getter: Callable[[], int], broadcast: Broadcast,
                 sessions_changed: Callable[[], Awaitable[None]]):
        self.store = store
        self.port_getter = port_getter
        self.broadcast = broadcast
        self.sessions_changed = sessions_changed
        self.mode = "idle"  # idle | recording | running
        self.script_id: int | None = None
        self.recorder: Recorder | None = None
        self.progress: dict | None = None
        self.error: str | None = None
        self._task: asyncio.Task | None = None
        self._stop = False

    def status(self) -> dict:
        return {"mode": self.mode, "script_id": self.script_id, "progress": self.progress, "error": self.error}

    async def _changed(self, **extra: Any) -> None:
        await self.broadcast({"type": "automation", "automation": self.status(), **extra})

    # --- recording ---
    async def start_recording(self, script_id: int) -> dict:
        if self.mode != "idle":
            raise RuntimeError(tr("Already running (recording or replay)"))
        script = self.store.get_script(script_id)
        if not script:
            raise KeyError(script_id)
        self.script_id = script_id
        self.error = None

        async def on_step(step: dict) -> None:
            s = self.store.get_script(script_id)
            if not s:
                return
            steps = s["steps"]
            # reloading the page you are on adds nothing
            if step["action"] == "goto" and steps and steps[-1].get("action") == "goto" and steps[-1].get("url") == step.get("url"):
                return
            # typing into the same field again replaces the previous value
            if (step["action"] == "type" and steps and steps[-1].get("action") == "type"
                    and steps[-1].get("selectors", [None])[0] == step.get("selectors", [None])[0]):
                steps[-1] = step
            else:
                steps.append(step)
            self.store.save_script(s["name"], steps, s["settings"], script_id)
            await self._changed(steps=steps)

        rec = Recorder(self.port_getter(), on_step)
        await rec.start(add_start_url=not script["steps"])
        self.recorder = rec
        self.mode = "recording"
        await self._changed()
        return self.status()

    async def stop_recording(self) -> dict:
        if self.recorder:
            await self.recorder.stop()
        self.recorder = None
        if self.mode == "recording":
            self.mode = "idle"
        await self._changed()
        return self.status()

    # --- replay ---
    async def start_run(self, script_id: int, cfg: dict) -> dict:
        if self.mode != "idle":
            raise RuntimeError(tr("Already running (recording or replay)"))
        script = self.store.get_script(script_id)
        if not script:
            raise KeyError(script_id)
        if not script["steps"]:
            raise RuntimeError(tr("The script has no steps"))
        cfg = {**DEFAULT_RUN, **(cfg or {})}
        page = await asyncio.to_thread(first_page, self.port_getter())  # fail early with a clear message
        self.mode = "running"
        self.script_id = script_id
        self.error = None
        self._stop = False
        run_id = self.store.create_run(script_id, cfg)
        self._task = asyncio.create_task(self._run(script, cfg, run_id, page))
        await self._changed()
        return self.status()

    async def stop_run(self) -> dict:
        self._stop = True
        return self.status()

    async def _run(self, script: dict, cfg: dict, run_id: int, page: dict) -> None:
        results: list[dict] = []
        status = "ok"
        prev_session = self.store.current_session_id
        session = None
        try:
            session = await CdpSession.open(page["webSocketDebuggerUrl"])
            await session.send("Page.enable")
            await session.send("Runtime.enable")
            player = Player(session, cfg)
            runs = max(1, int(cfg["repeat"]))
            steps = script["steps"]
            for r in range(runs):
                if self._stop:
                    status = "stopped"
                    break
                if r:
                    await asyncio.sleep(float(cfg["pause_ms"]) / 1000)
                sid = None
                if cfg["session_per_run"]:
                    sid = self.store.create_session(tr('Test "{name}" – run {r}/{n}', name=script['name'], r=r + 1, n=runs))
                    await self.sessions_changed()
                run = {"run": r + 1, "session_id": sid, "started": time.time(), "steps": [], "ok": True}
                results.append(run)
                for i, step in enumerate(steps):
                    if self._stop:
                        break
                    self.progress = {"run": r + 1, "runs": runs, "step": i + 1, "steps": len(steps), "run_id": run_id}
                    await self._changed()
                    t0 = time.time()
                    entry: dict[str, Any] = {"i": i + 1, "action": step.get("action"), "what": describe_step(step)}
                    try:
                        value = await player.run_step(step)
                        entry.update(ok=True, value=value)
                    except (StepError, CdpError) as e:
                        entry.update(ok=False, error=str(e), screenshot=await player.screenshot())
                        run["ok"] = False
                    entry["ms"] = round((time.time() - t0) * 1000)
                    run["steps"].append(entry)
                    self.store.update_run(run_id, results, "running")
                    if not entry["ok"] and cfg["stop_on_error"]:
                        break
                    await asyncio.sleep(float(cfg["step_delay_ms"]) / 1000)
                run["finished"] = time.time()
                if not run["ok"]:
                    status = "error"
                    if cfg["stop_on_error"]:
                        break
            if self._stop:
                status = "stopped"
        except Exception as e:  # noqa: BLE001
            log.exception("automation run failed")
            self.error = str(e)
            status = "error"
        finally:
            if session:
                await session.close()
            self.store.update_run(run_id, results, status, finished=True)
            if cfg.get("session_per_run"):
                self.store.set_current_session(prev_session)
                await self.sessions_changed()
            self.mode = "idle"
            self.progress = None
            await self._changed(run_finished=run_id)
