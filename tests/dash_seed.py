"""Local demo for the dashboard: a real broker on 127.0.0.1 with the fake Jetson and hub, seeded with
90 days of history, leases, log rows, and stand-ins for the bookings and queue routes (tasks A and B).
Usage: python3 tests/dash_seed.py [port]   (prints the URL; Ctrl-C stops). Not a test."""

import json
import math
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broker_fakes import FakeHub, FakeJetson, build, serve                  # noqa: E402
from compute_broker import history, routes_dash, web                         # noqa: E402

DAY = 86400


def seed_history(app, now):
    """8 days of per-minute-ish samples and vitals, then synthetic hour rows out to 90 days."""
    app.store.run("DELETE FROM sample")
    for t in range(int(now - 7.5 * DAY) // 60 * 60, int(now), 60):
        hr = (t % DAY) / 3600.0 + 5.5            # roughly local hour
        up = 9 <= hr % 24 < 13 or 20 <= hr % 24 < 23
        busy = (55 + 40 * math.sin(t / 2000.0)) if up else 0
        nums = {"box": "awake" if up else "hibernated", "gpu_busy_pct": round(max(0, busy), 1) if up else None,
                "load1": round(1 + 3 * abs(math.sin(t / 3000.0)), 2) if up else 0.05, "leases": 1 if up else 0}
        app.store.run("INSERT INTO sample VALUES(?,?)", (t, json.dumps(nums)))
        if up:
            app.store.run("INSERT INTO vital VALUES(?,?)", (t, json.dumps({
                "gpu_busy": nums["gpu_busy_pct"], "gpu_w": round(60 + busy * 1.7, 1), "gpu_c": round(45 + busy * 0.4, 1),
                "vram_mb": 4000 + busy * 300, "cpu_pct": round(10 + busy * 0.3, 1), "mem_gb": round(9 + busy * 0.1, 1),
                "wall_w": round(180 + busy * 2.2, 1)})))
    history.rollup(app.store, now, hours=int(7.5 * 24))
    start = int(now // 3600) * 3600 - 90 * DAY
    for h in range(start, int(now // 3600) * 3600 - int(7.5 * DAY), 3600):
        hr = (h % DAY) / 3600.0 + 5.5
        up = 8 <= hr % 24 < 14 and (h // DAY) % 6 != 0
        app.store.run("INSERT OR REPLACE INTO hour VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            h, 60.0 if up else 0.0, 60, 40.0 if up else None, 85.0 if up else None, 2.0 if up else 0.05, 5.0 if up else 0.1,
            150.0 if up else None, 68.0 if up else None, 2 if up else 0, 1 if hr % 24 == 8 and up else 0,
            1 if hr % 24 == 13 and up else 0, 330.0 if up else None))


def seed_leases(app, now):
    """Past leases from a few callers, plus a live one, a queued one and a paused one."""
    app.store.run("DELETE FROM lease")
    who = ["trading@pvt", "alice@laptop", "scheduler", "bob@g5", "owner (dashboard)", "ci@host"]
    for i in range(60):
        t = now - (i * 1.4 + 0.3) * 3600 * 1.9
        dur = (0.4 + (i * i % 7) * 0.5 + (i % 3 == 0) * 1.5) * 3600
        app.store.add_lease(id=uuid.uuid4().hex[:8], who=who[i % len(who)], what="job %d" % i, priority="normal",
                            asked=t - 60, until=t + dur, state="released", ready_at=t, ended_at=t + dur, how="released")
    for lid, w, state, what in (("live0001", "alice@laptop", "ready", "finetune run (long text to check wrapping on a phone screen)"),
                                ("live0002", "trading@pvt", "ready", "m1d replay"),
                                ("queued01", "bob@g5", "queued", "benchmark, wants the whole box"),
                                ("paused01", "ci@host", "paused", "nightly build")):
        app.store.add_lease(id=lid, who=w, what=what, priority="high" if lid == "live0001" else "normal", asked=now - 1800,
                            until=now + 5400, state=state, ready_at=now - 1700 if state in ("ready", "paused") else None, user=0)


def seed_log(app, now):
    """A spread of usage-log rows, one with markup to prove it is shown as text."""
    app.store.run("DELETE FROM log")
    kinds = ["lease_created", "wake_sent", "lease_ready", "lease_ended", "sleep", "would_sleep", "lease_refused", "idle_mode", "owner_sleep"]
    for i in range(120):
        app.store.log(now - i * 1900, kinds[i % len(kinds)], ["alice@laptop", "broker", "trading@pvt"][i % 3], "detail line %d" % i)
    app.store.log(now - 5, "lease_created", "<img src=x onerror=alert(1)>", "<b>bold?</b> should show as plain text")


class Stand:
    """Stand-ins for task A (bookings) and task B (queue) routes, enough to drive every panel."""

    def __init__(self, app):
        self.app, self.books = app, []
        app.store.add_columns("lease", {"pinned": "INTEGER"})

    def add_book(self, who, what, start, minutes, prio="normal", repeat="", excl=False):
        self.books.append({"id": uuid.uuid4().hex[:6], "who": who, "what": what, "start": start, "minutes": minutes,
                           "priority": prio, "repeat": repeat, "exclusive": excl})

    def occ(self, a, b):
        out = []
        for k in self.books:
            for d in range(-14, 15) if k["repeat"] else [0]:
                s = k["start"] + d * DAY
                if k["repeat"] == "weekdays" and time.gmtime(s + 19800).tm_wday >= 5:
                    continue
                if a <= s < b or a < s + k["minutes"] * 60 <= b:
                    out.append(dict(k, start=s, end=s + k["minutes"] * 60, series=k["id"]))
        return out

    def route(self, app, method, parts, query, body, now):
        """Route callable in the broker's signature."""
        if parts[:1] == ["bookings"]:
            if method == "GET":
                return 200, {"bookings": self.occ(float(query["from"]), float(query["to"])), "blocked": []}
            if method == "DELETE" and len(parts) == 2:
                self.books = [k for k in self.books if k["id"] != parts[1]]
                return 200, {"ok": True}
            if method == "POST":
                b = body()
                if time.gmtime(b["start"] + 19800).tm_wday == 5:
                    return 409, {"error": "no bookings on Saturday", "code": "saturday", "next_free": b["start"] + DAY}
                if b["start"] < now - 60:
                    return 409, {"error": "in the past", "code": "past", "next_free": now + 3600}
                self.add_book(b["who"], b["what"], b["start"], b["minutes"], b.get("priority", "normal"), b.get("repeat", ""), b.get("exclusive"))
                return 200, self.books[-1]
        if parts == ["queue"] and method == "GET":
            rows = self.app.store.rows("SELECT * FROM lease WHERE state IN ('queued','paused')")
            return 200, {"queued": [r for r in rows if r["state"] == "queued"], "paused": [r for r in rows if r["state"] == "paused"], "running": False}
        if parts == ["decisions"] and method == "GET":
            return 200, {"decisions": [
                {"id": 1, "ts": now - 600, "trigger": "bob@g5 wants exclusive", "source": "claude",
                 "decision_json": json.dumps({"grant": ["queued01"], "pause": ["live0002"], "ask_owner": None,
                                              "reasons": "bob's benchmark outranks the replay, which is checkpointable"}),
                 "applied_json": json.dumps(["queued01"]), "rejected_json": json.dumps([["pause live0002", "protected caller (trading)"]])},
                {"id": 2, "ts": now - 7200, "trigger": "lease ended", "source": "rule",
                 "decision_json": json.dumps({"grant": ["x1"], "reasons": "oldest queued lease first"}), "applied_json": "[]", "rejected_json": "[]"}]}
        if len(parts) == 3 and parts[0] == "leases" and parts[2] in ("pin", "resume") and method == "POST":
            if parts[2] == "pin":
                self.app.store.run("UPDATE lease SET pinned=? WHERE id=?", (1 if body().get("pinned") else 0, parts[1]))
            else:
                self.app.store.run("UPDATE lease SET state='ready' WHERE id=?", (parts[1],))
            return 200, {"ok": True}
        if parts == ["status"] and method == "GET":    # pinned flags on the lease objects, as task B will add
            st = routes_dash.status(self.app, now)
            pins = {r["id"]: r["pinned"] or 0 for r in self.app.store.rows("SELECT id, pinned FROM lease")}
            st["leases"] = [dict(x, pinned=pins.get(x["id"], 0)) for x in st["leases"]]
            return 200, st
        return None


def make(port=0, standins=True):
    """Build the seeded demo broker; returns (app, url, jet, hub)."""
    clock = [time.time()]
    jet, hub = FakeJetson(), FakeHub(clock)
    jet.box = "awake"
    app = build(jet, hub, clock, mode="dry")
    app.clock = time.time
    app.cfg["tz"] = "Asia/Kolkata"
    app.routes, app.tickers = [], []
    hub.push = None
    hub.snap["box"]["vitals"].update(
        gpu={"busy_pct": 63, "power_w": 168.4, "temp_junction_c": 71, "vram_used_mb": 21500, "vram_total_mb": 49152},
        cpu={"util_pct": 18.2, "temp_c": 54}, mem={"used_gb": 23.4, "total_gb": 64})
    hub.snap["box"]["vitals"]["activity"].update(gpu_busy_pct=63, user_idle_s=5)
    now = time.time()
    stand = Stand(app)
    seed_leases(app, now)
    routes_dash.install(app)
    if standins:
        app.routes.insert(0, stand.route)
        d0 = int(now // DAY) * DAY
        stand.add_book("trading@pvt", "m1d replay", d0 + DAY + 4 * 3600, 120, "high", "weekdays", True)
        stand.add_book("alice@laptop", "finetune", d0 + DAY + 8 * 3600, 240, "normal")
        stand.add_book("owner", "gaming", d0 + 3 * DAY + 14 * 3600, 180, "owner", "", True)
    seed_history(app, now)
    seed_log(app, now)
    srv = serve(web.make_handler(app))
    return app, "http://127.0.0.1:%d" % srv.server_address[1], jet, hub


if __name__ == "__main__":
    app, url, jet, hub = make()
    print("demo broker:", url, flush=True)
    try:
        while True:
            app.leases.tick(time.time())
            time.sleep(5)
    except KeyboardInterrupt:
        pass
