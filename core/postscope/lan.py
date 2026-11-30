"""Capturing other devices (phones, other PCs) in the local network.

Off by default. When on, the proxy (not the API) listens on all interfaces. This addon runs
first and keeps the open proxy from becoming a hole:
  - only clients from private/link-local networks may connect (plus this PC itself),
  - clients from the network can't reach this PC's loopback services through the proxy.
"""
from __future__ import annotations

import ipaddress
import socket

from mitmproxy import connection, http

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


class LanGuard:
    def __init__(self, config: Config):
        self.config = config

    def client_connected(self, client: connection.Client) -> None:
        addr = client.peername[0] if client.peername else ""
        if is_local_client(addr):
            return
        if not self.config["lan_access"]:
            client.error = "PostScope: LAN access is off"
        elif not is_private(addr):
            client.error = "PostScope: only clients from private networks are allowed"

    def request(self, flow: http.HTTPFlow) -> None:
        addr = flow.client_conn.peername[0] if flow.client_conn.peername else ""
        if is_local_client(addr) or flow.is_replay:
            return
        if is_loopback_target(flow.request.host):
            flow.response = http.Response.make(
                403, tr("PostScope: devices in the network can't reach this PC's local services through the proxy.").encode(),
                {"Content-Type": "text/plain; charset=utf-8"})
