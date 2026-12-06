"""Core side of the packet simulation: starts the root helper and talks to it.

Linux only (tc netem). The helper is started with pkexec (password prompt) and connects back
to a one-off local port with a random token. Closing PostScope closes the connection, which
makes the helper remove everything.

POSTSCOPE_NETSIM_DRYRUN=1 (tests): no pkexec/root, the helper only prints its commands.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import socket
import sys
import time
from pathlib import Path
from typing import Awaitable, Callable

from ..i18n import language, tr
from .linux import check_available
from .profile import PRESETS, host_slot, normalize

log = logging.getLogger("postscope.netsim")
Broadcast = Callable[[dict], Awaitable[None]]
CONNECT_TIMEOUT_S = 120  # time to type the password
HOST_ROUTE_TIMEOUT_S = 2.0  # a connection to a host entry waits at most this long for its filter
HOST_RESOLVE_EVERY_S = 60.0


def _dry_run() -> bool:
    return os.environ.get("POSTSCOPE_NETSIM_DRYRUN") == "1"


class NetSim:
    def __init__(self, broadcast: Broadcast | None = None):
        self.broadcast = broadcast
        # called after every change (the core ends network presets that ran in packet mode)
        self.on_changed: Callable[[], Awaitable[None]] | None = None
        self.profile: dict | None = None
        # profile from an imported scenario: pre-fills the dialog, never started automatically (root)
        self.draft: dict | None = None
        self.running = False
        self.starting = False
        self.interfaces: list[str] = []
        self.mode = ""  # how packets are selected, e.g. "out: nft-cgroup, in: connmark"
        self.outage_until: float | None = None
        self.current: dict | None = None  # values right now while a trace/drift runs
        self.radio_asleep = False  # radio wake-up: idle or waking up (first packets wait)
        # DNS faults: {"active": redirect in place, "bypass": glibc skips port 53 (nss-resolve)}
        self.dns: dict | None = None
        self.dns_stats: dict | None = None  # queries, delayed, failed, upstream_errors
        self.error: str | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._replies: asyncio.Queue[dict] = asyncio.Queue()
        self._reader: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._io_lock = asyncio.Lock()  # one request/reply with the helper at a time
        # PostScope's listening ports (proxy, API, DevTools): never shaped on lo
        self.own_ports: Callable[[], list[int]] | None = None
        # browser started in direct mode (no proxy): its processes are moved into the shaped cgroup
        self.direct_browser_pid: int | None = None
        self._host_known: set[tuple[int, str]] = set()  # (host entry, address) already routed
        self._host_resolved: dict[tuple[int, str], float] = {}  # (entry, name) -> resolved at (no lookup per connection)

    # ---------- status ----------
    def missing(self) -> list[str]:
        if _dry_run():
            return []
        if not sys.platform.startswith("linux"):
            return [tr("Linux only")]
        return check_available()

    def status(self) -> dict:
        return {
            "available": not self.missing(),
            "missing": self.missing(),
            "running": self.running,
            "starting": self.starting,
            "profile": self.profile,
            "draft": self.draft,
            "interfaces": self.interfaces,
            "mode": self.mode,
            "current": self.current,
            "radio_asleep": self.radio_asleep,
            "dns": self.dns,
            "dns_stats": self.dns_stats,
            "outage_left_s": round(self.outage_until - time.time(), 1) if self.outage_until and self.outage_until > time.time() else 0,
            "error": self.error,
            "presets": PRESETS,
        }

    async def changed(self) -> None:
        if self.broadcast:
            await self.broadcast({"type": "netsim", "netsim": self.status()})
        if self.on_changed:
            try:
                await self.on_changed()
            except Exception:  # noqa: BLE001 - a listener must not break the simulation
                log.exception("netsim listener failed")

    # ---------- helper process ----------
    _helper_copy: str | None = None

    def _helper_exe(self) -> str:
        """The core binary for the root helper. Inside an AppImage it lives on a FUSE mount that
        root can't access (no allow_other), so a copy in a normal temp dir is used instead."""
        exe = sys.executable
        if "/.mount_" in exe or os.environ.get("APPIMAGE"):
            if not (self._helper_copy and os.path.exists(self._helper_copy)):
                import shutil
                import tempfile

                d = tempfile.mkdtemp(prefix="postscope-helper-")
                self._helper_copy = shutil.copy2(exe, os.path.join(d, "postscope-core"))
                os.chmod(self._helper_copy, 0o755)
            return self._helper_copy
        return exe

    def _helper_cmd(self, port: int, token: str) -> list[str]:
        if getattr(sys, "frozen", False):
            base = [self._helper_exe()]
        else:
            base = [sys.executable, str(Path(__file__).resolve().parents[2] / "run.py")]
        cmd = [*base, "--netem-helper", "--ctl-port", str(port), "--token", token, "--pid", str(os.getpid())]
        if _dry_run():
            return [*cmd, "--dry-run"]
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            return cmd
        return ["pkexec", *cmd]

    async def _start_helper(self) -> None:
        token = secrets.token_hex(16)
        connected = asyncio.get_running_loop().create_future()

        async def on_conn(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                hello = json.loads((await asyncio.wait_for(reader.readline(), 10)) or b"{}")
            except Exception:  # noqa: BLE001
                writer.close()
                return
            if hello.get("hello") != token or connected.done():
                writer.close()
                return
            connected.set_result((reader, writer))

        server = await asyncio.start_server(on_conn, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self._helper_cmd(port, token),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=None if _dry_run() else asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            exited = asyncio.ensure_future(self._proc.wait())
            done, _ = await asyncio.wait({connected, exited}, timeout=CONNECT_TIMEOUT_S, return_when=asyncio.FIRST_COMPLETED)
            if connected not in done:
                if exited in done:
                    err = (await self._proc.stderr.read()).decode("utf-8", "replace").strip() if self._proc.stderr else ""
                    code = self._proc.returncode
                    if code in (126, 127) and not err:
                        raise RuntimeError(tr("Authorization cancelled or not possible (pkexec)"))
                    raise RuntimeError(tr("Helper ended (code {code}): {err}", code=code, err=err[-400:]))
                self._proc.kill()
                raise RuntimeError(tr("No password entered in time"))
            reader, self._writer = connected.result()
            self._reader = asyncio.create_task(self._read_events(reader))
        finally:
            server.close()

    async def _read_events(self, reader: asyncio.StreamReader) -> None:
        while True:
            line = await reader.readline()
            if not line:
                break
            try:
                msg = json.loads(line)
            except ValueError:
                log.warning("netsim helper sent invalid line: %r", line[:200])
                continue
            if msg.get("event") == "outage":
                self.outage_until = time.time() + msg.get("seconds", 0) if msg.get("active") else None
                await self.changed()
            elif msg.get("event") == "values":
                # small message of its own: the full status can carry a long trace
                self.current = msg.get("values")
                if self.broadcast:
                    await self.broadcast({"type": "netsim_values", "current": self.current})
            elif msg.get("event") == "radio":
                self.radio_asleep = bool(msg.get("asleep"))
                if self.broadcast:
                    await self.broadcast({"type": "netsim_values", "current": self.current, "radio_asleep": self.radio_asleep})
            elif msg.get("event") == "dns":
                self.dns_stats = msg.get("stats")
                if self.broadcast:
                    await self.broadcast({"type": "netsim_values", "current": self.current,
                                          "radio_asleep": self.radio_asleep, "dns_stats": self.dns_stats})
            elif msg.get("event") == "stopped":
                if msg.get("errors"):
                    self.error = "; ".join(msg["errors"])[:500]
            else:
                await self._replies.put(msg)
        # helper gone
        self.running = False
        self.current = None
        self.radio_asleep = False
        self.dns = self.dns_stats = None
        self.outage_until = None
        self._writer = None
        self._host_known.clear()
        self._host_resolved.clear()
        await self.changed()

    async def _send(self, obj: dict) -> dict:
        async with self._io_lock:
            assert self._writer is not None
            self._writer.write((json.dumps(obj) + "\n").encode())
            await self._writer.drain()
            return await asyncio.wait_for(self._replies.get(), 30)

    # ---------- host entries ----------
    async def route_host(self, address: tuple | None, peername: tuple | None = None) -> None:
        """A connection of the core to `address` (host, port) is about to open (peername None:
        resolve the name first, so the handshake already goes through the host band) or just
        opened (peername = the address actually used). Reports new addresses to the helper."""
        prof = self.profile
        if not address or not self.running or self.starting or not prof or not prof.get("hosts") or self._writer is None:
            return
        host, port = str(address[0]), int(address[1] or 443)
        slot = host_slot(prof, host)
        if slot is None:
            return
        if peername:
            ips = {str(peername[0])}
        elif time.time() - self._host_resolved.get((slot, host), 0.0) < HOST_RESOLVE_EVERY_S:
            return  # resolved a moment ago; a new address still shows up in server_connected
        else:
            self._host_resolved[(slot, host)] = time.time()
            try:
                infos = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
                    host, port, type=socket.SOCK_STREAM), HOST_ROUTE_TIMEOUT_S)
                ips = {str(i[4][0]) for i in infos}
            except (OSError, asyncio.TimeoutError):
                return  # mitmproxy reports the failure; server_connected catches the address later
        for ip in sorted(ips):
            ip = ip.split("%", 1)[0]  # IPv6 scope
            if (slot, ip) in self._host_known:
                continue
            try:
                reply = await asyncio.wait_for(self._send({"cmd": "host_ip", "slot": slot, "ip": ip}), HOST_ROUTE_TIMEOUT_S)
            except (asyncio.TimeoutError, OSError, AssertionError) as e:
                log.warning("host entry %s: %s not routed: %r", host, ip, e)
                continue
            if reply.get("ok"):
                self._host_known.add((slot, ip))
            else:
                log.warning("host entry %s: %s not routed: %s", host, ip, reply.get("error") or "not supported")

    # ---------- API ----------
    async def apply(self, profile: dict) -> dict:
        async with self._lock:
            missing = self.missing()
            if missing:
                raise RuntimeError(tr("Packet simulation not available: {what}", what=", ".join(missing)))
            self.error = None
            prof = normalize(profile)
            if self._writer is None:
                self.starting = True
                await self.changed()
                try:
                    await self._start_helper()
                except Exception as e:  # noqa: BLE001
                    self.error = str(e)
                    raise
                finally:
                    self.starting = False
            self.current = None
            self.radio_asleep = False
            if self.profile is None or prof.get("hosts") != self.profile.get("hosts"):
                self._host_known.clear()  # the helper drops its filters as well
                self._host_resolved.clear()
            msg = {"cmd": "apply", "profile": prof, "lang": language()}
            if self.own_ports:
                msg["own_ports"] = self.own_ports()
            reply = await self._send(msg)
            if not reply.get("ok"):
                self.error = reply.get("error")
                await self._stop_locked()
                raise RuntimeError(tr("Packet simulation could not be set up: {err}", err=self.error))
            self.profile = prof
            self.interfaces = reply.get("interfaces", [])
            self.mode = reply.get("mode", "")
            self.dns = reply.get("dns") if prof.get("dns") else None
            if not prof.get("dns"):
                self.dns_stats = None
            self.running = True
            await self.adopt_browser()
            await self.changed()
            return self.status()

    async def adopt_browser(self, pid: int | None = None) -> None:
        """Direct mode: the browser's traffic goes straight to the servers, so its processes must be
        in the shaped cgroup (a browser started while the simulation runs is in it already)."""
        if pid is not None:
            self.direct_browser_pid = pid
        pid = self.direct_browser_pid
        if not pid or not self.running or self._writer is None:
            return
        try:
            reply = await asyncio.wait_for(self._send({"cmd": "adopt", "pid": pid}), 5)
        except (asyncio.TimeoutError, OSError, AssertionError) as e:
            log.warning("direct browser %s not moved into the cgroup: %r", pid, e)
            return
        if not reply.get("ok"):
            log.warning("direct browser %s not moved into the cgroup: %s", pid, reply.get("error"))
            if "not started by PostScope" in str(reply.get("error")):
                self.direct_browser_pid = None  # gone or replaced

    async def stop(self) -> dict:
        async with self._lock:
            await self._stop_locked()
            await self.changed()
            return self.status()

    async def _stop_locked(self) -> None:
        if self._writer is not None:
            try:
                self._writer.write(b'{"cmd": "stop"}\n')
                await self._writer.drain()
            except Exception:  # noqa: BLE001
                pass
        if self._proc is not None:
            try:
                await asyncio.wait_for(self._proc.wait(), 15)
            except asyncio.TimeoutError:
                log.warning("netsim helper did not exit")
        self._proc = None
        self._writer = None
        self.running = False
        self.outage_until = None
        self.current = None
        self.radio_asleep = False
        self.dns = self.dns_stats = None
        self._host_known.clear()
        self._host_resolved.clear()


class HostRouting:
    """mitmproxy addon: reports the server addresses of host entries to the packet simulation."""

    def __init__(self, netsim: NetSim):
        self.netsim = netsim

    async def server_connect(self, data) -> None:  # noqa: ANN001 - mitmproxy hook data
        await self.netsim.route_host(data.server.address)

    async def server_connected(self, data) -> None:  # noqa: ANN001
        await self.netsim.route_host(data.server.address, data.server.peername)
