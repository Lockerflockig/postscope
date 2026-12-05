"""Linux backend (runs as root in the helper): tc netem only for the PostScope core's connections.

Selecting the core's packets (first method that works on this kernel wins):
  Outbound (egress qdisc on each default-route interface, netem in band 1:4):
    1. "nft-cgroup": nftables `socket cgroupv2` marks packets of the core's cgroup (+ ct mark)
    2. "xt-cgroup":  iptables/ip6tables `-m cgroup --path` marks them
    3. "ports":      tc flower filters on the core's local TCP ports (polled from /proc)
  Inbound (all ingress redirected to an ifb device, netem band there):
    1. "connmark": act_connmark restores the connection mark set by method 1 (exact)
    2. "ports":    tc flower filters on the core's local TCP ports
For the cgroup methods the core is moved into its own cgroup v2 group (postscope-netem).
Only connections the core opens count (conntrack direction "original"): the browser -> PostScope
leg, also from devices in the LAN, is never shaped.

Local test servers (nft-cgroup only): the loopback device gets the same setup with two netem
bands, 1:4 for the core's packets (upload) and 1:5 for the replies of local servers (download,
marked through the connection mark). Docker/Podman/libvirt bridges are handled like the
default-route interfaces (containers on this machine).
Latency/jitter are split over both directions (profile values are round-trip); the interfaces'
netem shapes the upload (rate_up_kbit), the ifb device's the download (rate_kbit).

Existing qdiscs: only the kernel's default root qdiscs (pfifo_fast, fq_codel, mq, noqueue, ...)
are replaced; they come back by themselves when ours is deleted. Any other root or ingress
qdisc (cake/htb shaping, clsact from Docker/Cilium/VPN tools, ...) belongs to someone else:
setup refuses to start instead of deleting it. cleanup() only removes qdiscs that are
recognisably ours (prio 1: with netem 40: under 1:4; ingress with a redirect to the ifb device);
it also runs at start (leftovers after a crash).
"""
from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path
from typing import Callable

from ..i18n import tr

MARK = "0x5053"
MARK_REPLY = "0x5054"  # replies of local servers on lo (download direction there)
LO = "lo"
CGROUP = "postscope-netem"
CG_ROOT = Path("/sys/fs/cgroup")
IFB = "psifb0"
NFT_TABLE = "postscope_netem"
IPT_COMMENT = "postscope-netem"
# only connections the core opened (not browser/LAN device -> PostScope)
XT_MATCH = ["-m", "cgroup", "--path", CGROUP, "-m", "conntrack", "--ctdir", "ORIGINAL",
            "-m", "comment", "--comment", IPT_COMMENT]
# 4 bands: 1-3 like the default prio qdisc, band 4 only via our filters
PRIOMAP = "1 2 2 2 1 2 0 0 1 1 1 1 1 1 1 1".split()
SEARCH_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
PORT_PRIO_V4, PORT_PRIO_V6 = "10", "11"
# root qdiscs the kernel sets up by itself; anything else was configured by someone
DEFAULT_KINDS = {"pfifo_fast", "fq_codel", "mq", "noqueue", "fq", "pfifo", "bfifo"}

Runner = Callable[[list[str], "str | None", bool], "subprocess.CompletedProcess[str]"]


def default_runner(cmd: list[str], stdin: str | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": SEARCH_PATH, "LC_ALL": "C"}
    try:
        r = subprocess.run(cmd, input=stdin, text=True, capture_output=True, env=env)
    except FileNotFoundError:
        # tool not installed (e.g. no modprobe/nft): a normal failure, the fallbacks decide
        r = subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: not found")
    if check and r.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}: {(r.stderr or r.stdout).strip()}")
    return r


def _fmt(v: float) -> str:
    return f"{v:.3f}".rstrip("0").rstrip(".") or "0"


MTU = 1500
UNLIMITED_PACKETS = 100000
# a rate this high never limits but makes netem queue packets in order (see keep_order)
ORDER_RATE = "10gbit"


def queue_limit(p: dict, rate_kbit: float) -> int:
    """netem queue size in packets: the packets on their way (one-way delay + jitter) plus
    buffer_ms worth of data at the rate, like the buffer in front of a real bottleneck link.
    Too many packets for it are dropped (that, and the queueing delay, is bufferbloat)."""
    if rate_kbit <= 0 or p.get("buffer_ms", 0) <= 0:
        return UNLIMITED_PACKETS
    bytes_per_s = rate_kbit * 1000 / 8
    seconds = (p["latency_ms"] + p["jitter_ms"]) / 2000 + p.get("slot_ms", 0) / 1000 + p["buffer_ms"] / 1000
    return max(10, math.ceil(bytes_per_s * seconds / MTU) + 4)


def netem_args(p: dict, outage: bool = False, direction: str = "down") -> list[str]:
    """netem parameters for ONE direction ("up" = interfaces, "down" = ifb; profile values are round-trip)."""
    rate = p.get("rate_up_kbit", p["rate_kbit"]) if direction == "up" else p["rate_kbit"]
    a: list[str] = ["limit", str(queue_limit(p, rate))]
    delay = p["latency_ms"] / 2
    jitter = p["jitter_ms"] / 2
    if delay > 0 or jitter > 0:
        a += ["delay", f"{_fmt(delay)}ms"]
        if jitter > 0:
            a += [f"{_fmt(jitter)}ms"]
    if outage:
        a += ["loss", "random", "100%"]
    elif p["loss_pct"] > 0:
        loss = p["loss_pct"] / 100
        if p["burst"] and loss < 1:
            # Gilbert-Elliott: bad state loses everything, good state nothing.
            # mean burst = 1/r, mean loss = p/(p+r)  ->  p = loss*r/(1-loss)
            r = 1 / max(1.0, p["burst_len"])
            pp = min(1.0, loss * r / (1 - loss))
            a += ["loss", "gemodel", f"{_fmt(pp * 100)}%", f"{_fmt(r * 100)}%", "100%", "0%"]
        else:
            a += ["loss", "random", f"{_fmt(p['loss_pct'])}%"]
    if p["dup_pct"] > 0:
        a += ["duplicate", f"{_fmt(p['dup_pct'])}%"]
    if p["reorder_pct"] > 0 and delay > 0:
        a += ["reorder", f"{_fmt(p['reorder_pct'])}%", "50%"]
    if rate > 0:
        a += ["rate", f"{int(rate)}kbit"]
    elif jitter > 0 and p.get("keep_order", True):
        # with a rate netem never sends a packet before the previous one: jitter without reordering
        a += ["rate", ORDER_RATE]
    if p.get("slot_ms", 0) > 0:
        a += ["slot", f"{_fmt(p['slot_ms'] / 2)}ms", f"{_fmt(p['slot_ms'])}ms"]
    return a


NFT_SCRIPT = f"""table inet {NFT_TABLE} {{
  chain out {{
    type filter hook output priority mangle; policy accept;
    socket cgroupv2 level 1 "{CGROUP}" ct direction original meta mark set {MARK} ct mark set {MARK}
    oifname "{LO}" ct direction reply ct mark {MARK} meta mark set {MARK_REPLY}
  }}
}}
"""


def parse_qdiscs(text: str) -> list[dict]:
    """`tc qdisc show dev X` (text, works with every iproute2 version) ->
    [{kind, handle, parent}] with parent "root" for the root qdisc."""
    out = []
    for line in text.splitlines():
        f = line.split()
        if len(f) < 4 or f[0] != "qdisc":
            continue
        parent = "root" if f[3] == "root" else (f[4] if f[3] == "parent" and len(f) > 4 else "")
        out.append({"kind": f[1], "handle": f[2], "parent": parent})
    return out


def _is_loopback_hex(addr_hex: str) -> bool:
    """Remote address from /proc/net/tcp{,6} (hex, little-endian words)."""
    a = addr_hex.upper()
    if len(a) == 8:  # IPv4
        return a.endswith("7F")
    if a == "00000000000000000000000001000000":  # ::1
        return True
    return a.startswith("0000000000000000FFFF0000") and a.endswith("7F")  # ::ffff:127.x


def core_ports(pid: int) -> set[int]:
    """Local ports of the process's TCP connections to non-loopback peers (not listening sockets)."""
    inodes = set()
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                link = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if link.startswith("socket:["):
                inodes.add(link[8:-1])
    except OSError:
        return set()
    rows = []
    for name in ("tcp", "tcp6"):
        try:
            lines = Path(f"/proc/{pid}/net/{name}").read_text().splitlines()[1:]
        except OSError:
            continue
        rows += [f for f in (line.split() for line in lines) if len(f) >= 10 and f[9] in inodes]
    # connections accepted on the proxy port (browser or LAN device -> PostScope) are not shaped
    listening = {int(f[1].split(":")[1], 16) for f in rows if f[3] == "0A"}  # 0A = LISTEN
    ports: set[int] = set()
    for f in rows:
        local = int(f[1].split(":")[1], 16)
        if f[3] == "0A" or local in listening or _is_loopback_hex(f[2].split(":")[0]):
            continue
        ports.add(local)
    return ports


class LinuxNetem:
    def __init__(self, pid: int, run: Runner = default_runner):
        self.pid = pid
        self.run = run
        self.ifaces: list[str] = []  # default-route interfaces + local bridges
        self.lo = False  # loopback shaped too (local test servers)
        self.skipped: list[str] = []  # bridges left alone (foreign traffic control setup)
        self.orig_cgroup: str | None = None
        self.active = False
        self.egress = ""  # nft-cgroup | xt-cgroup | ports
        self.ingress = ""  # connmark | ports
        self.ports: dict[int, int] = {}  # port -> filter handle
        self._next_handle = 100

    @property
    def mode(self) -> str:
        local = "lo: " + ("yes" if self.lo else "no")
        skipped = f", skipped: {', '.join(self.skipped)}" if self.skipped else ""
        return f"out: {self.egress}, in: {self.ingress}, {local}{skipped}"

    # ---------- discovery ----------
    def default_interfaces(self) -> list[str]:
        devs: list[str] = []
        for fam in ("-4", "-6"):
            r = self.run(["ip", fam, "-j", "route", "show", "default"], None, False)
            try:
                for route in json.loads(r.stdout or "[]"):
                    d = route.get("dev")
                    if d and d != "lo" and d not in devs and not d.startswith(IFB):
                        devs.append(d)
            except ValueError:
                pass
        return devs

    def bridge_interfaces(self) -> list[str]:
        """Local bridges that are up (docker0, br-*, podman*, virbr*): containers/VMs on this machine."""
        r = self.run(["ip", "-j", "link", "show", "type", "bridge"], None, False)
        out = []
        try:
            for link in json.loads(r.stdout or "[]"):
                name = link.get("ifname")
                if name and "UP" in (link.get("flags") or []) and not name.startswith(IFB):
                    out.append(name)
        except ValueError:
            pass
        return out

    def _cgroup_of(self, pid: int) -> str:
        for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines():
            if line.startswith("0::"):
                return line[3:] or "/"
        raise RuntimeError(tr("cgroup v2 (unified hierarchy) required"))

    def _ok(self, cmd: list[str], stdin: str | None = None) -> bool:
        return self.run(cmd, stdin, False).returncode == 0

    # ---------- existing qdiscs: ours, kernel default, or someone else's ----------
    def _qdiscs(self, dev: str) -> list[dict]:
        return parse_qdiscs(self.run(["tc", "qdisc", "show", "dev", dev], None, False).stdout or "")

    def _default_kinds(self) -> set[str]:
        kinds = set(DEFAULT_KINDS)
        try:
            kinds.add(Path("/proc/sys/net/core/default_qdisc").read_text().strip())
        except OSError:
            pass
        return kinds

    @staticmethod
    def _root_is_ours(qd: list[dict]) -> bool:
        root = next((q for q in qd if q["parent"] == "root"), None)
        return bool(root and root["kind"] == "prio" and root["handle"] == "1:"
                    and any(q["kind"] == "netem" and q["handle"] == "40:" and q["parent"] == "1:4" for q in qd))

    def _ingress_is_ours(self, dev: str) -> bool:
        r = self.run(["tc", "filter", "show", "dev", dev, "parent", "ffff:"], None, False)
        return IFB in (r.stdout or "")

    def foreign_qdiscs(self, devs: list[str]) -> list[str]:
        """Qdiscs we must not replace, as readable "dev: kind handle" entries."""
        defaults = self._default_kinds()
        found = []
        for dev in devs:
            qd = self._qdiscs(dev)
            if self._root_is_ours(qd):
                continue  # leftover of ours: cleanup removes it
            root = next((q for q in qd if q["parent"] == "root"), None)
            if root and root["kind"] not in defaults:
                found.append(f"{dev}: {root['kind']} {root['handle']} (root)")
            else:
                # children of a default root (e.g. mq with cake per queue) count too
                for q in qd:
                    if q["parent"] not in ("root", "") and q["kind"] not in defaults and q["kind"] not in ("ingress", "clsact"):
                        found.append(f"{dev}: {q['kind']} {q['handle']} (under {q['parent']})")
                        break
            ing = next((q for q in qd if q["kind"] in ("ingress", "clsact")), None)
            if ing and not self._ingress_is_ours(dev):
                found.append(f"{dev}: {ing['kind']} {ing['handle']}")
        return found

    # ---------- setup / teardown ----------
    def setup(self, profile: dict) -> None:
        self.cleanup(quiet=True)
        self.ifaces = self.default_interfaces()
        if not self.ifaces:
            raise RuntimeError(tr("No network interface with a default route found"))
        foreign = self.foreign_qdiscs(self.ifaces)
        # bridges are optional: one with its own setup is left alone instead of refusing
        self.skipped = []
        for br in self.bridge_interfaces():
            if br in self.ifaces:
                continue
            if self.foreign_qdiscs([br]):
                self.skipped.append(br)
            else:
                self.ifaces.append(br)
        if foreign:
            self.ifaces = []
            raise RuntimeError(tr(
                "Existing traffic control setup found, not touched: {list}. PostScope only replaces the kernel's "
                "default qdiscs. Remove that setup first (e.g. tc qdisc del dev <dev> root) or run the simulation "
                "on another machine.", list="; ".join(foreign)))
        for mod in ("ifb", "sch_netem", "sch_prio", "cls_fw", "cls_matchall", "cls_flower", "act_mirred",
                    "act_connmark", "nft_socket", "nft_ct", "xt_cgroup", "xt_mark", "xt_conntrack"):
            self.run(["modprobe", "-q", mod], None, False)
        try:
            self._setup_cgroup()
            self._setup_egress_marking()
            self.run(["ip", "link", "add", IFB, "type", "ifb"], None, True)
            self.run(["ip", "link", "set", IFB, "up"], None, True)
            for dev in [*self.ifaces, IFB]:
                self.run(["tc", "qdisc", "add", "dev", dev, "root", "handle", "1:", "prio", "bands", "4", "priomap", *PRIOMAP], None, True)
                self.run(["tc", "qdisc", "add", "dev", dev, "parent", "1:4", "handle", "40:", "netem",
                          *netem_args(profile, direction="down" if dev == IFB else "up")], None, True)
                # other traffic keeps fair queuing / AQM like with the default qdisc (optional)
                for band in ("1", "2", "3"):
                    self.run(["tc", "qdisc", "add", "dev", dev, "parent", f"1:{band}", "handle", f"{band}0:", "fq_codel"], None, False)
            if self.egress != "ports":
                for dev in self.ifaces:
                    self.run(["tc", "filter", "add", "dev", dev, "parent", "1:", "protocol", "all", "prio", "1",
                              "handle", MARK, "fw", "flowid", "1:4"], None, True)
            self._setup_ingress()
            self._setup_loopback(profile)
        except Exception:
            self.cleanup(quiet=True)
            raise
        self.active = True
        if "ports" in (self.egress, self.ingress):
            self.sync_ports()

    def _setup_loopback(self, profile: dict) -> None:
        """Local test servers: needs the connection marks of nft-cgroup (replies of local servers
        are told apart from other loopback traffic by them). Optional: on failure lo stays as it is."""
        self.lo = False
        if self.egress != "nft-cgroup" or self.foreign_qdiscs([LO]):
            return
        # bands 1-3 as usual (priomap), 4 and 5 only through our filters
        ok = self._ok(["tc", "qdisc", "add", "dev", LO, "root", "handle", "1:", "prio", "bands", "5", "priomap", *PRIOMAP])
        ok = ok and self._ok(["tc", "qdisc", "add", "dev", LO, "parent", "1:4", "handle", "40:", "netem",
                              *netem_args(profile, direction="up")])
        ok = ok and self._ok(["tc", "qdisc", "add", "dev", LO, "parent", "1:5", "handle", "50:", "netem",
                              *netem_args(profile, direction="down")])
        ok = ok and self._ok(["tc", "filter", "add", "dev", LO, "parent", "1:", "protocol", "all", "prio", "1",
                              "handle", MARK, "fw", "flowid", "1:4"])
        ok = ok and self._ok(["tc", "filter", "add", "dev", LO, "parent", "1:", "protocol", "all", "prio", "2",
                              "handle", MARK_REPLY, "fw", "flowid", "1:5"])
        if ok:
            self.lo = True
        elif self._root_is_ours(self._qdiscs(LO)):
            self.run(["tc", "qdisc", "del", "dev", LO, "root"], None, False)

    def _setup_cgroup(self) -> None:
        if not (CG_ROOT / "cgroup.controllers").exists():
            return  # no cgroup v2: only the port method is possible
        self.orig_cgroup = self._cgroup_of(self.pid)
        cg = CG_ROOT / CGROUP
        cg.mkdir(exist_ok=True)
        (cg / "cgroup.procs").write_text(str(self.pid))

    def _setup_egress_marking(self) -> None:
        if self.orig_cgroup is not None and self._ok(["nft", "-f", "-"], NFT_SCRIPT):
            self.egress = "nft-cgroup"
            return
        if self.orig_cgroup is not None:
            ok = True
            for ipt in ("iptables", "ip6tables"):
                ok = ok and self._ok([ipt, "-t", "mangle", "-A", "OUTPUT", *XT_MATCH, "-j", "MARK", "--set-xmark", f"{MARK}/0xffffffff"])
            if ok:
                self.egress = "xt-cgroup"
                return
            self._remove_iptables()
        self.egress = "ports"

    def _setup_ingress(self) -> None:
        if self.egress == "nft-cgroup":
            ok = True
            for dev in self.ifaces:
                ok = ok and self._ok(["tc", "qdisc", "add", "dev", dev, "handle", "ffff:", "ingress"])
                ok = ok and self._ok(["tc", "filter", "add", "dev", dev, "parent", "ffff:", "protocol", "all", "prio", "1",
                                      "matchall", "action", "connmark", "action", "mirred", "egress", "redirect", "dev", IFB])
            if ok and self._ok(["tc", "filter", "add", "dev", IFB, "parent", "1:", "protocol", "all", "prio", "1",
                                "handle", MARK, "fw", "flowid", "1:4"]):
                self.ingress = "connmark"
                return
            for dev in self.ifaces:
                self.run(["tc", "qdisc", "del", "dev", dev, "ingress"], None, False)
        for dev in self.ifaces:
            self.run(["tc", "qdisc", "add", "dev", dev, "handle", "ffff:", "ingress"], None, True)
            self.run(["tc", "filter", "add", "dev", dev, "parent", "ffff:", "protocol", "all", "prio", "1",
                      "matchall", "action", "mirred", "egress", "redirect", "dev", IFB], None, True)
        self.ingress = "ports"

    # ---------- port-based classification ----------
    def _port_filter_cmds(self, port: int, handle: int, add: bool) -> list[str]:
        cmds = []
        targets = []
        if self.egress == "ports":
            targets += [(dev, "src_port") for dev in self.ifaces]
        if self.ingress == "ports":
            targets.append((IFB, "dst_port"))
        for dev, key in targets:
            for proto, prio in (("ip", PORT_PRIO_V4), ("ipv6", PORT_PRIO_V6)):
                if add:
                    cmds.append(f"filter add dev {dev} parent 1: protocol {proto} prio {prio} handle {handle} "
                                f"flower ip_proto tcp {key} {port} classid 1:4")
                else:
                    cmds.append(f"filter del dev {dev} parent 1: protocol {proto} prio {prio} handle {handle} flower")
        return cmds

    def sync_ports(self) -> None:
        """Called often by the helper: keep the port filters in line with the core's connections."""
        if not self.active or "ports" not in (self.egress, self.ingress):
            return
        now = core_ports(self.pid)
        cmds: list[str] = []
        for port in [p for p in self.ports if p not in now]:
            cmds += self._port_filter_cmds(port, self.ports.pop(port), add=False)
        for port in now - self.ports.keys():
            self.ports[port] = self._next_handle
            self._next_handle += 1
            cmds += self._port_filter_cmds(port, self.ports[port], add=True)
        if cmds:
            self.run(["tc", "-force", "-batch", "-"], "\n".join(cmds) + "\n", False)

    # ---------- changes / teardown ----------
    def apply(self, profile: dict, outage: bool = False) -> None:
        """Change the running netem qdiscs (one tc process for all devices: called up to 10x/s
        while a trace or drift runs)."""
        targets = [(dev, "1:4", "40:", "down" if dev == IFB else "up") for dev in [*self.ifaces, IFB]]
        if self.lo:
            targets += [(LO, "1:4", "40:", "up"), (LO, "1:5", "50:", "down")]
        lines = [" ".join(["qdisc", "change", "dev", dev, "parent", parent, "handle", handle, "netem",
                           *netem_args(profile, outage, direction)])
                 for dev, parent, handle, direction in targets]
        self.run(["tc", "-batch", "-"], "\n".join(lines) + "\n", True)

    def packet_count(self) -> int | None:
        """Packets that entered the core's netem bands so far (sent + queued + dropped, all devices).
        Changes as soon as a packet is queued, not only when it leaves. None = unknown."""
        r = self.run(["tc", "-s", "-j", "qdisc", "show"], None, False)
        if r.returncode != 0:
            return None
        try:
            data = json.loads(r.stdout or "[]")
        except ValueError:
            return None
        total = 0
        for q in data:
            if q.get("kind") == "netem" and q.get("handle") in ("40:", "50:"):
                total += int(q.get("packets") or 0) + int(q.get("qlen") or 0) + int(q.get("drops") or 0)
        return total

    def _remove_iptables(self) -> None:
        for ipt in ("iptables", "ip6tables"):
            self.run([ipt, "-t", "mangle", "-D", "OUTPUT", *XT_MATCH, "-j", "MARK", "--set-xmark", f"{MARK}/0xffffffff"], None, False)
            # rule of versions before the direction match
            self.run([ipt, "-t", "mangle", "-D", "OUTPUT", "-m", "cgroup", "--path", CGROUP, "-m", "comment",
                      "--comment", IPT_COMMENT, "-j", "MARK", "--set-xmark", f"{MARK}/0xffffffff"], None, False)

    def cleanup(self, quiet: bool = False) -> list[str]:
        """Remove everything we may have set up. Returns errors (ignored when quiet)."""
        errors: list[str] = []

        def run(cmd: list[str]) -> None:
            r = self.run(cmd, None, False)
            if r.returncode != 0 and not quiet:
                errors.append(f"{' '.join(cmd)}: {(r.stderr or '').strip()}")

        # only our own qdiscs; a foreign setup (or one added meanwhile) stays untouched
        devs = list(dict.fromkeys([*self.ifaces, *self.default_interfaces(), *self.bridge_interfaces(), LO]))
        for dev in devs:
            if self._root_is_ours(self._qdiscs(dev)):
                run(["tc", "qdisc", "del", "dev", dev, "root"])
            if self._ingress_is_ours(dev):
                run(["tc", "qdisc", "del", "dev", dev, "ingress"])
        if self._ok(["ip", "link", "show", IFB]):
            run(["ip", "link", "del", IFB])
        if self.egress in ("", "nft-cgroup"):
            run(["nft", "delete", "table", "inet", NFT_TABLE])
        if self.egress in ("", "xt-cgroup"):
            self._remove_iptables()
        cg = CG_ROOT / CGROUP
        if cg.exists():
            # move everything back (the core, plus anything it started meanwhile)
            target = CG_ROOT / (self.orig_cgroup or "/").lstrip("/") / "cgroup.procs"
            try:
                for p in (cg / "cgroup.procs").read_text().split():
                    try:
                        target.write_text(p)
                    except OSError:
                        (CG_ROOT / "cgroup.procs").write_text(p)
                cg.rmdir()
            except OSError as e:
                if not quiet:
                    errors.append(f"cgroup {cg}: {e}")
        self.active = False
        self.lo = False
        self.ports.clear()
        # first cleanup at setup runs before a method was chosen: keep "" so all methods get removed
        if not quiet:
            self.egress = self.ingress = ""
        return errors


def check_available() -> list[str]:
    """What is missing for the Linux backend (checked without root)."""
    import shutil

    missing = []
    for tool in ("tc", "ip", "pkexec"):
        if not shutil.which(tool, path=SEARCH_PATH):
            pkg = {"tc": "iproute2", "ip": "iproute2", "pkexec": "polkit (pkexec)"}[tool]
            missing.append(f"{tool} ({pkg})")
    return missing
