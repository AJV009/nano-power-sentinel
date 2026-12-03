"""compute-broker: leases, the idle rule, the HTTP API and the w7900 CLI.

A fake Jetson and a fake hub run as real http.server threads on ephemeral loopback ports; the
test mutates what they answer. The real Leases / Idle / web handler are driven with an injected
clock (no real sleeping beyond a fraction of a second). Nothing leaves 127.0.0.1.
Helpers: tests/broker_fakes.py (fakes), tests/broker_http_checks.py (API, notifier, CLI).
Usage: python3 tests/test_broker.py"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broker_fakes import FAILS, FakeHub, FakeJetson, build, check, good_snap, ticks, T0   # noqa: E402
from broker_http_checks import cli_tests, notify_tests, web_tests              # noqa: E402
from compute_broker.jetson import Jetson                                       # noqa: E402


def main():
    clock = [T0]
    jet, hub = FakeJetson(), FakeHub(clock)
    app = build(jet, hub, clock)
    L = app.leases

    # --- lease life cycle ---------------------------------------------------
    lease = L.create("alice@host", "train", 120, clock[0])
    check("create: wake ok, box not up -> waking", lease["state"], "waking")
    check("create: id is 8 hex chars", len(lease["id"]) == 8 and int(lease["id"], 16) >= 0, True)
    check("create: Jetson was asked once with who/why", jet.calls[0], ("wake", {"who": "alice@host", "why": "train"}))
    L.tick(clock[0] + 5)
    check("waking stays waking while the box is down", L.get(lease["id"])["state"], "waking")
    jet.box = "awake"
    clock[0] += 10
    L.tick(clock[0])
    got = L.get(lease["id"])
    check("waking -> ready when the box is awake", (got["state"], got["ready_at"]), ("ready", clock[0]))
    L.release(lease["id"], clock[0] + 1)
    got = L.get(lease["id"])
    check("release ends it with how=released", (got["state"], got["how"]), ("ended", "released"))
    check("release twice is harmless", L.release(lease["id"], clock[0] + 2)["how"], "released")

    jet.box = "awake"
    fast = L.create("a", "x", 5, clock[0])
    check("box already awake -> ready at once", fast["state"], "ready")
    L.release(fast["id"], clock[0])

    # --- waiting -> ready when the Jetson stops refusing --------------------
    jet.box = "hibernated"
    jet.refuse("below_gate", True, "battery 53%, needs 85%")
    n0 = jet.count("wake")
    w = L.create("bob", "nightly", 600, clock[0])
    check("transient refusal -> waiting with the reason", (w["state"], w["reason"]), ("waiting", "battery 53%, needs 85%"))
    check("no push for a transient refusal", app.rec.sent, [])
    clock[0] += 10
    L.tick(clock[0])
    check("no retry before 30 s", jet.count("wake"), n0 + 1)
    clock[0] += 25
    L.tick(clock[0])
    check("retry after 30 s, still refused, still waiting", (jet.count("wake"), L.get(w["id"])["state"]), (n0 + 2, "waiting"))
    check("a repeated reason is logged once",
          len([r for r in app.store.recent_log(100, "lease_waiting") if w["id"] in r["detail"]]), 1)
    jet.wake_reply = (200, {"ok": True, "sent": True})
    clock[0] += 31
    L.tick(clock[0])
    check("Jetson stops refusing -> waking", L.get(w["id"])["state"], "waking")
    jet.box = "awake"
    clock[0] += 5
    L.tick(clock[0])
    check("then ready by itself", L.get(w["id"])["state"], "ready")

    # --- two leases, one released: box stays leased -------------------------
    other = L.create("carol", "second", 60, clock[0])
    L.release(other["id"], clock[0])
    check("two leases, one released: one still active", [x["id"] for x in L.active()], [w["id"]])
    app.idle.tick(clock[0])
    check("...and the idle rule is blocked by it", any("lease" in b for b in app.idle.blockers), True)

    # --- outage takes the box: lease goes back to waiting, not ended --------
    jet.box = "hibernated"
    jet.refuse("on_battery", True, "the UPS is on battery")
    clock[0] += 5
    L.tick(clock[0])
    got = L.get(w["id"])
    check("ready lease, box lost -> waiting (not ended)", (got["state"], got["ended_at"]), ("waiting", None))
    clock[0] += 5
    L.tick(clock[0])
    check("...and retried at the next tick", L.get(w["id"])["code"], "on_battery")
    jet.wake_reply = (200, {"ok": True, "sent": True})
    jet.box = "awake"
    clock[0] += 31
    L.tick(clock[0])
    clock[0] += 5
    L.tick(clock[0])
    check("...and ready again when power is back", L.get(w["id"])["state"], "ready")
    L.release(w["id"], clock[0])

    # --- non-transient refusal ----------------------------------------------
    jet.box = "hibernated"
    jet.refuse("held", False, "held by the owner")
    r = L.create("dave", "x", 30, clock[0])
    got = L.get(r["id"])
    check("non-transient refusal -> refused, ended_at set", (got["state"], got["reason"], got["ended_at"] is not None),
          ("refused", "held by the owner", True))
    check("...with an action notification", app.rec.sent, [("action", "W7900 wake refused")])
    check("refused lease is not active", L.active(), [])
    app.rec.sent.clear()
    jet.wake_reply = (200, {"ok": True, "sent": True})
    u = L.create("eve", "x", 30, clock[0], user=True)
    check("user flag is passed to the Jetson", jet.calls[-1][1].get("user"), True)
    L.release(u["id"], clock[0])

    # --- no_response, expiry, GPU-busy note ---------------------------------
    jet.box = "hibernated"
    s = L.create("fay", "slow", 60, clock[0])
    clock[0] += 301
    L.tick(clock[0])
    check("waking > 5 min -> waiting, reason no_response", (L.get(s["id"])["state"], L.get(s["id"])["code"]),
          ("waiting", "no_response"))
    L.release(s["id"], clock[0])
    jet.box = "awake"
    x = L.create("gus", "short", 1, clock[0])
    clock[0] += 61
    L.tick(clock[0])
    check("expiry -> ended/expired", (L.get(x["id"])["state"], L.get(x["id"])["how"]), ("ended", "expired"))
    check("expiry with an idle GPU sends nothing", app.rec.sent, [])
    hub.snap["box"]["vitals"]["gpu"]["busy_pct"] = 40
    y = L.create("hal", "short", 1, clock[0])
    clock[0] += 61
    L.tick(clock[0])
    check("expiry with GPU busy -> info 'Lease over, GPU busy'", app.rec.sent, [("info", "Lease over, GPU busy")])
    hub.snap["box"]["vitals"]["gpu"]["busy_pct"] = 0
    check("renew an ended lease is a Conflict", _raises(lambda: L.renew(y["id"], 10, clock[0])), "Conflict")
    z = L.create("ida", "renewme", 10, clock[0])
    before = L.get(z["id"])["until"]
    check("renew extends until", L.renew(z["id"], 30, clock[0])["until"], before + 1800)
    L.release(z["id"], clock[0])

    # --- bad minutes ----------------------------------------------------------
    for bad in (None, 0, 100000, "abc", True, 1441, -5):
        check("minutes %r rejected" % (bad,), "minutes" in _raises_msg(lambda: L.create("q", "q", bad, clock[0])), True)

    # --- idle rule ---------------------------------------------------------------
    jet.box = "awake"
    app.store.kv_set("idle_mode", "on")
    for name, bad, undo in [
        ("input", lambda: hub.act(user_idle_s=5.0), lambda: hub.act(user_idle_s=900.0)),
        ("GPU load", lambda: hub.act(gpu_busy_pct=60) or hub.snap["box"]["vitals"]["gpu"].update(busy_pct=60),
         lambda: hub.snap["box"]["vitals"]["gpu"].update(busy_pct=0) or hub.act(gpu_busy_pct=0)),
        ("stale hub", lambda: setattr(hub, "push", clock[0] - 100), lambda: setattr(hub, "push", None)),
        ("hub down", lambda: setattr(hub, "fail", True), lambda: setattr(hub, "fail", False)),
        ("Windows", lambda: hub.snap["box"].update(state="other_os"), lambda: hub.snap["box"].update(state="awake")),
        ("unknown idle (null)", lambda: hub.act(user_idle_s=None), lambda: hub.act(user_idle_s=900.0)),
        ("on battery", lambda: hub.snap["ups"].update(on_battery=True), lambda: hub.snap["ups"].update(on_battery=False)),
        ("park", lambda: hub.snap["park"].update(phase="draining"), lambda: hub.snap["park"].update(phase=None)),
        ("load", lambda: hub.act(load15=1.5), lambda: hub.act(load15=0.1)),
        ("inhibitor", lambda: hub.act(inhibited=True), lambda: hub.act(inhibited=False)),
        ("GPU process", lambda: hub.act(gpu_procs=[{"pid": 5, "comm": "python"}]), lambda: hub.act(gpu_procs=[])),
    ]:
        a = build(jet, hub, clock, mode="on")
        jet.calls.clear()
        ticks(a, clock, 20)
        bad()
        ticks(a, clock, 1)
        undo()
        ticks(a, clock, 29)
        check("idle timer resets on %s: no sleep after 29 quiet min" % name, jet.count("sleep"), 0)
        ticks(a, clock, 2)
        check("...and sleeps once the full window has passed again (%s)" % name, jet.count("sleep"), 1)
    hub.snap["box"]["vitals"].pop("activity")
    a = build(jet, hub, clock, mode="on")
    jet.calls.clear()
    ticks(a, clock, 40)
    check("no activity report: never sleeps, says so", (jet.count("sleep"), a.idle.blockers),
          (0, ["no activity report from the box"]))
    hub.snap = good_snap()

    a = build(jet, hub, clock, mode="on")
    jet.calls.clear()
    ticks(a, clock, 30)
    check("first quiet tick + 29 min: no sleep yet", jet.count("sleep"), 0)
    ticks(a, clock, 1)
    check("30 quiet minutes: sleep asked as broker", jet.calls[-1], ("sleep", {"who": "broker", "why": "idle 30 min"}))
    check("sleep logged and notified routine", (a.store.recent_log(1)[0]["kind"], a.rec.sent[-1]),
          ("sleep", ("routine", "W7900 asleep (idle)")))
    check("idle_since reset after the attempt", a.idle.idle_since, None)
    ig = hub.snap["box"]["vitals"]["activity"]
    ig["gpu_procs"] = [{"pid": 1, "comm": "Xorg"}]
    a2 = build(jet, hub, clock, mode="on")
    ticks(a2, clock, 1)
    check("ignored GPU process (Xorg) does not block", a2.idle.blockers, [])
    ig["gpu_procs"] = []

    # dry / off / mode override
    d = build(jet, hub, clock, mode="dry")
    jet.calls.clear()
    ticks(d, clock, 100)
    check("dry mode never calls sleep", jet.count("sleep"), 0)
    check("dry mode logs 'would sleep' once per idle stretch", len(d.store.recent_log(100, "would_sleep")), 1)
    check("status shows mode and no blockers", (d.idle.status(clock[0])["mode"], d.idle.status(clock[0])["blockers"]), ("dry", []))
    d.idle.set_mode("off", clock[0])
    jet.calls.clear()
    ticks(d, clock, 100)
    check("kv mode wins over env; off does nothing", (d.idle.mode(), jet.count("sleep")), ("off", 0))
    check("a bad mode is rejected", _raises(lambda: d.idle.set_mode("maybe", clock[0])), "ValueError")

    # refused sleep logged once per reason per stretch
    jet.sleep_reply = (409, {"ok": False, "refused": "user_active", "detail": "someone is typing"})
    r = build(jet, hub, clock, mode="on")
    ticks(r, clock, 100)
    check("refused sleep: one log row for the reason across several attempts",
          len(r.store.recent_log(100, "sleep_refused")), 1)
    jet.sleep_reply = (409, {"ok": False, "refused": "inhibited", "detail": "held"})
    ticks(r, clock, 40)
    check("a different reason is logged too", len(r.store.recent_log(100, "sleep_refused")), 2)
    jet.sleep_reply = (200, {"ok": True})

    # samples
    s = build(jet, hub, clock, mode="dry")
    ticks(s, clock, 3)
    check("one sample row per tick", len(s.store.samples()), 3)
    check("sample has blockers + numbers", sorted(json.loads(s.store.samples()[0]["json"]))[:3],
          ["blockers", "box", "gpu_busy_pct"])
    clock[0] += 8 * 86400
    ticks(s, clock, 1)
    check("samples older than 7 days are dropped", len(s.store.samples()), 1)

    # idle blocked while a lease is waiting
    jet.box = "awake"
    b = build(jet, hub, clock, mode="on")
    lz = b.leases.create("zed", "hold", 600, clock[0])
    jet.calls.clear()
    ticks(b, clock, 40)
    check("an active lease blocks idle sleep", jet.count("sleep"), 0)
    b.leases.release(lz["id"], clock[0])

    # --- restart keeps leases, restarts the idle timer ---------------------------
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "b.db")
    p = build(jet, hub, clock, db=db, mode="on")
    keep = p.leases.create("kay", "survive", 600, clock[0])
    ticks(p, clock, 10)
    check("before restart idle_since is set only without lease", p.idle.idle_since, None)
    p.leases.release(keep["id"], clock[0])
    keep = p.leases.create("kay", "survive", 600, clock[0])
    p.store.kv_set("idle_mode", "on")
    p.leases.release(keep["id"], clock[0])
    ticks(p, clock, 12)
    check("idle timer running before restart", p.idle.idle_since is not None, True)
    keep = p.leases.create("kay", "survive", 600, clock[0])
    p2 = build(jet, hub, clock, db=db, mode="on")
    check("restart: lease survives", p2.leases.get(keep["id"])["state"], "ready")
    check("restart: idle timer starts from zero", p2.idle.idle_since, None)
    check("restart: stored idle mode kept", p2.idle.mode(), "on")
    p2.leases.release(keep["id"], clock[0])

    web_tests(jet, hub, clock)
    notify_tests(tmp)
    check("Jetson client never raises on a dead port", Jetson("http://127.0.0.1:1", 1).wake("a", "b"),
          {"ok": False, "refused": "jetson_unreachable", "transient": True,
           "detail": Jetson("http://127.0.0.1:1", 1).wake("a", "b")["detail"]})
    cli_tests(jet, hub)

    print("\n%s" % ("ALL PASS" if not FAILS else "FAILED: %s" % ", ".join(FAILS)))
    sys.exit(1 if FAILS else 0)


def _raises(fn):
    try:
        fn()
    except Exception as exc:
        return type(exc).__name__
    return None


def _raises_msg(fn):
    try:
        fn()
    except Exception as exc:
        return str(exc)
    return ""


if __name__ == "__main__":
    main()
