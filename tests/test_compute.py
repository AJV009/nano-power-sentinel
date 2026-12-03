#!/usr/bin/env python3
"""Compute broker, phase 1, Jetson side (docs/COMPUTE-BROKER.md):

1. the `idle` cause: a planned down ("Box asleep (idle)"), recovered after a
   restart, never pushed by ups-dash (the broker sends its own push).
2. the compute actions: every refusal code, the safety invariants of spec §3,
   and the odd inputs (empty body, junk body, no snapshot yet).

Drives the real ups_dash code; only the collector, the magic packet and
box_hibernate are faked, so no network is touched.   Usage: python3 tests/test_compute.py"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "ups-dash")
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp()
os.environ["UPS_DASH_WAKE_HOLD"] = os.path.join(_TMP, "wake-hold")
os.environ["UPS_DASH_LEDGER_DIR"] = os.path.join(_TMP, "ledger")

from ups_dash import cause as C, compute, control, hold, notify_events_states as NES   # noqa: E402
from ups_dash import boxpoll, server, settings, states as S                           # noqa: E402
from ups_dash.store import Store                                                       # noqa: E402

FAILS = []
NOW = time.time()


def check(name, got, want):
    ok = got == want
    print("  %s  %-66s -> %s" % ("PASS" if ok else "FAIL", name, got if ok else "%r (want %r)" % (got, want)))
    if not ok:
        FAILS.append(name)


def code(r):
    return r[0] if r else None


print("1. the idle cause")
TUN = {"wake_charge_pct": 85}
ups_ok = {"ok": True, "flags": ["OL"], "charge": 95.0, "on_battery": False}   # a LIST, as upsblock builds it
st = S.classify(ups_ok, "hibernated", S.CAUSE_IDLE, TUN)
check("classify: idle is MANUAL_DOWN 'Box asleep (idle)'", (st["state"], st["short"]),
      (S.MANUAL_DOWN, "Box asleep (idle)"))
check("idle is a manual cause", S.CAUSE_IDLE in S.MANUAL_CAUSES, True)
check("idle has a label", S.CAUSE_LABEL[S.CAUSE_IDLE],
      "it was idle, so the compute broker put it to sleep")
check("manual hibernate short text unchanged",
      S.classify(ups_ok, "hibernated", S.CAUSE_MANUAL_HIBERNATE, TUN)["short"], "Box off (by you)")
check("events catalog has the three compute events",
      [(S.meta(k)["severity"], S.meta(k)["priority"], S.meta(k)["notify"])
       for k in (S.COMPUTE_WAKE, S.COMPUTE_SLEEP, S.COMPUTE_REFUSED)], [("ok", "low", False)] * 3)

t = C.CauseTracker()
for i in range(5):
    t.update(NOW + i, "awake", False)
t.declare_intent(S.CAUSE_IDLE, NOW + 5)
check("intent idle then silence -> idle", t.update(NOW + 40, "unreachable", False), S.CAUSE_IDLE)
check("an outage that starts after it leaves idle", t.update(NOW + 400, "unreachable", True), S.CAUSE_IDLE)


class Box(boxpoll.BoxStateMixin):
    def __init__(self):
        self._box_seen = 1.0
        self.lan = type("L", (), {"want": lambda s, w: None, "verdict": lambda s, n: None})()
        self.cause = C.CauseTracker()
        self.learner = type("L", (), {"last_hibernate_signal": 0})()
        self.box = type("B", (), {"last_error": "timed out"})()


b = Box()
b.cause.cause = S.CAUSE_IDLE
check("idle cause reads 'hibernated'", b._box_state(9999, {"ok": True, "load_pct": 0})[0], "hibernated")

store = Store(os.path.join(_TMP, "t.db"))
store.add_event(NOW, S.COMPUTE_SLEEP, None, {"who": "x"})
r = C.CauseTracker()
check("restart recovery from compute_sleep -> idle", r.recover_from_store(store, now=NOW + 60), S.CAUSE_IDLE)
store.add_event(NOW + 100, "box_log", None, {"msg": "System returned from sleep operation 'hibernate'."})
check("a resume line after it -> None", C.CauseTracker().recover_from_store(store, now=NOW + 200), None)
store2 = Store(os.path.join(_TMP, "t2.db"))
store2.add_event(NOW, S.COMPUTE_SLEEP, None, {})
store2.add_event(NOW + 20, "box_log", None, {"msg": "Performing sleep operation 'hibernate'..."})
check("the box's own sleep line after compute_sleep keeps idle",
      C.CauseTracker().recover_from_store(store2, now=NOW + 60), S.CAUSE_IDLE)


def pushes(cause, short):
    prev = {"state": {"state": S.NOMINAL}}
    curr = {"state": S.classify(ups_ok, "hibernated", cause, TUN), "down_cause": cause}
    return [e[0] for e in NES.state_events(prev, curr, NOW)]


check("entering MANUAL_DOWN by idle: no push", S.BOX_HIBERNATED_MANUAL in pushes(S.CAUSE_IDLE, ""), False)
check("entering MANUAL_DOWN by hand: still pushed", S.BOX_HIBERNATED_MANUAL in pushes(S.CAUSE_MANUAL_HIBERNATE, ""), True)

print("2. compute actions: pure rules")
GOOD_ACT = {"ts": NOW, "user_idle_s": 3600.0, "inhibited": False}


def snap(state="awake", ups=None, park=None, cut=False, act=GOOD_ACT, gate=85.0):
    return {"ts": NOW, "ups": ups_ok if ups is None else ups,
            "box": {"state": state, "vitals": {"activity": act} if act is not None else {}},
            "park": {"phase": park}, "ups_cut": {"active": cut},
            "wake_hold": None, "tunables": {"wake_charge_pct": gate}}


check("wake ok", code(compute.can_wake(snap("hibernated"), None)), None)
check("wake: ups_unreadable (no snapshot)", code(compute.can_wake(None, None)), "ups_unreadable")
check("wake: ups_unreadable (ups not ok)", code(compute.can_wake(snap("hibernated", {"ok": False}), None)), "ups_unreadable")
check("wake: on_battery", code(compute.can_wake(snap("hibernated", dict(ups_ok, on_battery=True, flags=["OB", "DISCHRG"])), None)), "on_battery")
check("wake: output_off", code(compute.can_wake(snap("hibernated", dict(ups_ok, flags=["OL", "OFF"])), None)), "output_off")
check("wake: parked", code(compute.can_wake(snap("hibernated", park="parked"), None)), "parked")
check("wake: below_gate", code(compute.can_wake(snap("hibernated", dict(ups_ok, charge=40.0)), None)), "below_gate")
check("wake: below_gate follows the tunable", code(compute.can_wake(snap("hibernated", gate=99.0), None)), "below_gate")
check("wake: held", code(compute.can_wake(snap("hibernated"), {"ts": 1, "reason": "x"})), "held")
check("wake: held is lifted by user", code(compute.can_wake(snap("hibernated"), {"ts": 1}, user=True)), None)
check("wake: other_os", code(compute.can_wake(snap("other_os"), None)), "other_os")
check("wake: transient flags", [compute.can_wake(snap("hibernated", dict(ups_ok, charge=1.0)), None)[2],
                                compute.can_wake(snap("hibernated"), {"ts": 1})[2],
                                compute.can_wake(snap("other_os"), None)[2]], [True, False, False])
FLOOR = 1800
check("sleep ok", code(compute.can_sleep(snap(), FLOOR, NOW)), None)
check("sleep: not_awake", code(compute.can_sleep(snap("hibernated"), FLOOR, NOW)), "not_awake")
check("sleep: other_os", code(compute.can_sleep(snap("other_os"), FLOOR, NOW)), "other_os")
check("sleep: on_battery", code(compute.can_sleep(snap(ups=dict(ups_ok, on_battery=True)), FLOOR, NOW)), "on_battery")
check("sleep: ups_unreadable", code(compute.can_sleep(snap(ups={"ok": False}), FLOOR, NOW)), "ups_unreadable")
check("sleep: ups_unreadable (no snapshot)", code(compute.can_sleep(None, FLOOR, NOW)), "ups_unreadable")
check("sleep: parked", code(compute.can_sleep(snap(park="armed"), FLOOR, NOW)), "parked")
check("sleep: cut_in_flight", code(compute.can_sleep(snap(cut=True), FLOOR, NOW)), "cut_in_flight")
check("sleep: no_activity_report (absent)", code(compute.can_sleep(snap(act=None), FLOOR, NOW)), "no_activity_report")
check("sleep: no_activity_report (stale)", code(compute.can_sleep(snap(act=dict(GOOD_ACT, ts=NOW - 600)), FLOOR, NOW)), "no_activity_report")
check("sleep: user_active (recent)", code(compute.can_sleep(snap(act=dict(GOOD_ACT, user_idle_s=60.0)), FLOOR, NOW)), "user_active")
check("sleep: user_active (null = unknown)", code(compute.can_sleep(snap(act=dict(GOOD_ACT, user_idle_s=None)), FLOOR, NOW)), "user_active")
check("sleep: inhibited", code(compute.can_sleep(snap(act=dict(GOOD_ACT, inhibited=True)), FLOOR, NOW)), "inhibited")
check("sleep: exactly at the floor is idle", code(compute.can_sleep(snap(act=dict(GOOD_ACT, user_idle_s=1800.0)), FLOOR, NOW)), None)

print("3. compute actions: handle() on a fake collector")
CALLS = {"wol": 0, "hib": 0}


def fake_wol(*a, **k):
    CALLS["wol"] += 1
    return True, "sent"


def fake_hib(url, *a, **k):
    CALLS["hib"] += 1
    return True, {"ok": True}


control.magic_packet, control.box_hibernate = fake_wol, fake_hib


class Eps(object):
    id, current = None, None


class Col(object):
    def __init__(self, s):
        self.s, self.cause, self.episodes = s, C.CauseTracker(), Eps()
        self.box = type("B", (), {"base": "http://box.invalid:9009"})()

    def snapshot(self):
        return self.s


def events(kind):
    return [dict(json.loads(e["detail"] or "{}"), ts=e["ts"]) for e in store.recent_events(500) if e["kind"] == kind]


def run(action, body, s):
    CALLS["wol"] = CALLS["hib"] = 0
    return compute.handle(action, body, Col(s), store)


hold.clear_hold()
p, c = run("wake", {"who": "m1d", "why": "trading"}, snap("hibernated"))
check("wake sends the packet", (c, p.get("ok"), p.get("sent"), CALLS["wol"]), (200, True, True, 1))
check("wake logged as compute_wake", [e.get("who") for e in events(S.COMPUTE_WAKE)][:1], ["m1d"])
p, c = run("wake", {"who": "m1d", "why": "t"}, snap("awake"))
check("wake on an awake box: already, no packet", (c, p.get("already"), CALLS["wol"]), (200, "awake", 0))
col = Col(snap("hibernated"))
col.episodes.current = {"id": 3, "kind": "box_absent"}
CALLS["wol"] = 0
p, c = compute.handle("wake", {"who": "w", "why": "x"}, col, store)
check("wake while the box_absent episode is open succeeds (spec gap)", (c, CALLS["wol"]), (200, 1))
for name, s, want in (("on_battery", snap("hibernated", dict(ups_ok, on_battery=True)), "on_battery"),
                      ("below_gate", snap("hibernated", dict(ups_ok, charge=10.0)), "below_gate"),
                      ("parked", snap("hibernated", park="parked"), "parked"),
                      ("output_off", snap("hibernated", dict(ups_ok, flags=["OL", "OFF"])), "output_off"),
                      ("ups_unreadable", None, "ups_unreadable"),
                      ("other_os", snap("other_os"), "other_os")):
    p, c = run("wake", {"who": "w", "why": "x"}, s)
    check("invariant 1: wake refused, %s, no packet" % name, (c, p.get("refused"), CALLS["wol"]), (409, want, 0))
check("refusals are stored as compute_refused", len(events(S.COMPUTE_REFUSED)) >= 6, True)
check("refusal row has action/who/why/refused", sorted(k for k in events(S.COMPUTE_REFUSED)[0] if k != "ts"),
      ["action", "refused", "who", "why"])

hold.set_hold("hibernated from the dashboard")
p, c = run("wake", {"who": "m1d", "why": "x"}, snap("hibernated"))
check("invariant 4: wake with a hold needs user:true", (c, p.get("refused"), p.get("transient"), CALLS["wol"]), (409, "held", False, 0))
check("invariant 4: the hold is still there", hold.get_hold() is not None, True)
p, c = run("wake", {"who": "owner", "why": "x", "user": True}, snap("hibernated"))
check("invariant 4: user:true wakes and clears the hold", (c, CALLS["wol"], hold.get_hold()), (200, 1, None))

col = Col(snap())
p, c = compute.handle("sleep", {"who": "broker", "why": "idle 30 min"}, col, store)
check("sleep ok: hibernate called once", (c, p.get("ok"), CALLS["hib"]), (200, True, 1))
check("invariant 5: sleep places no wake hold", hold.get_hold(), None)
check("invariant 5: intent is idle, so the drop is planned",
      col.cause.update(NOW + 50, "unreachable", False), S.CAUSE_IDLE)
check("invariant 5: sleep logged as compute_sleep", len(events(S.COMPUTE_SLEEP)) >= 2, True)
for name, s, want in (("windows", snap("other_os"), "other_os"),
                      ("outage (invariant 2)", snap(ups=dict(ups_ok, on_battery=True, flags=["OB"])), "on_battery"),
                      ("user typing", snap(act=dict(GOOD_ACT, user_idle_s=5.0)), "user_active"),
                      ("already asleep", snap("hibernated"), "not_awake"),
                      ("cut in flight", snap(cut=True), "cut_in_flight")):
    p, c = run("sleep", {"who": "broker", "why": "x"}, s)
    check("invariant 2/3: sleep refused, %s, box untouched" % name, (c, p.get("refused"), CALLS["hib"]), (409, want, 0))
check("sleep refusal leaves no hold", hold.get_hold(), None)

CALLS["hib"] = 0
control.box_hibernate = lambda url, *a, **k: (False, {"error": "refused"})
col = Col(snap())
p, c = compute.handle("sleep", {"who": "b", "why": "x"}, col, store)
check("failed hibernate: 502, intent withdrawn", (c, p.get("ok"), col.cause._intent), (502, False, None))
control.box_hibernate = fake_hib

print("4. odd inputs")
p, c = run("wake", {}, snap("hibernated"))
check("{} body accepted, logged as who '?'", (c, events(S.COMPUTE_WAKE)[0]["who"]), (200, "?"))
p, c = run("wake", "junk", snap("hibernated"))
check("non-dict body treated as empty", c, 200)
p, c = run("wake", None, None)
check("no snapshot yet: wake refuses ups_unreadable, never raises", (c, p.get("refused")), (409, "ups_unreadable"))
p, c = run("sleep", {}, None)
check("no snapshot yet: sleep refuses, never raises", (c, p.get("refused")), (409, "ups_unreadable"))
p, c = run("sleep", {"who": 5, "why": ["x"]}, snap("other_os"))
check("odd who/why types do not raise", c, 409)
p, c = run("bogus", {}, snap())
check("unknown action 404", c, 404)
check("status without a snapshot does not raise", compute.status(Col(None))["box"], "unknown")
stt = compute.status(Col(snap("hibernated")))
check("status shape", sorted(stt), ["box", "can_sleep", "can_wake", "charge", "hold", "ssh", "wake_gate"])
check("status values", (stt["box"], stt["can_wake"], stt["can_sleep"], stt["ssh"], stt["wake_gate"], stt["charge"]),
      ("hibernated", None, "not_awake", False, 85.0, 95.0))
check("invariant 6: nothing here depends on a broker", hasattr(settings, "COMPUTE_BROKER_URL"), False)
check("settings: idle floor default 1800", settings.COMPUTE_IDLE_SEC, 1800)

print("5. HTTP routes")
H = server.make_handler(Col(snap()), store)
srv = server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = "http://127.0.0.1:%d" % srv.server_address[1]


def call(path, data=None, raw=None):
    body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
    req = urllib.request.Request(url + path, data=body, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.getcode(), json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


CALLS["hib"] = 0
c, j = call("/api/compute/status")
check("GET /api/compute/status", (c, j["box"], j["can_sleep"]), (200, "awake", None))
c, j = call("/api/compute/sleep", {"who": "t", "why": "t"})
check("POST /api/compute/sleep", (c, j.get("ok"), CALLS["hib"]), (200, True, 1))
c, j = call("/api/compute/wake", raw=b"not json")
check("POST non-JSON body: no crash", (c, j.get("already")), (200, "awake"))
c, j = call("/api/compute/nope", {})
check("POST unknown compute action", c, 404)
c, j = call("/api/other", {})
check("POST outside /api/control and /api/compute still 404", c, 404)
srv.shutdown()

print("6. review additions")
check("wake: held is told before below_gate", code(compute.can_wake(snap("hibernated", dict(ups_ok, charge=10.0)), {"ts": 1})), "held")
check("wake: a cut in flight refuses", code(compute.can_wake(dict(snap("hibernated"), ups_cut={"active": True}), None)), "cut_in_flight")

from ups_dash import notify_events as NE   # noqa: E402
lb = lambda lbf, ob: {"ups": {"low_battery": lbf, "on_battery": ob, "ok": True}}
kinds = lambda p, c: [e[0] for e in NE._battery_flags(p, c, 1.0)]
check("LB on mains (OL LB at 100 %) sends nothing", kinds(lb(False, False), lb(True, False)), [])
check("LB on battery still alerts", kinds(lb(False, True), lb(True, True)), [S.LOW_BATTERY])
check("mains fails while LB was already up: alerts then", kinds(lb(True, False), lb(True, True)), [S.LOW_BATTERY])

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
