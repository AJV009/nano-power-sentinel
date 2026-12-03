"""Phases 1-4 together, wired like run.py (bookings, dashboard and queue install lines all active),
over real HTTP on 127.0.0.1 with the fake Jetson and hub and a fake clock. Starts from a phase-1
database (lease rows without the new columns). Usage: python3 tests/test_integration_broker.py"""

import http.client
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broker_fakes import FAILS, FakeHub, FakeJetson, build, call, check, serve   # noqa: E402
from compute_broker import routes_bookings, routes_dash, routes_queue, web      # noqa: E402
from compute_broker.store import Store                                           # noqa: E402

MON = 1797215400.0     # Mon 14 Dec 2026 08:00 IST


def phase1_db():
    """A database as phase 1 left it: one live and one ended lease, no queue columns."""
    path = os.path.join(tempfile.mkdtemp(), "broker.db")
    st = Store(path)
    st.add_lease(id="old00001", who="trading@pvt", what="replay", priority="normal", asked=MON - 600,
                 until=MON + 3000, state="ready", reason="", code="", ready_at=MON - 590, user=0, try_at=MON - 600)
    st.add_lease(id="old00002", who="ci", what="", priority="normal", asked=MON - 9000, until=MON - 5000,
                 state="ended", how="expired", ready_at=MON - 8900, ended_at=MON - 5000, user=0)
    st.log(MON - 600, "lease_created", "trading@pvt", "old00001")
    st.db.close()
    return path


def broker(db):
    clock = [MON]
    jet, hub = FakeJetson(), FakeHub(clock)
    jet.box = "awake"
    app = build(jet, hub, clock, db=db, mode="on", tz="Asia/Kolkata", box_ssh="ssh box")
    app.notifier, app.routes, app.tickers, app.calls = app.rec, [], [], []

    def runner(argv, timeout):
        app.calls.append(argv)
        return 0, "ok"
    routes_bookings.install(app)        # the three lines of run.py, same order
    routes_dash.install(app)
    routes_queue.install(app, runner=runner, spawn=lambda fn: fn())
    srv = serve(web.make_handler(app))
    return app, "http://127.0.0.1:%d" % srv.server_address[1], clock, jet


def tick_all(app, clock, seconds, step=30):
    """Advance the clock running every ticker the way run.py's loop does."""
    for _ in range(int(seconds // step)):
        clock[0] += step
        app.leases.tick(clock[0])
        app.idle.tick(clock[0])
        for _period, fn in app.tickers:
            fn(clock[0])


def migration(app, url):
    code, out = call(url, "GET", "/leases")
    old = out["leases"][0]
    check("phase-1 row is served with the new fields", (code, old["id"], old["exclusive"], old["pinned"],
          old["minutes"]), (200, "old00001", False, False, None))
    check("/queue, /decisions, /leases?all=1 work on old rows", (call(url, "GET", "/queue")[0],
          call(url, "GET", "/decisions")[0], len(call(url, "GET", "/leases?all=1")[1]["leases"])), (200, 200, 2))
    check("/usage counts the old leases", call(url, "GET", "/usage?range=24h")[1]["callers"][0]["who"] in
          ("trading@pvt", "ci"), True)


def booking_queue_flow(app, url, clock, jet):
    code, out = call(url, "POST", "/bookings", {"who": "amy", "what": "bench", "start": MON + 4 * 60,
                                                "minutes": 30, "exclusive": True, "priority": "high"})
    check("exclusive booking accepted", code, 200)
    bid = out["id"]
    tick_all(app, clock, 30)
    lid = app.bookings.get(bid)["lease_id"]
    q = call(url, "GET", "/queue")[1]
    check("its lease waits in GET /queue behind the phase-1 lease", ([x["id"] for x in q["queued"]],
          app.bookings.get(bid)["state"]), ([lid], "active"))
    dec = call(url, "GET", "/decisions")[1]["decisions"][0]
    check("conflict recorded with the fields the Log tab reads", sorted(k for k in dec if k in
          ("decision", "applied", "rejected", "source", "trigger", "ts")),
          ["applied", "decision", "rejected", "source", "trigger", "ts"])
    check("dashboard Wake allowed while the exclusive one only waits",
          call(url, "POST", "/box/wake", {"minutes": 60})[0], 200)
    call(url, "DELETE", "/leases/old00001")
    for x in call(url, "GET", "/leases")[1]["leases"]:
        if x["id"] != lid:
            call(url, "DELETE", "/leases/" + x["id"])
    check("releasing the shared leases grants the booking's lease", app.leases.get(lid)["state"], "ready")
    code, out = call(url, "POST", "/box/wake", {"minutes": 60})
    check("dashboard Wake refused while an exclusive lease holds the box", (code, out.get("code")),
          (409, "exclusive_held"))
    sleeps = jet.count("sleep")
    tick_all(app, clock, 70 * 60, step=60)
    check("booking done after its lease ran out", (app.bookings.get(bid)["state"], app.leases.get(lid)["state"]),
          ("done", "ended"))
    check("the idle rule then sleeps the box (mode on), once", jet.count("sleep") - sleeps, 1)


def paused_blocks_idle(app, url, clock, jet):
    code, p = call(url, "POST", "/leases", {"who": "bob", "what": "train", "minutes": 120, "priority": "low",
                                            "checkpointable": True, "pause_cmd": "kill -STOP 1",
                                            "resume_cmd": "kill -CONT 1"})
    code, q = call(url, "POST", "/leases", {"who": "amy", "minutes": 10, "priority": "high", "exclusive": True})
    app.queue._finish({"pause": [p["id"]], "grant": [q["id"]]}, app.queue.state(clock[0]), clock[0])
    check("pause ran over ssh with the command as one argument", app.calls[-1], ["ssh", "box", "kill -STOP 1"])
    app.queue.runner = lambda argv, t: (255, "ssh: connect timed out")
    call(url, "DELETE", "/leases/" + q["id"])
    check("resume failed -> still paused", app.leases.get(p["id"])["state"], "paused")
    sleeps = jet.count("sleep")
    tick_all(app, clock, 45 * 60, step=60)
    blockers = call(url, "GET", "/status")[1]["idle"]["blockers"]
    check("a paused lease keeps the box up and shows why", (jet.count("sleep") - sleeps,
          "a lease is paused (bob)" in blockers), (0, True))
    app.queue.runner = lambda argv, t: (0, "")
    tick_all(app, clock, 150)
    check("resume retried by the safety tick", app.leases.get(p["id"])["state"], "ready")


def odd_input(url):
    port = int(url.rsplit(":", 1)[1])
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    conn.putrequest("POST", "/leases")
    conn.putheader("Content-Length", "-1")
    conn.endheaders()
    check("negative Content-Length -> 400 at once", conn.getresponse().status, 400)
    check("GET /decisions?n=inf -> 400", call(url, "GET", "/decisions?n=inf")[0], 400)
    check("who as a list -> stored as text, not a 500", call(url, "POST", "/leases", {"who": ["x"], "minutes": 5})[0],
          200)
    code, out = call(url, "POST", "/bookings", {"who": "s", "start": MON + 5 * 86400 + 3600, "minutes": 60})
    check("Saturday booking refused with next_free", (code, out["code"], out["next_free"] > MON), (409, "saturday", True))
    check("GET /bookings huge range -> 400", call(url, "GET", "/bookings?from=0&to=1e12")[0], 400)


def main():
    app, url, clock, jet = broker(phase1_db())
    migration(app, url)
    booking_queue_flow(app, url, clock, jet)
    paused_blocks_idle(app, url, clock, jet)
    odd_input(url)
    print("\n%s" % ("ALL PASS" if not FAILS else "FAILED: %s" % FAILS))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
