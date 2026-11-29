"""Packet-level network simulation (Linux: tc netem via a pkexec root helper)."""
from .manager import NetSim
from .profile import PRESETS, normalize

__all__ = ["NetSim", "PRESETS", "normalize"]
