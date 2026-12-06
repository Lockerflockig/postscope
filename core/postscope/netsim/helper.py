"""Root helper for the packet simulation (started by the core via pkexec).

It connects back to the core (127.0.0.1:<port>, authenticated with a one-time token) and only
accepts these commands, one JSON object per line:
  {"cmd": "apply", "profile": {...}}   set up or change the simulation
  {"cmd": "stop"}                      remove everything and exit
  {"cmd": "host_ip", "slot": i, "ip": "..."}  route the core's traffic to/from that address through
                                       the band of host entry i (reply {"ok": bool})
  {"cmd": "adopt", "pid": n}           move a process the core started (browser in direct mode)
                                       and its children into the shaped cgroup (reply {"ok", "moved"})
apply may carry "own_ports": PostScope's listening ports, never shaped on lo.
With "dns" in the profile it runs a small resolver (dns.py) and redirects the cgroup's DNS to it;
apply then answers with "dns": {"active", "bypass"} and it reports {"event": "dns", "stats": {...}}
at most once a second while queries come in.
It schedules the outages itself and reports {"event": "outage", "active": bool, "seconds": s}.
With a trace or drift in the profile it changes the qdiscs every step and reports the current
values at most once a second: {"event": "values", "values": {rate_kbit, rate_up_kbit, latency_ms, loss_pct}}.
With a radio wake-up in the profile it polls the netem packet counters and reports state changes:
{"event": "radio", "asleep": bool} (asleep also while the wake-up runs).
When the connection to the core closes (PostScope quit or crashed) it cleans up and exits.
--dry-run prints the commands instead of running them (tests without root).
"""
from __future__ import annotations

import json
import logging
import os
import random
import select
import signal
import socket
import subprocess
import sys
import time

from ..i18n import set_language
from .dns import Resolver, nss_bypass
from .linux import LinuxNetem, default_runner
from .profile import Dynamics, Radio, has_outages, normalize, outage_duration

log = logging.getLogger("postscope.netsim.helper")
REPORT_EVERY_S = 1.0
RADIO_POLL_S = 0.1


def _dry_runner(cmd, stdin=None, check=True):
    if cmd[:3] == ["tc", "-s", "-j"]:
        # tests feed fake packet counters through a file (radio wake-up)
        path = os.environ.get("POSTSCOPE_NETSIM_DRY_PACKETS")
        try:
            with open(path, encoding="utf-8") as fh:
                n = int(fh.read().strip() or 0)
        except (OSError, TypeError, ValueError):
            n = 0
        return subprocess.CompletedProcess(cmd, 0, json.dumps([{"kind": "netem", "handle": "40:", "packets": n}]), "")
    print("DRY", " ".join(cmd), ("<<" + stdin.replace("\n", " ")) if stdin else "", flush=True)
    out = '[{"dev": "eth0"}]' if cmd[:2] == ["ip", "-4"] else "[]"
    return subprocess.CompletedProcess(cmd, 0, out, "")


def _dry_upstreams() -> list[tuple[str, int]] | None:
    """Tests: the resolver's upstream from env POSTSCOPE_NETSIM_DNS_UPSTREAM (host:port)."""
    v = os.environ.get("POSTSCOPE_NETSIM_DNS_UPSTREAM", "")
    host, _, port = v.rpartition(":")
    return [(host, int(port))] if host and port.isdigit() else None


class _DryNetem(LinuxNetem):
    """Dry run: no cgroup/proc access, commands are only printed."""

    def _cgroup_of(self, pid: int) -> str:
        return "/user.slice/test"

    def setup(self, profile: dict) -> None:
        self.ifaces = self.default_interfaces()
        self.egress, self.ingress = "dry-run", "dry-run"
        print(f"DRY setup pid={self.pid} ifaces={self.ifaces}", flush=True)
        self.active = True
        self.hosts_ok, self.hosts = True, profile.get("hosts") or []
        self.apply(profile)

    def sync_ports(self) -> None:
        pass

    def set_own_ports(self, ports: list) -> None:
        print("DRY own_ports", sorted(int(p) for p in ports), flush=True)

    def adopt(self, pid: int) -> int:
        print(f"DRY adopt {pid}", flush=True)
        return 1

    def set_dns(self, port: int) -> bool:
        print(f"DRY dns redirect -> {port}", flush=True)
        self.dns_port = int(port)
        return bool(port)

    def cleanup(self, quiet: bool = False) -> list[str]:
        print("DRY cleanup", flush=True)
        self.active = False
        return []


def helper_main(port: int, token: str, pid: int, dry_run: bool = False) -> int:
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    sock.settimeout(None)
    f = sock.makefile("rw", encoding="utf-8", newline="\n")

    def send(obj: dict) -> None:
        f.write(json.dumps(obj) + "\n")
        f.flush()

    send({"hello": token})
    net = _DryNetem(pid, _dry_runner) if dry_run else LinuxNetem(pid, default_runner)
    profile: dict | None = None
    dyn: Dynamics | None = None
    next_dyn = 0.0
    last_values: dict | None = None
    next_report = 0.0
    next_outage: float | None = None
    outage_end: float | None = None
    radio: Radio | None = None
    next_radio = 0.0
    resolver: Resolver | None = None
    last_dns: dict | None = None
    next_dns = 0.0
    stop = False

    def on_signal(*_: object) -> None:
        nonlocal stop
        stop = True

    for s in (signal.SIGTERM, signal.SIGINT) + ((signal.SIGHUP,) if hasattr(signal, "SIGHUP") else ()):
        signal.signal(s, on_signal)

    def plan_outage(now: float) -> float | None:
        if not profile or not has_outages(profile):
            return None
        return now + random.uniform(profile["outage_every_min_s"], profile["outage_every_max_s"])

    def current(now: float) -> dict | None:
        p = dyn.current(now) if dyn and dyn.active else profile
        return radio.apply_to(p) if radio and p else p

    buf = ""
    try:
        while not stop:
            now = time.time()
            # ---- trace replay / drift ----
            if dyn and dyn.active and outage_end is None and now >= next_dyn:
                next_dyn = now + dyn.interval()
                eff = dyn.current(now)
                values = {k: eff[k] for k in ("rate_kbit", "rate_up_kbit", "latency_ms", "loss_pct")}
                if values != last_values:
                    try:
                        net.apply(radio.apply_to(eff) if radio else eff)
                        last_values = values
                    except Exception as e:  # noqa: BLE001 - keep the simulation, stop changing it
                        log.warning("netem change failed, trace/drift stopped: %s", e)
                        dyn = None
                if last_values and now >= next_report:
                    next_report = now + REPORT_EVERY_S
                    send({"event": "values", "values": last_values})
            # ---- outages ----
            if outage_end is not None and now >= outage_end:
                outage_end = None
                net.apply(current(now))
                send({"event": "outage", "active": False})
                next_outage = plan_outage(now)
            elif outage_end is None and next_outage is not None and now >= next_outage and profile:
                secs = outage_duration(profile)
                outage_end = now + secs
                next_outage = None
                net.apply(profile, outage=True)
                send({"event": "outage", "active": True, "seconds": round(secs, 1)})

            # ---- radio wake-up (not during an outage: afterwards the radio re-attaches) ----
            if radio and radio.enabled and outage_end is None and now >= next_radio:
                next_radio = now + RADIO_POLL_S
                was = radio.extra_ms > 0
                if radio.update(now, net.packet_count()):
                    try:
                        net.apply(current(now))
                    except Exception as e:  # noqa: BLE001
                        log.warning("netem change failed, radio wake-up stopped: %s", e)
                        radio = None
                    if radio and (radio.extra_ms > 0) != was:
                        send({"event": "radio", "asleep": radio.extra_ms > 0})

            # ---- DNS statistics ----
            if resolver and now >= next_dns:
                stats = resolver.stats()
                if stats != last_dns:
                    last_dns = stats
                    next_dns = now + REPORT_EVERY_S
                    send({"event": "dns", "stats": stats})

            # ---- port filters (port-based classification; cheap /proc read) ----
            net.sync_ports()

            # ---- commands ----
            ready, _, _ = select.select([sock], [], [], 0.02)
            if not ready:
                continue
            chunk = sock.recv(65536).decode("utf-8", "replace")
            if not chunk:
                break  # core gone
            buf += chunk
            while "\n" in buf:
                line, buf = buf.split("\n", 1)
                if not line.strip():
                    continue
                msg = json.loads(line)
                if msg.get("cmd") == "stop":
                    stop = True
                    break
                if msg.get("cmd") == "host_ip":
                    try:
                        send({"ok": net.add_host_ip(int(msg.get("slot")), str(msg.get("ip")))})
                    except Exception as e:  # noqa: BLE001 - invalid address, tc failed
                        send({"ok": False, "error": str(e)})
                    continue
                if msg.get("cmd") == "adopt":
                    try:
                        send({"ok": True, "moved": net.adopt(int(msg.get("pid")))})
                    except Exception as e:  # noqa: BLE001 - not a child of the core, gone meanwhile
                        send({"ok": False, "error": str(e)})
                    continue
                if msg.get("cmd") == "apply":
                    set_language(msg.get("lang"))
                    try:
                        profile = normalize(msg.get("profile"))
                        radio = Radio(profile, time.time())
                        if net.active:
                            net.apply(profile, outage=outage_end is not None)
                        else:
                            net.setup(profile)
                        if isinstance(msg.get("own_ports"), list):
                            net.set_own_ports(msg["own_ports"])
                        dns = {"active": False, "bypass": False}
                        if profile.get("dns"):
                            if resolver is None:
                                resolver = Resolver(_dry_upstreams() if dry_run else None)
                                resolver.start()
                            resolver.configure(profile["dns"])
                            dns = {"active": net.set_dns(resolver.port), "bypass": nss_bypass(),
                                   "port": resolver.port}
                        elif resolver is not None:
                            net.set_dns(0)
                            resolver.stop()
                            resolver, last_dns = None, None
                        dyn, next_dyn, last_values = Dynamics(profile, time.time()), 0.0, None
                        if outage_end is None:
                            next_outage = plan_outage(time.time())
                        send({"ok": True, "interfaces": net.ifaces, "mode": net.mode, "dns": dns})
                    except Exception as e:  # noqa: BLE001
                        send({"ok": False, "error": str(e)})
    finally:
        errors = net.cleanup()  # removes the DNS redirect before the resolver goes
        if resolver is not None:
            resolver.stop()
        try:
            send({"event": "stopped", "errors": errors})
        except OSError:
            pass
        sock.close()
    return 0


if __name__ == "__main__":  # pragma: no cover - started through postscope-core --netem-helper
    sys.exit(1)
