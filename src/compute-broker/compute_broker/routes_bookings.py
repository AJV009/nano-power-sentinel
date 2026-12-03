"""HTTP routes and ticker for bookings (plug in with `routes_bookings.install(app)`):

  POST /bookings {who, what, start, minutes, priority?, repeat?, exclusive?}
  GET /bookings?from=&to=   GET /bookings/<id>   DELETE /bookings/<id>
A refused booking is 409 {"error", "code": saturday|past|clash, "next_free"}."""

from .bookings import SCHEMA, Bookings, Refused, clean

WEEK_S = 7 * 86400
RANGE_MAX_S = 400 * 86400   # a huge range would loop over every day (and overflow)
TICK_S = 30


def _epoch(query, name, default):
    try:
        return float(query[name]) if name in query else default
    except ValueError:
        raise ValueError("%s must be epoch seconds" % name)


def install(app):
    """Create the table, the Bookings object (app.bookings), the routes and the 30 s ticker."""
    app.store.ensure(SCHEMA)
    app.bookings = bk = Bookings(app)
    app.tickers.append((TICK_S, bk.tick))
    if hasattr(app.idle, "blockers_extra"):
        app.idle.blockers_extra.append(bk.idle_blockers)

    def route(app, method, parts, query, body, now):
        if not parts or parts[0] != "bookings":
            return None
        if len(parts) == 1 and method == "POST":
            who, what, start, minutes, priority, repeat, exclusive = clean(body())
            try:
                return 200, bk.create(who, what, start, minutes, now, priority, repeat, exclusive)
            except Refused as exc:
                return 409, {"error": str(exc), "code": exc.code, "next_free": exc.next_free}
        if len(parts) == 1 and method == "GET":
            frm, to = _epoch(query, "from", now), _epoch(query, "to", now + WEEK_S)
            if not (abs(frm - now) <= RANGE_MAX_S and 0 <= to - frm <= RANGE_MAX_S):
                raise ValueError("from/to must be within 400 days of now and at most 400 days apart")
            return 200, bk.listing(frm, to)
        if len(parts) == 2 and method in ("GET", "DELETE"):
            row = bk.get(parts[1])
            if row is None:
                raise LookupError("no such booking")
            return 200, bk.public(row) if method == "GET" else bk.cancel(parts[1], now)
        return None

    app.routes.append(route)
