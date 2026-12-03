"""Shared bits for tests/test_bookings.py: IST helpers, a broker rig on a local port, a POST helper."""

import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broker_fakes import build, call, serve   # noqa: E402
from compute_broker import routes_bookings, web   # noqa: E402

TZ = "Asia/Kolkata"
IST = timezone(timedelta(hours=5, minutes=30))
H, M = 3600, 60


def at(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=IST).timestamp()


MON = at(2026, 12, 7, 8)          # Monday 08:00 IST
FRI, SAT, SUN = at(2026, 12, 11, 10), at(2026, 12, 12, 10), at(2026, 12, 13, 10)


def rig(jet, hub, now=MON, real=False):
    """A broker with the bookings module on a local port: (app, url, clock)."""
    clock = [now]
    hub.clock = clock   # the fake hub reports "fresh" against this clock
    app = build(jet, hub, clock, mode="dry", tz=TZ)
    app.notifier = app.rec   # build() only names it `rec`; the real app calls it `notifier`
    app.routes, app.tickers = [], []
    if real:
        app.clock = time.time
    routes_bookings.install(app)
    srv = serve(web.make_handler(app))
    return app, "http://127.0.0.1:%d" % srv.server_address[1], clock


def book(url, who="a", start=MON + 2 * H, minutes=60, **kw):
    return call(url, "POST", "/bookings", dict(who=who, what="job", start=start, minutes=minutes, **kw))


