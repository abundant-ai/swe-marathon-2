"""Depots, their local time and their business days.

All instants in 3.0 are timezone-aware UTC datetimes. A depot's business day ends at its cut-off
hour (local time): an instant at or after the cut-off belongs to the next business day.
"""

from __future__ import annotations

import datetime as _dt
from zoneinfo import ZoneInfo

from . import _context
from .transport import Client


class Depot:
    __slots__ = ("code", "cutoff_hour", "tz")

    def __init__(self, code: str, tz: str, cutoff_hour: int):
        self.code = code
        self.tz = ZoneInfo(tz)
        self.cutoff_hour = cutoff_hour

    def __repr__(self) -> str:
        return f"Depot({self.code})"


def get(client: Client, code: str, *, case_insensitive: bool = False) -> Depot:
    """Look a depot up by its code. Codes are matched exactly unless case_insensitive=True."""
    if case_insensitive:
        code = code.upper()
    record = client.get(f"/depots/{code}")
    return Depot(record["code"], record["tz"], int(record["cutoff_hour"]))


def now(depot: Depot | None = None) -> _dt.datetime:
    """The current instant, as an aware UTC datetime. ``depot`` is accepted for symmetry."""
    return _context.utcnow()


def local_now(depot: Depot) -> _dt.datetime:
    """The depot's wall-clock time as a naive datetime."""
    return _context.utcnow().astimezone(depot.tz).replace(tzinfo=None)


def local_date(depot: Depot, instant: _dt.datetime | None = None) -> _dt.date:
    """The calendar date at the depot for ``instant`` (default: now)."""
    instant = instant or _context.utcnow()
    return instant.astimezone(depot.tz).date()


def business_date(depot: Depot, instant: _dt.datetime | None = None) -> _dt.date:
    """The depot's business date for ``instant`` (default: now), after its cut-off hour."""
    local = (instant or _context.utcnow()).astimezone(depot.tz)
    day = local.date()
    if local.hour >= depot.cutoff_hour:
        day += _dt.timedelta(days=1)
    return day
