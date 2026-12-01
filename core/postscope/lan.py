"""Capturing other devices (phones, other PCs) in the local network.

Off by default. When on, the proxy (not the API) listens on all interfaces. This addon runs
first and keeps the open proxy from becoming a hole:
  - only clients from private/link-local networks may connect (plus this PC itself),
  - clients from the network can't reach this PC's loopback services through the proxy.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket

from mitmproxy import connection, http
from mitmproxy.proxy.server_hooks import ServerConnectionHookData

from .config import Config
from .i18n import tr

_PRIVATE = [ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10",  # incl. CGNAT/Tailscale
    "fc00::/7", "fe80::/10",
)]
_LOOPBACK_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


def _ip(addr: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return ip.ipv4_mapped
    return ip


def is_local_client(addr: str) -> bool:
    ip = _ip(addr)
    return bool(ip and ip.is_loopback)


def is_private(addr: str) -> bool:
    ip = _ip(addr)
    return bool(ip and (ip.is_loopback or any(ip in n for n in _PRIVATE)))


def is_loopback_target(host: str) -> bool:
    h = host.strip("[]").lower().rstrip(".")
    if h in _LOOPBACK_NAMES or h.endswith(".localhost"):
        return True
    ip = _ip(h)
    return bool(ip and (ip.is_loopback or ip.is_unspecified))


def local_addresses() -> list[str]:
    """This PC's private IPv4 addresses (what a phone enters as proxy host)."""
    found: list[str] = []
    try:
        # no packet is sent: connect() on UDP only picks the outgoing interface
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("192.0.2.1", 9))  # TEST-NET-1, never routed
            found.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    out = []
    for a in found:
        if a not in out and is_private(a) and not is_local_client(a):
            out.append(a)
    return out


async def resolves_to_loopback(host: str, port: int) -> bool:
    """True if any address the name resolves to is loopback/unspecified (127.0.0.1.nip.io, 127.1, ...)."""
    if is_loopback_target(host):
        return True
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False  # unresolvable: the connection fails anyway
    for info in infos:
        ip = _ip(str(info[4][0]))
        if ip and (ip.is_loopback or ip.is_unspecified):
            return True
    return False


def _peer(client: connection.Client | None) -> str:
    return client.peername[0] if client and client.peername else ""


class LanGuard:
    def __init__(self, config: Config):
        self.config = config

    def _refusal(self, addr: str) -> str | None:
        """Why a client may not use the proxy (None = allowed)."""
        if is_local_client(addr):
            return None
        if not self.config["lan_access"]:
            return tr("PostScope: LAN access is off")
        if not is_private(addr):
            return tr("PostScope: only clients from private networks are allowed")
        return None

    def client_connected(self, client: connection.Client) -> None:
        reason = self._refusal(_peer(client))
        if reason:
            client.error = reason

    async def server_connect(self, data: ServerConnectionHookData) -> None:
        # name check alone isn't enough: names like 127.0.0.1.nip.io resolve to this PC
        addr = _peer(data.client)
        if is_local_client(addr) or not data.server.address or self.config["upstream_proxy"]:
            return  # (with an upstream proxy, the server address is that proxy)
        host, port = data.server.address
        if await resolves_to_loopback(host, port):
            data.server.error = tr("PostScope: devices in the network can't reach this PC's local services through the proxy.")

    def request(self, flow: http.HTTPFlow) -> None:
        addr = _peer(flow.client_conn)
        if is_local_client(addr) or flow.is_replay:
            return
        reason = self._refusal(addr)
        if reason:
            # LAN mode switched off while a device still had an open (keep-alive) connection
            flow.kill()
            return
        if is_loopback_target(flow.request.host):
            flow.response = http.Response.make(
                403, tr("PostScope: devices in the network can't reach this PC's local services through the proxy.").encode(),
                {"Content-Type": "text/plain; charset=utf-8"})
