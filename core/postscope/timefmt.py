"""Date/time display for reports, same options as the UI (settings ui.time_zone / date_format / show_ms)."""
from __future__ import annotations

import time
from datetime import datetime, timezone, tzinfo

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment,misc]
    ZoneInfoNotFoundError = Exception  # type: ignore[assignment,misc]


def _zone(name: str | None) -> tzinfo | None:
    """None = local time of this machine."""
    if not name or name == "local":
        return None
    if name.upper() == "UTC":
        return timezone.utc
    if ZoneInfo is None:
        return None
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None  # unknown zone: fall back to local time


def fmt_ts(ts: float, ui: dict | None = None, with_date: bool = True) -> str:
    ui = ui or {}
    tz = _zone(ui.get("time_zone"))
    d = datetime.fromtimestamp(ts, tz) if tz else datetime.fromtimestamp(ts)
    fmt = ui.get("date_format", "iso")
    ms = f".{d.microsecond // 1000:03d}" if ui.get("show_ms", True) else ""
    if fmt == "us":
        h12 = d.hour % 12 or 12
        clock = f"{h12:02d}:{d.minute:02d}:{d.second:02d}{ms} {'PM' if d.hour >= 12 else 'AM'}"
        date = f"{d.month:02d}/{d.day:02d}/{d.year}"
    else:
        clock = f"{d.hour:02d}:{d.minute:02d}:{d.second:02d}{ms}"
        date = f"{d.day:02d}.{d.month:02d}.{d.year}" if fmt == "eu" else f"{d.year}-{d.month:02d}-{d.day:02d}"
    out = f"{date} {clock}" if with_date else clock
    if tz is not None:
        out += " " + (d.tzname() or "")
    return out.strip()


def now_str(ui: dict | None = None) -> str:
    return fmt_ts(time.time(), {**(ui or {}), "show_ms": False})
