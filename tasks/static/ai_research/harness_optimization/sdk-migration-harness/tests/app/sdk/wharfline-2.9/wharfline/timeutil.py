"""Depot-local time. Datetimes are naive and in the depot's local time."""

import datetime as _dt

from . import _context


def depot_now(depot):
    """The depot's wall-clock time, naive."""
    return _context.utcnow().astimezone(depot.tz).replace(tzinfo=None)


def depot_today(depot):
    """The depot's working day: the local date, moved to the next day from the cut-off hour on."""
    local = depot_now(depot)
    day = local.date()
    if local.hour >= depot.cutoff_hour:
        day += _dt.timedelta(days=1)
    return day
