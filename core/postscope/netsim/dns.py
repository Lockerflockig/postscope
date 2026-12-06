"""DNS faults: a small forwarding resolver with fault injection (runs in the root helper).

The nft/iptables redirect (see linux.py) sends the DNS queries (UDP and TCP port 53) of every
process in the shaped cgroup (the core in proxy mode, the test browser in direct mode) here.
Each query is forwarded unchanged to the system's resolver (/etc/resolv.conf, e.g. systemd-resolved
on 127.0.0.53; the helper is outside the cgroup, so its own queries are not redirected), unless the
fault settings (profile "dns", see profile.DNS_DEFAULT) say otherwise for that name:
  delay   wait delay_ms (+ jitter) before forwarding: slow name resolution
  fail    nxdomain (the name doesn't exist), servfail (resolver error) or timeout (no answer, the
          client gives up after its own retries); the browser shows ERR_NAME_NOT_RESOLVED
  ttl_s   cap the TTL of the answers, so the browser's DNS cache expires sooner
The resolver runs in its own thread with an asyncio loop; the helper's main loop only calls
configure() and stats().
"""
from __future__ import annotations

import asyncio
import logging
import random
import socket
import struct
import threading
from typing import Any

from .profile import dns_match

log = logging.getLogger("postscope.netsim.dns")

UPSTREAM_TIMEOUT_S = 2.5
RCODE = {"nxdomain": 3, "servfail": 2}
HOLD_TCP_S = 30.0  # timeout over TCP: keep the connection silent this long


# ---------- wire format ----------
def _skip_name(msg: bytes, off: int) -> int:
    """Offset after a (possibly compressed) name."""
    while True:
        if off >= len(msg):
            raise ValueError("truncated name")
        n = msg[off]
        if n == 0:
            return off + 1
        if n & 0xC0 == 0xC0:
            return off + 2
        off += 1 + n


def question(msg: bytes) -> tuple[str, int, int] | None:
    """(name, qtype, end of the question section) of a query, None if it isn't one."""
    if len(msg) < 12 or struct.unpack("!H", msg[4:6])[0] < 1:
        return None
    labels, off = [], 12
    try:
        while True:
            n = msg[off]
            if n == 0:
                off += 1
                break
            if n & 0xC0:
                return None  # no compression in the question of a query
            labels.append(msg[off + 1:off + 1 + n].decode("ascii", "replace"))
            off += 1 + n
        qtype = struct.unpack("!H", msg[off:off + 2])[0]
    except (IndexError, struct.error):
        return None
    return ".".join(labels).lower(), qtype, off + 4


def error_reply(query: bytes, rcode: int) -> bytes:
    """Answer with only the question and an error code (recursion available)."""
    q = question(query)
    end = q[2] if q else 12
    flags = struct.unpack("!H", query[2:4])[0]
    flags = 0x8000 | (flags & 0x7900) | 0x0080 | (rcode & 0xF)  # QR, opcode + RD kept, RA, rcode
    qd = 1 if q else 0
    return query[:2] + struct.pack("!HHHHH", flags, qd, 0, 0, 0) + query[12:end]


def cap_ttl(resp: bytes, cap: int) -> bytes:
    """Lower every TTL in the answer/authority/additional sections to at most `cap` seconds
    (the OPT pseudo record's TTL field holds flags and stays)."""
    try:
        qd, an, ns, ar = struct.unpack("!HHHH", resp[4:12])
        out = bytearray(resp)
        off = 12
        for _ in range(qd):
            off = _skip_name(resp, off) + 4
        for _ in range(an + ns + ar):
            off = _skip_name(resp, off)
            rtype, _cls, ttl, rdlen = struct.unpack("!HHIH", resp[off:off + 10])
            if rtype != 41 and ttl > cap:
                out[off + 4:off + 8] = struct.pack("!I", cap)
            off += 10 + rdlen
        return bytes(out)
    except (ValueError, struct.error, IndexError):
        return resp


def system_upstreams(path: str = "/etc/resolv.conf") -> list[tuple[str, int]]:
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[0] == "nameserver":
                    out.append((parts[1].split("%", 1)[0], 53))
    except OSError:
        pass
    return out or [("127.0.0.53", 53), ("127.0.0.1", 53)]


def nss_bypass(path: str = "/etc/nsswitch.conf") -> bool:
    """True when glibc resolves names through systemd-resolved directly (nss "resolve" before
    "dns"): such lookups never send a DNS packet and can't be redirected."""
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip().startswith("hosts:"):
                    words = [w for w in line.split(":", 1)[1].split() if not w.startswith("[")]
                    return "resolve" in words and ("dns" not in words or words.index("resolve") < words.index("dns"))
    except OSError:
        pass
    return False


# ---------- resolver ----------
class Resolver:
    def __init__(self, upstreams: list[tuple[str, int]] | None = None, hosts: tuple[str, ...] = ("127.0.0.1", "::1")):
        self.upstreams = upstreams or system_upstreams()
        self.hosts = hosts
        self.port = 0
        self.cfg: dict[str, Any] | None = None
        self.counts = {"queries": 0, "delayed": 0, "failed": 0, "upstream_errors": 0}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._servers: list[Any] = []
        self._ready = threading.Event()
        self._error: BaseException | None = None

    # ---- control (helper thread) ----
    def start(self) -> int:
        """Start listening (UDP + TCP, same port on every address). Returns the port."""
        if self._thread:
            return self.port
        self._thread = threading.Thread(target=self._main, name="postscope-dns", daemon=True)
        self._thread.start()
        self._ready.wait(10)
        if self._error:
            self._thread = None
            raise RuntimeError(f"DNS resolver: {self._error}")
        return self.port

    def configure(self, cfg: dict | None) -> None:
        self.cfg = cfg  # one reference swap: read by the resolver thread

    def stats(self) -> dict:
        return dict(self.counts)

    def stop(self) -> None:
        loop = self._loop
        if loop and self._thread:
            loop.call_soon_threadsafe(loop.stop)
            self._thread.join(5)
        self._thread = None

    # ---- resolver thread ----
    def _main(self) -> None:
        loop = asyncio.SelectorEventLoop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._listen())
        except BaseException as e:  # noqa: BLE001 - reported to start()
            self._error = e
            self._ready.set()
            loop.close()
            return
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            for s in self._servers:
                s.close()
            loop.close()

    async def _listen(self) -> None:
        loop = asyncio.get_running_loop()
        last: BaseException | None = None
        for _ in range(20):  # a port free on every address, for UDP and TCP
            servers: list[Any] = []
            try:
                port = 0
                for host in self.hosts:
                    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
                    try:
                        transport, _ = await loop.create_datagram_endpoint(
                            lambda: _Udp(self), local_addr=(host, port), family=fam)
                    except OSError as e:
                        if host != self.hosts[0] and e.errno in (97, 99, 10047, 10049):
                            continue  # no IPv6 on this machine
                        raise
                    servers.append(transport)
                    port = port or transport.get_extra_info("sockname")[1]
                    servers.append(await asyncio.start_server(self._tcp_client, host, port, family=fam))
                self._servers, self.port = servers, port
                return
            except OSError as e:
                last = e
                for s in servers:
                    s.close()
        raise last or OSError("no free port")

    def _decide(self, name: str) -> tuple[float, str | None]:
        cfg = self.cfg
        if not cfg or not dns_match(cfg, name):
            return 0.0, None
        fail = cfg["fail_mode"] if cfg["fail_pct"] and random.random() * 100 < cfg["fail_pct"] else None
        delay = (cfg["delay_ms"] + random.uniform(0, cfg["jitter_ms"])) / 1000 if (cfg["delay_ms"] or cfg["jitter_ms"]) else 0.0
        return delay, fail

    async def answer(self, query: bytes, tcp: bool) -> bytes | None:
        """The reply to send, None = no reply (timeout fault, upstream down)."""
        q = question(query)
        if not q:
            return None
        self.counts["queries"] += 1
        delay, fail = self._decide(q[0])
        if delay:
            self.counts["delayed"] += 1
            await asyncio.sleep(delay)
        if fail:
            self.counts["failed"] += 1
            return None if fail == "timeout" else error_reply(query, RCODE[fail])
        resp = await self._forward(query, tcp)
        if resp is None:
            self.counts["upstream_errors"] += 1
            return error_reply(query, RCODE["servfail"])
        cfg = self.cfg
        if cfg and cfg.get("ttl_s") and dns_match(cfg, q[0]):
            resp = cap_ttl(resp, int(cfg["ttl_s"]))
        return resp

    async def _forward(self, query: bytes, tcp: bool) -> bytes | None:
        loop = asyncio.get_running_loop()
        for host, port in self.upstreams:
            try:
                if tcp:
                    r, w = await asyncio.wait_for(asyncio.open_connection(host, port), UPSTREAM_TIMEOUT_S)
                    try:
                        w.write(struct.pack("!H", len(query)) + query)
                        await w.drain()
                        n = struct.unpack("!H", await asyncio.wait_for(r.readexactly(2), UPSTREAM_TIMEOUT_S))[0]
                        return await asyncio.wait_for(r.readexactly(n), UPSTREAM_TIMEOUT_S)
                    finally:
                        w.close()
                fam = socket.AF_INET6 if ":" in host else socket.AF_INET
                fut: asyncio.Future = loop.create_future()
                transport, _ = await loop.create_datagram_endpoint(
                    lambda: _Upstream(query[:2], fut), remote_addr=(host, port), family=fam)
                try:
                    transport.sendto(query)
                    return await asyncio.wait_for(fut, UPSTREAM_TIMEOUT_S)
                finally:
                    transport.close()
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, struct.error) as e:
                log.debug("upstream %s:%s: %r", host, port, e)
        return None

    async def _tcp_client(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            while True:
                n = struct.unpack("!H", await r.readexactly(2))[0]
                reply = await self.answer(await r.readexactly(n), tcp=True)
                if reply is None:
                    await asyncio.sleep(HOLD_TCP_S)
                    return
                w.write(struct.pack("!H", len(reply)) + reply)
                await w.drain()
        except (asyncio.IncompleteReadError, OSError, struct.error):
            pass
        finally:
            w.close()


class _Udp(asyncio.DatagramProtocol):
    def __init__(self, resolver: Resolver):
        self.resolver = resolver
        self.transport: asyncio.DatagramTransport | None = None
        self._tasks: set[asyncio.Task] = set()

    def connection_made(self, transport):  # noqa: ANN001
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:  # noqa: ANN001
        task = asyncio.get_running_loop().create_task(self._reply(data, addr))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _reply(self, data: bytes, addr) -> None:  # noqa: ANN001
        try:
            reply = await self.resolver.answer(data, tcp=False)
        except Exception:  # noqa: BLE001 - one odd packet must not stop the resolver
            log.exception("DNS query failed")
            return
        if reply is not None and self.transport:
            self.transport.sendto(reply, addr)


class _Upstream(asyncio.DatagramProtocol):
    def __init__(self, qid: bytes, fut: asyncio.Future):
        self.qid, self.fut = qid, fut

    def datagram_received(self, data: bytes, addr) -> None:  # noqa: ANN001
        if data[:2] == self.qid and not self.fut.done():
            self.fut.set_result(data)

    def error_received(self, exc: Exception) -> None:
        if not self.fut.done():
            self.fut.set_exception(exc)
