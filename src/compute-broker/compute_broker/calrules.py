"""Calendar rules, pure functions of epoch seconds and a time-zone name (no clock, no I/O).

The Saturday rule: the weekly power cut is unpredictable, so nothing may be booked to start or
run on a Saturday in the broker's zone. Repeats keep the same wall-clock time across days."""

from datetime import datetime, time as dtime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:      # pragma: no cover - Python < 3.9
    ZoneInfo = None

SAT, SUN = 5, 6
FALLBACK = {"Asia/Kolkata": timezone(timedelta(hours=5, minutes=30))}


def zone(tz):
    """A tzinfo for a zone name (a tzinfo passes through); India has a fixed-offset fallback."""
    if not isinstance(tz, str):
        return tz
    try:
        return ZoneInfo(tz)
    except Exception:
        if tz in FALLBACK:
            return FALLBACK[tz]
        raise ValueError("unknown time zone %r" % tz)


def local(ts, tz):
    """Epoch -> aware datetime in the zone."""
    return datetime.fromtimestamp(ts, zone(tz))


def is_saturday(ts, tz):
    """True when the instant falls on a Saturday in the zone."""
    return local(ts, tz).weekday() == SAT


def blocked(frm, to, tz):
    """The Saturdays overlapping [frm, to) as [{start, end, kind, label}] (whole local days)."""
    z = zone(tz)
    day = local(frm, z).date()
    out = []
    while True:
        begin = datetime.combine(day, dtime(0, 0), z)
        if begin.timestamp() >= to:
            return out
        end = datetime.combine(day + timedelta(days=1), dtime(0, 0), z)
        if day.weekday() == SAT and end.timestamp() > frm:
            out.append({"start": begin.timestamp(), "end": end.timestamp(), "kind": "saturday",
                        "label": "Saturday: no bookings (power cut)"})
        day += timedelta(days=1)


def spans_saturday(start, minutes, tz):
    """True when any part of [start, start + minutes) is on a Saturday."""
    return bool(blocked(start, start + minutes * 60, tz))


def _plus_days(ts, days, tz):
    """The same wall-clock time `days` later."""
    return (local(ts, tz) + timedelta(days=days)).timestamp()


def next_start(start, repeat, tz):
    """The next occurrence of a repeating booking, or None for a one-off.
    daily skips Saturday, weekdays is Monday to Friday, weekly is +7 days."""
    if repeat == "weekly":
        return _plus_days(start, 7, tz)
    if repeat not in ("daily", "weekdays"):
        return None
    skip = (SAT,) if repeat == "daily" else (SAT, SUN)
    nxt = _plus_days(start, 1, tz)
    while local(nxt, tz).weekday() in skip:
        nxt = _plus_days(nxt, 1, tz)
    return nxt


def next_free(start, minutes, tz):
    """The same clock time on the next day whose slot does not touch a Saturday."""
    nxt = _plus_days(start, 1, tz)
    while spans_saturday(nxt, minutes, tz):
        nxt = _plus_days(nxt, 1, tz)
    return nxt
