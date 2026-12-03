#!/usr/bin/env python3
"""2026-12-02 fixes, driven through the real code:

1. A box that hibernates ITSELF on mains (it logs "Performing sleep operation")
   is SELF_SLEEP, a planned down -- not "Box unreachable" (110 false alarms).
2. A sleeping box's NIC answers ARP: "firewalled" (on the LAN, silent) needs
   the box to draw power before it means another OS.
3. Inside a long episode, 1 Hz only while something is happening.

Usage: python3 tests/test_box_down.py"""
import json
import os
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "ups-dash")
sys.path.insert(0, ROOT)
_TMP = tempfile.mkdtemp()
os.environ["UPS_DASH_WAKE_HOLD"] = os.path.join(_TMP, "wake-hold")
os.environ["UPS_DASH_LEDGER_DIR"] = os.path.join(_TMP, "ledger")

from ups_dash import boxpoll, cause as C, collector as COL, states as S   # noqa: E402
from ups_dash.store import Store                                           # noqa: E402

FAILS = []
SLEEP = {"unit": "systemd-hibernate", "msg": "Performing sleep operation 'hibernate'..."}
RESUME = {"unit": "systemd-hibernate", "msg": "System returned from sleep operation 'hibernate'."}


def check(name, got, want):
    ok = got == want
    print("  %s  %-62s -> %s" % ("PASS" if ok else "FAIL", name, got if ok else "%r (want %r)" % (got, want)))
    if not ok:
        FAILS.append(name)


def down(lines, on_batt=False, gap=30.0):
    """Box awake 5 s, box-agent relays `lines` (ts relative to the drop), box gone `gap` s later."""
    t, now = C.CauseTracker(), 1000.0
    for _ in range(5):
        t.update(now, "awake", on_batt)
        now += 1
    t.note_box_log([dict(e, ts=now + dt) for e, dt in lines])
    return t.update(now + gap, "unreachable", on_batt)


print("1. who put the box down")
check("sleep line, then silent on mains", down([(SLEEP, 0)]), S.CAUSE_SELF_SLEEP)
check("sleep line on battery stays an outage", down([(SLEEP, 0)], on_batt=True), S.CAUSE_OUTAGE)
check("no line at all stays unknown", down([]), S.CAUSE_UNKNOWN)
check("sleep then resume, then silent: unknown", down([(SLEEP, -60), (RESUME, -10)]), S.CAUSE_UNKNOWN)
check("sleep line 10 min before the drop explains nothing", down([(SLEEP, 0)], gap=600), S.CAUSE_UNKNOWN)
t = C.CauseTracker()
t.declare_intent(S.CAUSE_MANUAL_HIBERNATE, 1000)
t.update(1000, "awake", False)
t.note_box_log([dict(SLEEP, ts=1001)])
check("a dashboard hibernate keeps its own cause", t.update(1010, "unreachable", False), S.CAUSE_MANUAL_HIBERNATE)

st = S.classify({"ok": True, "flags": ["OL"], "charge": 100, "on_battery": False},
                "hibernated", S.CAUSE_SELF_SLEEP, {"wake_charge_pct": 85})
check("classify: planned down, not BOX_LOST", (st["state"], st["short"]), (S.MANUAL_DOWN, "Box hibernated (itself)"))

store = Store(os.path.join(_TMP, "t.db"))


def recovered(events):
    s = Store(os.path.join(_TMP, "r%d.db" % len(FAILS + [0]) + str(id(events))))
    for ts, kind, d in events:
        s.add_event(ts, kind, None, d)
    return C.CauseTracker().recover_from_store(s, now=5000)


ol = {"from": "OB DISCHRG", "to": "OL", "charge": 90}
ob = {"from": "OL", "to": "OB DISCHRG", "charge": 100}
check("restart: sleep line on mains -> self_sleep", recovered([(4000, "ups_status", ol), (4500, "box_log", SLEEP)]), S.CAUSE_SELF_SLEEP)
check("restart: sleep line during an outage -> outage", recovered([(4000, "ups_status", ob), (4500, "box_log", SLEEP)]), S.CAUSE_OUTAGE)
check("restart: park guard re-hibernated it -> outage", recovered([(4400, "box_log", RESUME), (4410, "box_rehibernated", {"try": 1})]), S.CAUSE_OUTAGE)
check("restart: resumed since -> nothing", recovered([(4500, "box_log", SLEEP), (4800, "box_log", RESUME)]), None)

print("2. other OS needs power")


class Lan(object):
    def __init__(self, v):
        self.v = v

    def want(self, flag):
        pass

    def verdict(self, now):
        return self.v


class Box(boxpoll.BoxStateMixin):
    def __init__(self, verdict):
        self._box_seen, self.lan, self.cause = 1.0, Lan(verdict), C.CauseTracker()
        self.learner = type("L", (), {"last_hibernate_signal": 0})()
        self.box = type("B", (), {"last_error": "timed out"})()


ups = lambda load: {"ok": True, "load_pct": load}
check("firewalled + 0 % load: a sleeping NIC", Box("firewalled")._box_state(9999, ups(0))[0], "unreachable")
check("firewalled + 9 % load: another OS", Box("firewalled")._box_state(9999, ups(9))[0], "other_os")
check("firewalled + load unknown: verdict stands", Box("firewalled")._box_state(9999, {"ok": False})[0], "other_os")
w = Box("firewalled")
w.cause.note_box_log([dict(SLEEP, ts=9990)])
check("firewalled + 20 % load just after its sleep line: the image write", w._box_state(9999, ups(20))[0], "unreachable")
check("...and 6 min later it is another OS again", w._box_state(9990 + 360, ups(20))[0], "other_os")
w.cause.note_box_log([dict(RESUME, ts=9995)])
check("...or at once, when it has resumed since", w._box_state(9999, ups(20))[0], "other_os")
k = Box("firewalled")                      # no sleep line seen (the poll missed it), but we sent it down
k.cause.cause, k.cause._since = S.CAUSE_IDLE, 9960
check("firewalled 39 s after a commanded idle sleep: the image write", k._box_state(9999, ups(20))[0], "hibernated")
check("...6 min after: another OS", k._box_state(9960 + 360, ups(20))[0], "other_os")
k.cause.cause = S.CAUSE_UNKNOWN
check("an unexplained down gets no such benefit", k._box_state(9999, ups(20))[0], "other_os")
v = Box("windows")
v.cause.note_box_log([dict(SLEEP, ts=9990)])
check("a TTL-128 windows verdict still wins after a sleep line", v._box_state(9999, ups(20))[0], "other_os")
check("windows (TTL 128) needs no power check", Box("windows")._box_state(9999, ups(0))[0], "other_os")
b = Box(None)
b.cause.cause = S.CAUSE_SELF_SLEEP
check("self-slept box reads hibernated", b._box_state(9999, ups(0))[0], "hibernated")

print("3. write rate inside an episode")


class Persist(object):
    _persist = COL.Collector._persist

    def __init__(self, s):
        self.store, self.episodes, self.last = s, type("E", (), {"id": 7})(), {}

    def _due(self, key, now, period):
        if now - self.last.get(key, -1e9) >= period:
            self.last[key] = now
            return True
        return False


def snap(ts, status="OL", box="hibernated", on_batt=False, park=None):
    return {"ts": ts, "ups": {"status": status, "on_battery": on_batt}, "box": {"state": box},
            "park": {"phase": park}}


ps = Store(os.path.join(_TMP, "p.db"))
p = Persist(ps)
for i in range(3600):                      # an hour, the box asleep on mains
    p._persist(snap(10000 + i), 10000 + i)
r1 = ps._rows("SELECT res, COUNT(*) AS n FROM sample WHERE episode_id=7 GROUP BY res")
got = {r["res"]: r["n"] for r in r1}
check("quiet hour: 10 min at 1 Hz, then every 30 s", (got.get(1), got.get(30)), (600, 100))
for i in range(60):                        # power cut: back to 1 Hz
    p._persist(snap(20000 + i, "OB DISCHRG", on_batt=True), 20000 + i)
check("on battery: every second", ps._rows("SELECT COUNT(*) AS n FROM sample WHERE res=1 AND ts>=20000")[0]["n"], 60)
ps.maintain(now=20000 + 8 * 86400)
check("roll-up keeps an episode's 30 s rows", ps._rows("SELECT COUNT(*) AS n FROM sample WHERE res=30 AND episode_id=7")[0]["n"], 100)

print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
sys.exit(1 if FAILS else 0)
