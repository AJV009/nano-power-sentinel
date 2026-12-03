"""Regression checks for the phase-2 review (3 Dec): a 24 h booking fires, a bad row does not stop
the rest, a booking whose lease stays queued is missed at its end, and range limits. Called from
tests/test_bookings.py."""

from broker_fakes import call, check
from bookings_rig import H, M, MON, book, rig


def review_tests(jet, hub):
    jet.box = "awake"
    app, url, clock = rig(jet, hub)
    long_ = book(url, who="long", start=MON + 3 * M, minutes=1440)[1]["id"]
    short = book(url, who="short", start=MON + 4 * M, minutes=30)[1]["id"]
    app.bookings.tick(clock[0])
    got = [app.bookings.get(b)["state"] for b in (long_, short)]
    lease = app.leases.get(app.bookings.get(long_)["lease_id"])
    check("review: a 1440-min booking fires (lease capped at 1440) and the next one too",
          (got, lease["state"], lease["until"] - clock[0]), (["active", "active"], "ready", 1440 * 60))

    # one row that raises must not stop the bookings after it
    app, url, clock = rig(jet, hub)
    a = book(url, who="a", start=MON + 2 * M, minutes=30)[1]["id"]
    b = book(url, who="b", start=MON + 3 * M, minutes=30)[1]["id"]
    real = app.leases.create

    def flaky(who, *args, **kw):
        if who == "a":
            raise RuntimeError("boom")
        return real(who, *args, **kw)
    app.leases.create = flaky
    app.bookings.tick(clock[0])
    check("review: a failing booking does not block the next one", (app.bookings.get(a)["state"],
          app.bookings.get(b)["state"]), ("booked", "active"))

    # an exclusive booking behind a shared lease: queued, then missed at the end of its slot
    app, url, clock = rig(jet, hub)
    shared = app.leases.create("shared", "job", 600, clock[0])["id"]
    x = book(url, who="x", start=MON + 3 * M, minutes=30, exclusive=True, priority="high")[1]["id"]
    app.bookings.tick(clock[0])
    lid = app.bookings.get(x)["lease_id"]
    check("review: the booking's lease is queued behind the shared one, deadline = slot end",
          (app.leases.get(lid)["state"], app.leases.get(lid)["until"]), ("queued", MON + 33 * M))
    clock[0] = MON + 34 * M
    app.leases.tick(clock[0])
    app.bookings.tick(clock[0])
    row = app.bookings.get(x)
    check("review: never granted -> missed with the reason", (row["state"], row["reason"], app.leases.get(shared)["state"]),
          ("missed", "it stayed queued behind another lease", "ready"))

    # range limits: a huge GET range or a start years ahead is a 400, not a stuck thread or a 500
    code, out = call(url, "GET", "/bookings?from=0&to=1e11")
    check("review: GET /bookings with a huge range -> 400", code, 400)
    check("review: GET /bookings?to=nan -> 400", call(url, "GET", "/bookings?to=nan")[0], 400)
    check("review: start 5 years ahead -> 400", book(url, start=MON + 5 * 365 * 24 * H)[0], 400)
    check("review: start 1e300 -> 400", book(url, start=1e300)[0], 400)
