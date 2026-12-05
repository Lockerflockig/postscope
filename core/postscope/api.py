"""HTTP + WebSocket API for the UI."""
from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path
from urllib.parse import urlsplit
from typing import TYPE_CHECKING, Any

from fastapi import Body, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import browser
from .bodies import body_view
from .config import APP_NAME, VERSION
from .automation import DEFAULT_RUN, to_json, to_selenium, to_toml
from .cdp import CdpError
from . import har
from . import scenario
from . import replay
from .sequence import Sequence
from .export import RENDERERS, export
from .rules import DEFAULT_PARAMS, FIXED_PHASE, normalize_rule
from .netsim.profile import throttle_profile
from .throttle import PRESETS, custom_conditions
from .i18n import set_language, tr

log = logging.getLogger("postscope")

if TYPE_CHECKING:
    from .main import Core

ALLOWED_ORIGINS = [
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]
# Host header values the API answers to. Anything else is refused: a website that points its
# own name at 127.0.0.1 (DNS rebinding) would otherwise count as same-origin and could read
# captured traffic or change settings.
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "tauri.localhost"}


def _host_name(host_header: str) -> str:
    """Host header without the port ("[::1]:8081" -> "[::1]")."""
    h = host_header.strip().lower()
    if h.startswith("["):
        return h.split("]", 1)[0] + "]"
    return h.rsplit(":", 1)[0] if ":" in h else h


class Hub:
    """Keeps track of connected UI websockets."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()

    async def broadcast(self, msg: dict) -> None:
        if not self.clients:
            return
        text = json.dumps(msg)
        dead = []
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:  # noqa: BLE001 - client went away
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)


def create_app(core: "Core", ui_dir: Path | None) -> FastAPI:
    app = FastAPI(title=APP_NAME, version=VERSION, docs_url=None, redoc_url=None)
    api_port = core.config["api_port"]
    origins = ALLOWED_ORIGINS + [f"http://127.0.0.1:{api_port}", f"http://localhost:{api_port}"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if _host_name(request.headers.get("host", "")) not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "unknown host"}, status_code=403)
        # Websites in the test browser can reach 127.0.0.1. Mutating calls must
        # carry a custom header, which forces a CORS preflight that foreign origins fail.
        if request.url.path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS"):
            if request.headers.get("x-postscope") != "1":
                return JSONResponse({"detail": "missing X-PostScope header"}, status_code=403)
        return await call_next(request)

    store = core.store
    cfg = core.config
    # Routes that touch the store, rules, intercepts etc. are `async def`: they then run on the
    # event loop thread like the proxy hooks. Plain `def` routes run in a worker thread; only
    # use that for work that blocks (subprocesses, DNS) and touches no shared state.

    # ---------- status ----------
    @app.get("/api/status")
    async def status() -> dict:
        ca_pem, _ = browser.ca_paths(core.confdir)
        return {
            "app": APP_NAME,
            "version": VERSION,
            "proxy_port": cfg["proxy_port"],
            "api_port": cfg["api_port"],
            "proxy_running": core.proxy_running,
            "proxy_error": core.proxy_error,
            "upstream_proxy": cfg["upstream_proxy"] or None,
            "current_session_id": store.current_session_id,
            "capture_enabled": cfg["capture"]["enabled"],
            "direct": core.direct_capture.status(),
            "data_dir": str(core.data_dir),
            "ca_available": ca_pem.exists(),
        }

    # ---------- settings ----------
    @app.get("/api/settings")
    async def get_settings() -> dict:
        return cfg.values

    @app.put("/api/settings")
    async def put_settings(values: dict = Body(...)) -> dict:
        if "upstream_proxy" in values:
            values["upstream_proxy"] = up = str(values.get("upstream_proxy") or "").strip().rstrip("/")
            if up:
                sp = urlsplit(up)
                if sp.scheme not in ("http", "https") or not sp.hostname or not sp.port:
                    raise HTTPException(400, tr("Upstream proxy must look like http://proxy.example.com:3128"))
                if sp.username or sp.password or sp.path or sp.query:
                    raise HTTPException(400, tr("Enter the upstream proxy without user name, password or path; credentials go into the separate field"))
        if "upstream_auth" in values:
            ua = str(values.get("upstream_auth") or "")
            if ua and ":" not in ua:
                raise HTTPException(400, tr("Proxy credentials must be user:password"))
        old_proxy = cfg["proxy_port"]
        old_api = cfg["api_port"]
        cfg.update(values)
        set_language(cfg["ui"].get("language"))
        notes = []
        if cfg["proxy_port"] != old_proxy:
            try:
                core.set_proxy_port(cfg["proxy_port"])
                notes.append(tr("Proxy port applied"))
            except Exception as e:  # noqa: BLE001
                notes.append(tr("Proxy port could not be set: {err}", err=e))
        core.apply_runtime_options()
        if cfg["api_port"] != old_api:
            notes.append(tr("API port takes effect after restarting the app"))
        if "throttle" in values and core.throttle.preset != "off":
            # custom values or packet mode changed: apply the active preset again
            try:
                await put_throttle({"preset": core.throttle.preset})
            except HTTPException as e:
                notes.append(str(e.detail))
        refreshed = store.refresh_fingerprints(cfg["repeat"])
        await core.hub.broadcast({"type": "settings", "settings": cfg.values})
        if refreshed:
            await core.hub.broadcast({"type": "flows_changed"})
        return {"settings": cfg.values, "notes": notes}

    @app.post("/api/capture/toggle")
    async def toggle_capture(payload: dict = Body(default={})) -> dict:
        enabled = payload.get("enabled")
        if enabled is None:
            enabled = not cfg["capture"]["enabled"]
        cfg.update({"capture": {"enabled": bool(enabled)}})
        await core.hub.broadcast({"type": "settings", "settings": cfg.values})
        return {"enabled": cfg["capture"]["enabled"]}

    # ---------- sessions ----------
    @app.get("/api/sessions")
    async def sessions() -> dict:
        return {"sessions": store.list_sessions(), "current": store.current_session_id}

    @app.post("/api/sessions")
    async def new_session(payload: dict = Body(default={})) -> dict:
        sid = store.create_session(payload.get("name"))
        await core.hub.broadcast({"type": "sessions"})
        return {"id": sid}

    @app.post("/api/sessions/{sid}/activate")
    async def activate_session(sid: int) -> dict:
        store.set_current_session(sid)
        await core.hub.broadcast({"type": "sessions"})
        return {"current": sid}

    @app.patch("/api/sessions/{sid}")
    async def patch_session(sid: int, payload: dict = Body(...)) -> dict:
        store.rename_session(sid, payload.get("name"), payload.get("note"))
        await core.hub.broadcast({"type": "sessions"})
        return {"ok": True}

    @app.delete("/api/sessions/{sid}")
    async def delete_session(sid: int) -> dict:
        store.delete_session(sid)
        await core.hub.broadcast({"type": "sessions"})
        return {"ok": True}

    @app.delete("/api/sessions/{sid}/flows")
    async def clear_session(sid: int) -> dict:
        store.clear_session(sid)
        await core.hub.broadcast({"type": "sessions"})
        return {"ok": True}

    # ---------- flows ----------
    @app.get("/api/flows")
    async def flows(session_id: int | None = None) -> dict:
        return {"flows": store.list_flows(session_id)}

    @app.get("/api/flows/search")
    async def search_flows(session_id: int, q: str = "") -> dict:
        try:
            hits = store.search_flows(session_id, q)
        except re.error as e:
            raise HTTPException(400, tr("Invalid regular expression: {err}", err=e)) from e
        return {"hits": {str(k): v for k, v in hits.items()}}

    @app.get("/api/flows/{fid}")
    async def flow(fid: int) -> dict[str, Any]:
        f = store.get_flow(fid)
        if not f:
            raise HTTPException(404, tr("Flow not found"))
        req_body = f.pop("req_body")
        resp_body = f.pop("resp_body")
        f["request_body"] = body_view(req_body, f["req_ctype"], bool(f["req_truncated"]))
        orig = f.pop("original") or {}
        f["original"] = {}
        for part, o in orig.items():
            raw = base64.b64decode(o.pop("body_b64", "") or "")
            f["original"][part] = {**o, "body": body_view(raw, o.get("ctype", ""))}
        if f["kind"] == "ws":
            f["response_body"] = {"kind": "empty"}
        elif f["status"] is None and f["error"] is None:
            f["response_body"] = {"kind": "pending"}
        else:
            f["response_body"] = body_view(resp_body, f["resp_ctype"] or "", bool(f["resp_truncated"]))
        return f

    @app.patch("/api/flows/{fid}")
    async def patch_flow(fid: int, payload: dict = Body(...)) -> dict:
        if not store.get_flow(fid):
            raise HTTPException(404, tr("Flow not found"))
        if "comment" in payload:
            store.set_comment(fid, str(payload["comment"] or ""))
        summary = store.get_summary(fid)
        await core.hub.broadcast({"type": "flow", "flow": summary})
        return summary

    @app.put("/api/flows/{fid}/baseline")
    async def set_baseline(fid: int) -> dict:
        try:
            store.set_baseline(fid)
        except KeyError as e:
            raise HTTPException(404, tr("Flow not found")) from e
        await core.hub.broadcast({"type": "flows_changed"})
        return {"ok": True}

    @app.delete("/api/flows/{fid}/baseline")
    async def clear_baseline(fid: int) -> dict:
        store.clear_baseline(fid)
        await core.hub.broadcast({"type": "flows_changed"})
        return {"ok": True}

    @app.post("/api/sessions/import-har")
    async def import_har_file(payload: dict = Body(...)) -> dict:
        name = (payload.get("name") or "").strip() or "HAR"
        try:
            sid, n = har.import_har(store, payload.get("har") or {}, name, cfg["repeat"])
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        await core.hub.broadcast({"type": "sessions"})
        return {"session_id": sid, "count": n}

    @app.post("/api/export")
    async def export_report(payload: dict = Body(...)) -> Response:
        fmt = payload.get("format", "html")
        if fmt not in RENDERERS and fmt != "har":
            raise HTTPException(400, tr("Unknown format: {fmt}", fmt=fmt))
        try:
            ids = [int(i) for i in payload.get("flow_ids", [])]
        except (TypeError, ValueError) as e:
            raise HTTPException(400, tr("No requests selected")) from e
        if not ids:
            raise HTTPException(400, tr("No requests selected"))
        mask = {h.lower() for h in cfg["ui"]["mask_list"]} if payload.get("mask", True) else None
        if fmt == "har":
            return Response(content=har.dumps(har.export_har(store, ids, mask)), media_type="application/json")
        content, media, ext = export(store, VERSION, ids, fmt, payload.get("title", ""), payload.get("comment", ""),
                                     payload.get("fields"), mask, cfg["ui"])
        return Response(content=content, media_type=media, headers={"X-Export-Ext": ext})

    @app.post("/api/flows/{fid}/resend")
    async def resend(fid: int, payload: dict = Body(default={})) -> dict:
        f = store.get_flow(fid)
        if not f:
            raise HTTPException(404)
        if f["kind"] == "ws":
            raise HTTPException(400, tr("WebSocket messages can't be resent"))
        edits = payload.get("edits")
        if f["req_truncated"] and not (edits and (edits.get("body") is not None or edits.get("body_b64") is not None)):
            raise HTTPException(400, tr("The request body was stored truncated, it can't be resent unchanged"))
        try:
            return await replay.resend(f, edits, payload.get("count", 1), payload.get("interval_ms", 0))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.get("/api/flows/{fid}/history")
    async def history(fid: int) -> dict:
        f = store.get_flow(fid)
        if not f:
            raise HTTPException(404, tr("Flow not found"))
        return {"history": store.endpoint_history(f["endpoint"], f["ts"])}

    @app.get("/api/flows/{fid}/raw/{part}")
    async def raw(fid: int, part: str) -> Response:
        f = store.get_flow(fid)
        if not f or part not in ("request", "response"):
            raise HTTPException(404)
        data = f["req_body"] if part == "request" else f["resp_body"]
        ctype = f["req_ctype"] if part == "request" else f["resp_ctype"]
        return Response(content=data or b"", media_type=ctype or "application/octet-stream")

    # ---------- rules ----------
    async def rules_changed() -> dict:
        core.rules.reload()
        rules = store.list_rules()
        await core.hub.broadcast({"type": "rules", "rules": rules})
        return {"rules": rules}

    @app.get("/api/rules")
    async def get_rules() -> dict:
        return {"rules": store.list_rules(), "defaults": DEFAULT_PARAMS, "fixed_phase": FIXED_PHASE}

    @app.post("/api/rules")
    async def create_rule(payload: dict = Body(...)) -> dict:
        try:
            store.save_rule(normalize_rule(payload))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return await rules_changed()

    @app.put("/api/rules/{rid}")
    async def update_rule(rid: int, payload: dict = Body(...)) -> dict:
        try:
            store.save_rule(normalize_rule(payload), rid)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, tr("Rule not found")) from e
        return await rules_changed()

    @app.delete("/api/rules/{rid}")
    async def delete_rule(rid: int) -> dict:
        store.delete_rule(rid)
        return await rules_changed()

    @app.post("/api/rules/order")
    async def order_rules(payload: dict = Body(...)) -> dict:
        store.order_rules([int(i) for i in payload.get("ids", [])])
        return await rules_changed()

    # ---------- intercept ----------
    @app.get("/api/intercepts")
    async def intercepts() -> dict:
        return {"intercepts": core.interceptor.list()}

    @app.post("/api/intercepts/release-all")
    async def release_all() -> dict:
        core.interceptor.release_all()
        return {"ok": True}

    @app.post("/api/intercepts/{pid}")
    async def decide(pid: int, payload: dict = Body(...)) -> dict:
        decision = payload.get("decision")
        if decision not in ("resume", "drop"):
            raise HTTPException(400, tr("decision must be resume or drop"))
        if not core.interceptor.decide(pid, decision, payload.get("edits")):
            raise HTTPException(404, tr("No longer held (timeout or already decided)"))
        return {"ok": True}

    # ---------- network presets (Chromium via CDP, or packet simulation on Linux) ----------
    @app.get("/api/throttle")
    async def get_throttle() -> dict:
        return core.throttle.status()

    async def _leave_packet_mode() -> None:
        """Preset ran as packet simulation: bring back the profile that ran before, or stop."""
        th = core.throttle
        before = th.netsim_before
        th.backend, th.netem_profile, th.netsim_before = "cdp", None, None
        try:
            if before:
                await core.netsim.apply(before)
            elif core.netsim.running:
                await core.netsim.stop()
        except RuntimeError as e:
            log.warning("packet simulation could not be restored: %s", e)

    @app.put("/api/throttle")
    async def put_throttle(payload: dict = Body(...)) -> dict:
        preset = payload.get("preset", "off")
        if preset not in ("off", "custom") and preset not in PRESETS:
            raise HTTPException(400, tr("Unknown profile: {name}", name=preset))
        th = core.throttle
        packet = preset != "off" and bool(cfg["throttle"].get("packet_level")) and not core.netsim.missing()
        if th.backend == "netem" and not packet:
            await _leave_packet_mode()
        if packet:
            profile = throttle_profile(preset, cfg["throttle"])
            if th.backend != "netem":
                th.netsim_before = core.netsim.profile if core.netsim.running else None
            # recorded first: the netsim change notification compares against it
            th.backend, th.netem_profile = "netem", profile
            try:
                await core.netsim.apply(profile)
                return await th.set_packet(preset, profile)
            except RuntimeError as e:
                # password prompt cancelled, tc failed …: the preset still runs, via Chromium
                th.backend, th.netem_profile, th.netsim_before = "cdp", None, None
                fallback = tr("Packet level not possible ({err}), the preset runs as Chromium throttling.", err=e)
                log.warning("%s", fallback)
                await _cdp_throttle(preset)
                th.notice = fallback
                await th._changed()
                return th.status()
        return await _cdp_throttle(preset)

    async def _cdp_throttle(preset: str) -> dict:
        th = core.throttle
        if preset == "off":
            conditions = None
        elif preset == "custom":
            conditions = custom_conditions(cfg["throttle"])
        else:
            conditions = PRESETS[preset]
        return await th.set(preset, conditions)

    # ---------- other devices in the local network ----------
    @app.get("/api/lan")
    def lan_info() -> dict:
        from .lan import local_addresses
        return {"enabled": bool(cfg["lan_access"]), "addresses": local_addresses(), "port": cfg["proxy_port"],
                "cert_url": "http://mitm.it"}

    # ---------- scenarios: rules + portable settings + profiles + tests in one file ----------
    @app.post("/api/scenario/export")
    async def scenario_export(payload: dict = Body(...)) -> Response:
        parts = [p for p in (payload.get("parts") or scenario.PARTS) if p in scenario.PARTS]
        netsim_profile = core.netsim.profile or core.netsim.draft
        data = scenario.build(
            name=str(payload.get("name") or "").strip(), note=str(payload.get("note") or ""), parts=parts,
            rules=store.list_rules(), settings=cfg.values, netsim_profile=netsim_profile,
            throttle_preset=core.throttle.preset, scripts=store.list_scripts(),
        )
        return Response(content=json.dumps(data, ensure_ascii=False, indent=2).encode(), media_type="application/json")

    @app.post("/api/scenario/preview")
    def scenario_preview(payload: dict = Body(...)) -> dict:
        try:
            return scenario.summary(scenario.parse(payload.get("scenario")))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/scenario/import")
    async def scenario_import(payload: dict = Body(...)) -> dict:
        try:
            parsed = scenario.parse(payload.get("scenario"))
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        parts = set(payload.get("parts") or [])
        mode = payload.get("rules_mode", "add")
        notes: list[str] = [m for part, m in parsed["problems"] if part in parts]
        done: list[str] = []

        if "rules" in parts and "rules" in parsed:
            existing = store.list_rules()
            if mode == "replace":
                for r in existing:
                    store.delete_rule(r["id"])
                existing = []
            by_name = {r["name"]: r["id"] for r in existing}
            for r in parsed["rules"]:
                store.save_rule(r, by_name.get(r["name"]))
            await rules_changed()
            done.append(tr("{n} rules", n=len(parsed["rules"])))

        if "settings" in parts and parsed.get("settings"):
            r = await put_settings(parsed["settings"])
            notes += r["notes"]
            done.append(tr("settings"))

        if "netsim" in parts and parsed.get("netsim"):
            core.netsim.draft = parsed["netsim"]
            await core.netsim.changed()
            done.append(tr("packet simulation profile"))
            notes.append(tr("Packet simulation: the profile is loaded in the dialog, start it there (needs root)."))

        packet_start = (cfg["throttle"].get("packet_level") and not core.netsim.missing()
                        and not core.netsim.running and parsed.get("throttle") != "off")
        if "throttle" in parts and parsed.get("throttle") and packet_start:
            # packet mode would start the root helper: never automatically on import
            notes.append(tr("Network preset {name} not applied: packet mode needs root, choose it in the top bar.",
                            name=parsed["throttle"]))
        elif "throttle" in parts and parsed.get("throttle"):
            try:
                await put_throttle({"preset": parsed["throttle"]})
                done.append(tr("browser throttling"))
            except Exception as e:  # noqa: BLE001  (no browser with DevTools port etc.)
                notes.append(tr("Browser throttling not applied: {err}", err=getattr(e, "detail", e)))

        if "tests" in parts and parsed.get("tests"):
            by_name = {s["name"]: s["id"] for s in store.list_scripts()}
            for s in parsed["tests"]:
                store.save_script(s["name"], s["steps"], {**DEFAULT_RUN, **s["settings"]}, by_name.get(s["name"]))
            await _scripts_changed()
            done.append(tr("{n} tests", n=len(parsed["tests"])))

        return {"done": done, "notes": notes}

    # ---------- scenario sequence (play several scenarios one after another) ----------
    seq = Sequence(core, put_settings, lambda preset: put_throttle({"preset": preset}), rules_changed)
    core.sequence = seq

    async def _seq(coro) -> dict:
        try:
            res = await coro
        except (RuntimeError, ValueError) as e:
            raise HTTPException(409 if isinstance(e, RuntimeError) else 400, str(e)) from e
        await seq.changed()
        return res

    @app.get("/api/sequence")
    async def sequence_status() -> dict:
        return seq.status()

    @app.put("/api/sequence")
    async def sequence_load(payload: dict = Body(...)) -> dict:
        async def load():
            return seq.load(payload.get("items") or [], bool(payload.get("use_settings")))
        return await _seq(load())

    @app.post("/api/sequence/start")
    async def sequence_start(payload: dict = Body(default={})) -> dict:
        return await _seq(seq.start(int(payload.get("index") or 0), payload.get("auto"), payload.get("use_settings")))

    @app.post("/api/sequence/next")
    async def sequence_next() -> dict:
        return await _seq(seq.next())

    @app.post("/api/sequence/goto")
    async def sequence_goto(payload: dict = Body(...)) -> dict:
        return await _seq(seq.goto(int(payload.get("index", -1))))

    @app.post("/api/sequence/stop")
    async def sequence_stop() -> dict:
        return await _seq(seq.stop())

    # ---------- packet simulation (Linux tc netem via root helper) ----------
    @app.get("/api/netsim")
    async def netsim_status() -> dict:
        return core.netsim.status()

    @app.put("/api/netsim")
    async def netsim_apply(payload: dict = Body(...)) -> dict:
        try:
            return await core.netsim.apply(payload.get("profile") or {})
        except RuntimeError as e:
            raise HTTPException(409, str(e)) from e

    @app.delete("/api/netsim")
    async def netsim_stop() -> dict:
        return await core.netsim.stop()

    # ---------- test automation (record + replay via CDP) ----------
    def _script_or_404(sid: int) -> dict:
        s = store.get_script(sid)
        if not s:
            raise HTTPException(404, tr("Test not found"))
        return s

    async def _scripts_changed() -> dict:
        scripts = store.list_scripts()
        await core.hub.broadcast({"type": "automation_scripts", "scripts": scripts})
        return {"scripts": scripts}

    @app.get("/api/automation")
    async def automation_status() -> dict:
        return {"status": core.automation.status(), "scripts": store.list_scripts(), "defaults": DEFAULT_RUN}

    @app.post("/api/automation/scripts")
    async def create_script(payload: dict = Body(...)) -> dict:
        data = payload.get("import") or {}
        if data and data.get("postscope_test") != 1:
            raise HTTPException(400, tr("Not a PostScope test file (JSON export)"))
        name = (payload.get("name") or data.get("name") or tr("New test")).strip()
        sid = store.save_script(name, data.get("steps") or payload.get("steps") or [],
                                {**DEFAULT_RUN, **(data.get("settings") or payload.get("settings") or {})})
        return {**await _scripts_changed(), "id": sid}

    @app.put("/api/automation/scripts/{sid}")
    async def update_script(sid: int, payload: dict = Body(...)) -> dict:
        s = _script_or_404(sid)
        store.save_script((payload.get("name") or s["name"]).strip(), payload.get("steps", s["steps"]),
                          {**s["settings"], **(payload.get("settings") or {})}, sid)
        return await _scripts_changed()

    @app.delete("/api/automation/scripts/{sid}")
    async def delete_script(sid: int) -> dict:
        if core.automation.mode != "idle" and core.automation.script_id == sid:
            raise HTTPException(409, tr("Test is running"))
        store.delete_script(sid)
        return await _scripts_changed()

    @app.post("/api/automation/scripts/{sid}/record")
    async def start_recording(sid: int) -> dict:
        _script_or_404(sid)
        try:
            return await core.automation.start_recording(sid)
        except (RuntimeError, CdpError) as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/automation/record/stop")
    async def stop_recording() -> dict:
        r = await core.automation.stop_recording()
        await _scripts_changed()
        return r

    @app.post("/api/automation/scripts/{sid}/run")
    async def start_run(sid: int, payload: dict = Body(default={})) -> dict:
        s = _script_or_404(sid)
        run_cfg = {**DEFAULT_RUN, **s["settings"], **(payload or {})}
        store.save_script(s["name"], s["steps"], run_cfg, sid)  # remember the last used settings
        try:
            return await core.automation.start_run(sid, run_cfg)
        except (RuntimeError, CdpError) as e:
            raise HTTPException(409, str(e)) from e

    @app.post("/api/automation/stop")
    async def stop_run() -> dict:
        return await core.automation.stop_run()

    @app.get("/api/automation/scripts/{sid}/runs")
    async def script_runs(sid: int) -> dict:
        return {"runs": store.list_runs(sid)}

    @app.get("/api/automation/scripts/{sid}/export")
    async def export_script(sid: int, format: str = "json") -> Response:
        s = _script_or_404(sid)
        run_cfg = {**DEFAULT_RUN, **s["settings"]}
        if format == "selenium":
            ca_pem, _ = browser.ca_paths(core.confdir)
            spki = browser.spki_hash(ca_pem) if ca_pem.exists() else None
            return Response(to_selenium(s, run_cfg, int(cfg["proxy_port"]), spki),
                            media_type="text/x-python; charset=utf-8")
        if format == "toml":
            return Response(to_toml(s, run_cfg), media_type="application/toml; charset=utf-8")
        if format == "json":
            return Response(to_json(s, run_cfg), media_type="application/json")
        raise HTTPException(400, tr("Unknown format: {fmt}", fmt=format))

    # ---------- browser ----------
    @app.get("/api/browser/detect")
    def detect() -> dict:
        return {"chromium": browser.detect("chromium"), "firefox": browser.detect("firefox")}

    @app.post("/api/browser/launch")
    async def launch() -> dict:
        try:
            info = browser.launch(cfg["browser"], core.data_dir, core.confdir, cfg["proxy_port"])
        except (RuntimeError, OSError) as e:
            raise HTTPException(400, str(e)) from e
        if info.get("mode") == "direct":
            # started by the core: in the shaped cgroup already when the simulation runs; make sure
            # (also remembered for a simulation started later)
            await core.netsim.adopt_browser(info.get("pid"))
            core.direct_capture.wake(True, info.get("deferred_url"))
        else:
            core.direct_capture.wake(False)  # recorded by the proxy
        return info

    @app.get("/api/ca.pem")
    def ca_pem() -> FileResponse:
        pem, _ = browser.ca_paths(core.confdir)
        if not pem.exists():
            raise HTTPException(404, tr("CA not created yet"))
        return FileResponse(pem, filename="postscope-mitmproxy-ca.pem")

    # ---------- websocket ----------
    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        origin = websocket.headers.get("origin")
        if (origin and origin not in origins) or _host_name(websocket.headers.get("host", "")) not in ALLOWED_HOSTS:
            await websocket.close(code=1008)
            return
        await websocket.accept()
        core.hub.clients.add(websocket)
        try:
            while True:
                await websocket.receive_text()  # the UI sends nothing; this keeps the connection open
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            core.hub.clients.discard(websocket)

    # ---------- static UI (headless mode) ----------
    if ui_dir and (ui_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(ui_dir), html=True), name="ui")

    return app
