"""Bookings (phase 2): calrules, the HTTP API, clash/Saturday rules, the booking->lease ticker,
the idle blocker and the new w7900 CLI commands. Fake clock, real HTTP on 127.0.0.1, nothing live.
Usage: python3 tests/test_bookings.py"""

import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broker_fakes import FAILS, FakeHub, FakeJetson, call, check   # noqa: E402
from bookings_cli_checks import cli_tests, when_tests   # noqa: E402
from bookings_review_checks import review_tests   # noqa: E402
from bookings_rig import FRI, H, IST, M, MON, SAT, SUN, TZ, at, book, rig   # noqa: E402
from compute_broker import calrules   # noqa: E402


def calrules_tests():
    check("is_saturday Fri/Sat/Sun", [calrules.is_saturday(t, TZ) for t in (FRI, SAT, SUN)], [False, True, False])
    check("Saturday boundary: 23:59 vs 00:00 IST", (calrules.is_saturday(at(2026, 12, 12, 23, 59), TZ),
          calrules.is_saturday(at(2026, 12, 13), TZ)), (True, False))
    check("spans_saturday: Fri 23:00 for 2h", calrules.spans_saturday(at(2026, 12, 11, 23), 120, TZ), True)
    check("spans_saturday: Fri 21:00 for 3h ends at midnight", calrules.spans_saturday(at(2026, 12, 11, 21), 180, TZ), False)
    check("spans_saturday: Fri 22:00 for 50h covers all of it", calrules.spans_saturday(at(2026, 12, 11, 22), 3000, TZ), True)
    check("spans_saturday: Sat start", calrules.spans_saturday(SAT, 30, TZ), True)
    check("spans_saturday: Fri 10:00 for 24h ends in Saturday", calrules.spans_saturday(FRI, 1440, TZ), True)
    nxt = lambda s, r: datetime.fromtimestamp(calrules.next_start(s, r, TZ), IST)   # noqa: E731
    check("next_start daily Mon -> Tue", nxt(MON, "daily").day, 8)
    check("next_start daily Fri skips Sat -> Sun", (nxt(FRI, "daily").day, nxt(FRI, "daily").hour), (13, 10))
    check("next_start weekdays Fri -> Mon", nxt(FRI, "weekdays").day, 14)
    check("next_start weekly +7 days, same time", (nxt(MON, "weekly").day, nxt(MON, "weekly").hour), (14, 8))
    check("next_start one-off is None", calrules.next_start(MON, "", TZ), None)
    nf = datetime.fromtimestamp(calrules.next_free(SAT, 60, TZ), IST)
    check("next_free from Saturday 10:00 -> Sunday 10:00", (nf.day, nf.hour), (13, 10))
    nf = datetime.fromtimestamp(calrules.next_free(at(2026, 12, 11, 23), 120, TZ), IST)
    check("next_free from Fri 23:00 for 2h skips Saturday -> Sunday 23:00", (nf.day, nf.hour), (13, 23))
    b = calrules.blocked(MON, MON + 14 * 86400, TZ)
    check("blocked: two Saturdays in 14 days", [datetime.fromtimestamp(x["start"], IST).day for x in b], [12, 19])
    check("blocked: entry shape", (b[0]["kind"], b[0]["end"] - b[0]["start"], bool(b[0]["label"])), ("saturday", 86400, True))
    check("blocked: a range inside a Saturday still reports it", len(calrules.blocked(SAT, SAT + 60, TZ)), 1)


def api_tests(jet, hub):
    app, url, clock = rig(jet, hub)
    code, b = book(url, priority="high", exclusive=True)
    check("POST /bookings: 200 with the booking", (code, b["state"], b["priority"], b["exclusive"], b["end"] - b["start"]),
          (200, "booked", "high", True, H))
    check("GET /bookings/<id>", call(url, "GET", "/bookings/" + b["id"])[1]["id"], b["id"])
    code, lst = call(url, "GET", "/bookings")
    check("GET /bookings: default range lists it, blocked has the Saturday", (code, len(lst["bookings"]), len(lst["blocked"])), (200, 1, 1))
    check("GET /bookings?from&to outside the range is empty", len(call(url, "GET", "/bookings?from=%d&to=%d" % (MON + 9 * 86400, MON + 10 * 86400))[1]["bookings"]), 0)
    check("GET unknown booking: 404", call(url, "GET", "/bookings/nope")[0], 404)
    check("DELETE unknown booking: 404", call(url, "DELETE", "/bookings/nope")[0], 404)
    check("bad minutes: 400", book(url, minutes=0)[0], 400)
    check("bad priority: 400", book(url, priority="god")[0], 400)
    check("bad repeat: 400", book(url, repeat="hourly")[0], 400)
    check("missing who: 400", call(url, "POST", "/bookings", {"start": MON + H, "minutes": 5})[0], 400)
    check("string start: 400", book(url, start="soon")[0], 400)
    code, out = book(url, start=MON - 120)
    check("past: 409 code past", (code, out["code"]), (409, "past"))
    check("start 30 s ago is allowed", book(url, who="z", start=MON - 30, minutes=5)[0], 200)

    code, out = book(url, start=SAT)
    nf = datetime.fromtimestamp(out["next_free"], IST)
    check("Saturday start: 409 saturday, next_free Sunday same time", (code, out["code"], nf.day, nf.hour), (409, "saturday", 13, 10))
    code, out = book(url, start=at(2026, 12, 11, 23), minutes=120)
    check("runs into Saturday: 409 saturday", (code, out["code"]), (409, "saturday"))
    check("weekly on a Saturday: 409", book(url, start=SAT, repeat="weekly")[1]["code"], "saturday")
    check("daily ending Friday 23:00-01:00 is refused too", book(url, start=at(2026, 12, 10, 23), minutes=120, repeat="daily")[1]["code"], "saturday")
    check("Friday 21:00 for 3h (ends at midnight) is fine", book(url, start=at(2026, 12, 11, 21), minutes=180)[0], 200)
    check("Sunday is fine", book(url, start=SUN)[0], 200)
    check("all refusals stored nothing", len(app.store.rows("SELECT id FROM booking")), 4)


def clash_tests(jet, hub):
    app, url, clock = rig(jet, hub)
    s = MON + 2 * H
    first = book(url, who="a", start=s, exclusive=True)[1]
    check("overlap, neither exclusive: both fine", (book(url, who="p", start=s + 1800 + 86400)[0], book(url, who="q", start=s + 1800 + 86400)[0]), (200, 200))
    check("overlap with an exclusive one, other not exclusive: clash", book(url, who="b", start=s + 1800)[1]["code"], "clash")
    code, out = book(url, who="b", start=s + 1800, exclusive=True)
    check("equal priority: first wins, newcomer refused, next_free = its end", (code, out["code"], out["next_free"]), (409, "clash", s + H))
    check("lower priority newcomer refused", book(url, who="b", start=s, priority="low", exclusive=True)[1]["code"], "clash")
    check("adjacent (starts when the other ends) is no clash", book(url, who="b", start=s + H, exclusive=True)[0], 200)
    code, hi = book(url, who="boss", start=s + 600, priority="high", exclusive=True)
    old = call(url, "GET", "/bookings/" + first["id"])[1]
    check("higher priority bumps the existing one", (code, old["state"], old["reason"]), (200, "cancelled", "bumped by " + hi["id"]))
    check("...and its owner gets an info push", ("info", "Booking bumped") in app.rec.sent, True)
    check("bumped booking no longer listed", first["id"] in [x["id"] for x in call(url, "GET", "/bookings")[1]["bookings"]], False)
    check("owner beats high", book(url, who="me", start=s + 600, priority="owner", exclusive=True)[0], 200)
    rep = book(url, who="r", start=at(2026, 12, 8, 14), repeat="daily", exclusive=True)[1]
    code, out = book(url, who="x", start=at(2026, 12, 13, 14, 30), exclusive=True)
    check("a repeat is checked over its next occurrences: clash on day 6", (code, out["code"]), (409, "clash"))
    check("a one-off at another time of day is fine", book(url, who="x", start=at(2027, 1, 20, 18), exclusive=True)[0], 200)
    book(url, who="m", start=at(2026, 12, 14, 9), exclusive=True)
    code, out = book(url, who="y", start=at(2026, 12, 7, 8, 30), repeat="weekly", exclusive=True)
    check("repeat refused when its 2nd occurrence clashes", (code, out["code"]), (409, "clash"))
    check("series untouched by the refused attempts", call(url, "GET", "/bookings/" + rep["id"])[1]["state"], "booked")


def repeat_tests(jet, hub):
    app, url, clock = rig(jet, hub)
    daily = book(url, start=MON + H, repeat="daily")[1]
    week = book(url, who="w", start=MON + 2 * H, repeat="weekdays")[1]
    wk = book(url, who="k", start=MON + 3 * H, repeat="weekly")[1]
    lst = call(url, "GET", "/bookings?to=%d" % (MON + 14 * 86400))[1]["bookings"]
    days = lambda sid: [datetime.fromtimestamp(x["start"], IST).day for x in lst if x["series"] == sid]   # noqa: E731
    check("daily over 14 days skips both Saturdays", days(daily["id"]), [7, 8, 9, 10, 11, 13, 14, 15, 16, 17, 18, 20])
    check("weekdays: Mon to Fri only", days(week["id"]), [7, 8, 9, 10, 11, 14, 15, 16, 17, 18])
    check("weekly: same weekday", days(wk["id"]), [7, 14])
    check("occurrences carry start, end, series", (lst[0]["end"] - lst[0]["start"], lst[0]["series"]), (H, daily["id"]))
    check("DELETE a series cancels all of it", (call(url, "DELETE", "/bookings/" + daily["id"])[1]["state"],
          len([x for x in call(url, "GET", "/bookings?to=%d" % (MON + 14 * 86400))[1]["bookings"] if x["series"] == daily["id"]])), ("cancelled", 0))


def ticker_tests(jet, hub):
    app, url, clock = rig(jet, hub)
    jet.box = "awake"
    bk = app.bookings
    one = book(url, who="solo", start=MON + 20 * M, minutes=30)[1]
    clock[0] = MON + 14 * M
    bk.tick(clock[0])
    check("more than 5 min before: still booked, no lease", (call(url, "GET", "/bookings/" + one["id"])[1]["state"], app.leases.active()), ("booked", []))
    clock[0] = MON + 15 * M
    bk.tick(clock[0])
    row = call(url, "GET", "/bookings/" + one["id"])[1]
    lease = app.leases.get(row["lease_id"])
    check("5 min before: becomes an active lease of minutes+5", (row["state"], lease["who"], lease["until"] - lease["asked"], lease["priority"]), ("active", "solo", 35 * M, "normal"))
    check("lease ends exactly when the booking ends", lease["until"], one["end"])
    clock[0] = one["end"] + 1
    app.leases.tick(clock[0])
    bk.tick(clock[0])
    check("lease ended -> booking done", call(url, "GET", "/bookings/" + one["id"])[1]["state"], "done")

    clock[0] = MON
    rep = book(url, who="rep", start=MON + 10 * M, minutes=20, repeat="daily")[1]
    clock[0] = MON + 6 * M
    bk.tick(clock[0])
    rows = app.store.rows("SELECT * FROM booking WHERE who='rep' ORDER BY created, start")
    ser = [r for r in rows if r["id"] == rep["id"]][0]
    occ = [r for r in rows if r["id"] != rep["id"]][0]
    check("repeat: occurrence is its own active row with repeat ''", (occ["state"], occ["repeat"], occ["series"], bool(occ["lease_id"])), ("active", "", rep["id"], True))
    check("repeat: series stays booked, start moved a day on", (ser["state"], ser["start"]), ("booked", MON + 10 * M + 86400))
    bk.tick(clock[0])
    check("repeat: a second tick does not fire twice", len(app.store.rows("SELECT id FROM booking WHERE who='rep'")), 2)
    check("repeat: list = the fired occurrence + 5 later days in the 7-day window", len([x for x in call(url, "GET", "/bookings")[1]["bookings"] if x["series"] == rep["id"]]), 6)
    clock[0] = MON + 11 * H
    app.leases.tick(clock[0])
    bk.tick(clock[0])
    check("repeat occurrence done after its lease", app.store.rows("SELECT state FROM booking WHERE id=?", (occ["id"],))[0]["state"], "done")
    call(url, "DELETE", "/bookings/" + rep["id"])

    clock[0] = MON
    jet.refuse("held", False, "held by the owner")
    miss = book(url, who="late", start=MON + 3 * M, minutes=10)[1]
    app.rec.sent.clear()
    bk.tick(clock[0])
    row = call(url, "GET", "/bookings/" + miss["id"])[1]
    check("wake refused for good -> missed with the reason + action push", (row["state"], row["reason"], ("action", "Booking missed") in app.rec.sent),
          ("missed", "held by the owner", True))
    jet.wake_reply = (200, {"ok": True, "sent": True})

    clock[0] = MON
    late = book(url, who="down", start=MON + 10 * M, minutes=10)[1]
    clock[0] = MON + 10 * M + 16 * M
    bk.tick(clock[0])
    row = call(url, "GET", "/bookings/" + late["id"])[1]
    check("found more than 15 min late -> missed, no lease", (row["state"], row["lease_id"], "down" in [x["who"] for x in app.leases.active()]), ("missed", None, False))

    clock[0] = MON + 2 * H
    live = book(url, who="live", start=clock[0] + 4 * M, minutes=30)[1]
    bk.tick(clock[0])
    lid = call(url, "GET", "/bookings/" + live["id"])[1]["lease_id"]
    check("cancel an active booking releases its lease", (call(url, "DELETE", "/bookings/" + live["id"])[1]["state"], app.leases.get(lid)["how"]), ("cancelled", "released"))
    clock[0] += 3 * H
    bk.tick(clock[0])
    check("a cancelled booking never fires again", call(url, "GET", "/bookings/" + live["id"])[1]["state"], "cancelled")


def idle_tests(jet, hub):
    app, url, clock = rig(jet, hub)
    hub.push = None
    book(url, who="soon", start=MON + 30 * M, minutes=30)
    app.idle.tick(clock[0])
    check("idle blocker: a booking starts in 30 min", "a booking starts in 30 min" in app.idle.blockers, True)
    clock[0] += 10 * M
    app.idle.tick(clock[0])
    check("...counts down", "a booking starts in 20 min" in app.idle.blockers, True)
    app2, _u, clock2 = rig(jet, hub)
    app2.bookings.create("far", "", MON + 3 * H, 30, MON)
    app2.idle.tick(clock2[0])
    check("a booking 3 h away does not block", [b for b in app2.idle.blockers if "booking" in b], [])
    check("evaluate() still works with its old three arguments", __import__("compute_broker.idle", fromlist=["x"]).evaluate(
        {"fresh": False, "why": "x"}, [], app.cfg)[0], ["state unknown: x"])


def main():
    jet, hub = FakeJetson(), FakeHub([MON])
    calrules_tests()
    when_tests()
    for fn in (api_tests, clash_tests, repeat_tests, ticker_tests, idle_tests, cli_tests, review_tests):
        jet.box, jet.wake_reply = "hibernated", (200, {"ok": True, "sent": True})
        fn(jet, hub)
    print("\n%s" % ("ALL PASS" if not FAILS else "FAILED: %s" % ", ".join(FAILS)))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
