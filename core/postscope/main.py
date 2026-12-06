"""Entry point: runs mitmproxy and the API server in one asyncio loop."""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import threading
from pathlib import Path

import uvicorn
from mitmproxy.options import Options
from mitmproxy.tools.dump import DumpMaster

from .api import Hub, create_app
from .automation import Automation
from .capture import Capture
from .config import APP_NAME, VERSION, Config, default_data_dir
from .i18n import set_language
from .netsim import NetSim
from .netsim.manager import HostRouting
from .direct import DirectCapture
from .intercept import Interceptor
from .lan import LanGuard
from .rules import Rules
from .store import Store
from .throttle import Throttle

log = logging.getLogger("postscope")


class Core:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.confdir = data_dir / "mitmproxy"
        self.config = Config(data_dir)
        set_language(self.config["ui"].get("language"))
        self.store = Store(data_dir / "postscope.sqlite")
        self.store.refresh_fingerprints(self.config["repeat"])
        self.hub = Hub()
        self.interceptor = Interceptor(self.hub.broadcast)
        self.rules = Rules(self.store, self.config, self.interceptor, self.hub.broadcast)
        self.automation = Automation(self.store, lambda: int(self.config["browser"].get("cdp_port") or 0),
                                     self.hub.broadcast, lambda: self.hub.broadcast({"type": "sessions"}))
        self.netsim = NetSim(self.hub.broadcast)
        self.throttle = Throttle(lambda: int(self.config["browser"].get("cdp_port") or 0), self.hub.broadcast)
        self.netsim.on_changed = self._netsim_changed
        # PostScope's own listening ports are never shaped on lo (browser -> proxy, core -> DevTools)
        self.netsim.own_ports = lambda: [int(self.config["proxy_port"]), int(self.config["api_port"]),
                                         int(self.config["browser"].get("cdp_port") or 0)]
        self.direct_capture = DirectCapture(self.config, self.store, self.hub.broadcast)
        self.direct_capture.rules = self.rules
        self.rules.on_change = self.direct_capture.rules_changed
        self.rules.stream_limit = self.stream_limit
        self.rules.stream_requests = self.stream_request_limit
        self.rules.on_offline = self.throttle.offline_for
        self.rules.on_latency = self._switch_latency
        self.master: DumpMaster | None = None
        self.proxy_running = False
        self.proxy_error: str | None = None

    def stream_limit(self) -> int | None:
        """Response size (bytes) above which responses are passed through while they arrive;
        None = buffer everything (config "streaming")."""
        st = self.config["streaming"]
        if not st.get("responses"):
            return None
        try:
            return max(0, int(float(st.get("responses_min_kb") or 0) * 1024))
        except (TypeError, ValueError):
            return 0

    def stream_request_limit(self) -> int | None:
        """Upload size (bytes) above which uploads are passed through; None = buffer all."""
        st = self.config["streaming"]
        if not st.get("requests"):
            return None
        try:
            return max(0, int(float(st.get("requests_min_kb") or 0) * 1024))
        except (TypeError, ValueError):
            return 64 * 1024

    async def _netsim_changed(self) -> None:
        """The network presets in packet mode end when their netem profile is replaced or stopped
        (packet simulation dialog, scenario sequence, helper gone)."""
        th = self.throttle
        if th.backend == "netem" and (not self.netsim.running or self.netsim.profile != th.netem_profile):
            if not self.netsim.starting:
                await th.set_packet("off", None)

    async def _switch_latency(self, ms: float) -> None:
        """Network switch rule: the new network has another latency. Changes the running packet
        simulation profile, otherwise the Chromium throttling; without either nothing happens."""
        try:
            if self.netsim.running and self.netsim.profile:
                await self.netsim.apply({**self.netsim.profile, "latency_ms": ms})
            elif self.throttle.conditions is not None and self.throttle.backend == "cdp":
                await self.throttle.set(self.throttle.preset, {**self.throttle.conditions, "latency": ms})
        except Exception:  # noqa: BLE001 - a failed switch must not break the proxy
            log.exception("network switch: latency change failed")

    def proxy_mode(self, port: int | None = None) -> str:
        """mitmproxy mode spec: regular, or upstream (corporate proxy) when configured."""
        port = port or self.config["proxy_port"]
        upstream = str(self.config["upstream_proxy"] or "").strip()
        listen = f"0.0.0.0:{port}" if self.config["lan_access"] else str(port)
        return f"upstream:{upstream}@{listen}" if upstream else f"regular@{listen}"

    def set_proxy_port(self, port: int) -> None:
        if self.master:
            # Changing "mode" makes mitmproxy rebind its listeners at runtime
            self.master.options.update(mode=[self.proxy_mode(port)])

    def apply_runtime_options(self) -> None:
        if self.master:
            opts = {"ssl_insecure": bool(self.config["upstream_insecure"])}
            mode = [self.proxy_mode()]
            if list(self.master.options.mode) != mode:
                opts["mode"] = mode
            if "upstream_auth" in self.master.options:
                opts["upstream_auth"] = str(self.config["upstream_auth"] or "") or None
            self.master.options.update(**opts)

    async def run(self, ui_dir: Path | None, watch_stdin: bool) -> None:
        opts = Options(
            listen_host="127.0.0.1",
            mode=[self.proxy_mode()],
            confdir=str(self.confdir),
            ssl_insecure=bool(self.config["upstream_insecure"]),
        )
        self.master = DumpMaster(opts, with_termlog=False, with_dumper=False)
        if self.config["upstream_auth"] and "upstream_auth" in self.master.options:
            self.master.options.update(upstream_auth=self.config["upstream_auth"])
        if "store_streamed_bodies" in self.master.options:
            # streamed responses (packet simulation) are still recorded
            self.master.options.update(store_streamed_bodies=True)
        # LAN guard first (drops foreign clients), then rules: captured flows show the
        # manipulated result and which rules fired
        self.master.addons.add(LanGuard(self.config))
        self.master.addons.add(HostRouting(self.netsim))  # host entries of the packet simulation
        self.master.addons.add(self.rules)
        capture = Capture(self.config, self.store, self.hub.broadcast)
        self.rules.capture_now = capture.request
        self.master.addons.add(capture)

        app = create_app(self, ui_dir)
        server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=self.config["api_port"], log_level="warning")
        )

        loop = asyncio.get_running_loop()
        self.direct_capture.start()  # records a browser started in direct mode (DevTools)
        if watch_stdin:
            # Started as Tauri sidecar: exit when the parent closes our stdin
            def watch():
                try:
                    while sys.stdin.readline():
                        pass
                except Exception:  # noqa: BLE001
                    pass
                loop.call_soon_threadsafe(lambda: setattr(server, "should_exit", True))

            threading.Thread(target=watch, daemon=True).start()

        async def run_proxy():
            try:
                self.proxy_running = True
                await self.master.run()
            except Exception as e:  # noqa: BLE001
                self.proxy_error = str(e)
                log.error("proxy failed: %s", e)
            finally:
                self.proxy_running = False

        proxy_task = asyncio.create_task(run_proxy())
        print(
            f"{APP_NAME} {VERSION} | proxy 127.0.0.1:{self.config['proxy_port']} | "
            f"api http://127.0.0.1:{self.config['api_port']} | data {self.data_dir}",
            flush=True,
        )
        try:
            await server.serve()
        finally:
            self.master.shutdown()
            try:
                await asyncio.wait_for(proxy_task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="postscope-core", description=f"{APP_NAME} core (proxy + API)")
    p.add_argument("--data-dir", type=Path, default=None, help="data directory (config, database, certificates)")
    p.add_argument("--ui-dir", type=Path, default=None, help="serve the built UI from this folder (headless mode)")
    p.add_argument("--proxy-port", type=int, default=None)
    p.add_argument("--api-port", type=int, default=None)
    p.add_argument("--watch-stdin", action="store_true", help="exit when stdin is closed (sidecar of the desktop app)")
    # internal: root helper for the packet simulation (started via pkexec by the core itself)
    p.add_argument("--netem-helper", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--ctl-port", type=int, help=argparse.SUPPRESS)
    p.add_argument("--token", help=argparse.SUPPRESS)
    p.add_argument("--pid", type=int, help=argparse.SUPPRESS)
    p.add_argument("--dry-run", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args(argv)

    if args.netem_helper:
        from .netsim.helper import helper_main

        sys.exit(helper_main(args.ctl_port, args.token, args.pid, args.dry_run))

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("mitmproxy.proxy.server").setLevel(logging.WARNING)
    core = Core(args.data_dir or default_data_dir())
    if args.proxy_port:
        core.config.set_temporary("proxy_port", args.proxy_port)
    if args.api_port:
        core.config.set_temporary("api_port", args.api_port)

    ui_dir = args.ui_dir
    if ui_dir is None:
        # Bundled UI inside the PyInstaller binary
        bundled = Path(getattr(sys, "_MEIPASS", "")) / "ui"
        if bundled.is_dir():
            ui_dir = bundled

    try:
        asyncio.run(core.run(ui_dir, args.watch_stdin))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
